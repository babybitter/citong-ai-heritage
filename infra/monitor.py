import argparse
import json
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

from citong.infrastructure.database import database_engine, validate_schema
from citong.infrastructure.health import dependency_health
from citong.settings import Settings
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError


def probe(settings, origin, storage_volume):
    status = dependency_health(settings)
    schema = settings.auth_schema
    validate_schema(settings, schema)
    metrics = {}
    try:
        metrics["storage_free_bytes"] = shutil.disk_usage(storage_volume).free
        metrics["storage_volume_probe_unavailable"] = 0
    except OSError:
        metrics["storage_volume_probe_unavailable"] = 1
    start = time.perf_counter()
    try:
        with urlopen(origin.rstrip("/") + "/api/health/ready", timeout=8) as reply:
            body = reply.read(65537)
            metrics["http_error"] = int(
                len(body) > 65536 or reply.status != 200 or json.loads(body)["status"] != "ready"
            )
    except (OSError, ValueError, KeyError, TypeError):
        metrics["http_error"] = 1
    metrics["http_ms"] = round((time.perf_counter() - start) * 1000, 2)
    for name, v in status.items():
        metrics[name + "_unavailable"] = int(v["status"] != "ready")
    if status["database"]["status"] == "ready":
        engine = database_engine(settings)
        try:
            with engine.connect() as c:
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text(f'SET LOCAL search_path TO "{schema}"'))
                metrics.update(
                    c.execute(
                        text("""SELECT
                    count(*) FILTER (WHERE status='queued') AS queued_jobs,
                    count(*) FILTER (WHERE status='running' AND lease_until<clock_timestamp()) AS expired_worker_leases,
                    count(*) FILTER (WHERE status='failed' AND job_kind LIKE 'vision.%'
                     AND failed_at>clock_timestamp()-interval '1 hour') AS failed_visual_jobs_1h,
                    coalesce(extract(epoch FROM clock_timestamp()-min(available_at) FILTER
                     (WHERE status='queued' AND available_at<=clock_timestamp())),0)::int AS oldest_ready_seconds
                    FROM background_jobs""")
                    )
                    .mappings()
                    .one()
                )
                metrics["overdue_human_steps"] = c.scalar(
                    text("""SELECT count(*) FROM sop_instance_steps s
                    JOIN sop_instances i ON i.id=s.instance_id AND i.project_id=s.project_id
                    WHERE i.status='waiting_human' AND i.step_generation=s.step_generation
                    AND s.deadline_at<clock_timestamp()""")
                )
                metrics["business_probe_unavailable"] = 0
        except SQLAlchemyError:
            metrics["business_probe_unavailable"] = 1
        finally:
            engine.dispose()
    return metrics


def alarms(metrics, policy):
    findings = {}
    for name, rule in policy.items():
        value = metrics.get(name)
        if value is None:
            continue
        crossed = value < rule["limit"] if rule["direction"] == "below" else value > rule["limit"]
        if crossed:
            findings[name] = rule["owner"]
    return findings


def inbox(path, active=None, ack=None, observed=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).isoformat()
    with closing(sqlite3.connect(path, timeout=10)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, metric TEXT NOT NULL, owner TEXT NOT NULL, opened TEXT NOT NULL, acked TEXT, closed TEXT)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS open_alert ON alerts(metric) WHERE closed IS NULL"
        )
        conn.execute("BEGIN IMMEDIATE")
        if ack is not None:
            cursor = conn.execute(
                "UPDATE alerts SET acked=? WHERE id=? AND closed IS NULL AND acked IS NULL",
                (now, ack),
            )
            if not cursor.rowcount:
                raise ValueError("alert is not open and unacknowledged")
        if active is not None:
            for name, owner in active.items():
                conn.execute(
                    "INSERT OR IGNORE INTO alerts(metric,owner,opened) VALUES(?,?,?)",
                    (name, owner, now),
                )
            for ident, name in conn.execute(
                "SELECT id,metric FROM alerts WHERE closed IS NULL"
            ).fetchall():
                if name in observed and name not in active:
                    conn.execute("UPDATE alerts SET closed=? WHERE id=?", (now, ident))
        rows = conn.execute(
            "SELECT id,metric,owner,opened,acked,closed FROM alerts ORDER BY id DESC LIMIT 100"
        ).fetchall()
        return [
            dict(zip(("id", "metric", "owner", "opened", "acked", "closed"), r, strict=True))
            for r in rows
        ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Read-only service probes and durable local alert inbox for a single deployment.')
    parser.add_argument("action", choices=["check", "list", "ack"])
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--id", type=int)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--origin", default="http://127.0.0.1:8000")
    parser.add_argument("--storage-volume", type=Path)
    parser.add_argument(
        "--policy", type=Path, default=Path(__file__).with_name("monitor-policy.json")
    )
    args = parser.parse_args()
    if args.action == "check":
        if not args.env_file or not args.storage_volume:
            parser.error("supply an environment and monitored volume")
        metrics = probe(Settings(_env_file=args.env_file), args.origin, args.storage_volume)
        policy = json.loads(args.policy.read_bytes())
        alerts = inbox(
            args.inbox,
            active=alarms(metrics, policy),
            observed={name for name in policy if metrics.get(name) is not None},
        )
        print(json.dumps({"metrics": metrics, "inbox": alerts}, ensure_ascii=False, default=str))
    elif args.action == "ack":
        if args.id is None:
            parser.error("supply the alert ID")
        print(json.dumps(inbox(args.inbox, ack=args.id), ensure_ascii=False))
    else:
        print(json.dumps(inbox(args.inbox), ensure_ascii=False))
