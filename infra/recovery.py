import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from citong.infrastructure.health import object_client
from citong.modules.storage.core import ContentExpectation, ObjectLocator
from citong.settings import Settings
from psycopg import sql
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
SERVER = "citong-test-database-1"
SCHEMA = re.compile(r"(?:citong|ct_test_[0-9a-f]{12})\Z")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def database(settings, name=None):
    url = urlsplit(settings.database_url.get_secret_value())
    if not (
        settings.app_env == "test"
        and url.hostname == "127.0.0.1"
        and url.port == 54330
        and url.path == "/citong_test"
        and settings.s3_bucket == "citong-test"
        and settings.s3_endpoint == "http://127.0.0.1:28333"
    ):
        raise ValueError("this drill requires the repository's isolated local test environment")
    return urlunsplit((url.scheme, url.netloc, "/" + name if name else url.path, "", ""))


def counts(conn, schema):
    names = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname=%s ORDER BY tablename", (schema,)
    ).fetchall()
    return {
        r["tablename"]: conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}.{}").format(
                sql.Identifier(schema), sql.Identifier(r["tablename"])
            )
        ).fetchone()["n"]
        for r in names
    }


def registered(conn, schema):
    rows = conn.execute(
        sql.SQL("""SELECT project_id,id,generation,sha256,byte_length,media_type,
            object_version_id,representation FROM {}.storage_objects WHERE state='registered'
            ORDER BY id""").format(sql.Identifier(schema))
    ).fetchall()
    objects = []
    for row in rows:
        if row["object_version_id"] not in (None, "null"):
            raise ValueError("versioned object storage requires native version-preserving restore")
        locator = ObjectLocator(row["project_id"], row["id"], row["generation"])
        expected = ContentExpectation(row["sha256"], row["byte_length"], row["media_type"])
        objects.append(
            {
                "key": locator.key,
                "sha256": expected.sha256,
                "length": expected.byte_length,
                "media_type": expected.media_type,
                "metadata": locator.metadata(expected),
                "representation": row["representation"],
            }
        )
    return objects


def restore_sql(directory, dbname, url):
    owner = urlsplit(url).username
    rebound = 0
    with tempfile.TemporaryFile() as original, tempfile.TemporaryFile() as replay:
        with (directory / "database.dump").open("rb") as archive:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    SERVER,
                    "pg_restore",
                    "--no-owner",
                    "--no-acl",
                    "--file=-",
                ],
                stdin=archive,
                stdout=original,
                check=True,
                timeout=180,
            )
        original.seek(0)
        in_copy = False
        column = None
        for line in original:
            if not in_copy and line.startswith(b"COPY "):
                match = re.fullmatch(rb"(COPY [^\s]+ )\(([^)]+)\) FROM stdin;\r?\n", line)
                if not match:
                    raise ValueError("unexpected COPY header")
                fields = match[2].split(b", ")
                in_copy = True
                if b"creating_transaction" in fields:
                    column = fields.index(b"creating_transaction")
                    fields.pop(column)
                    line = match[1] + b"(" + b", ".join(fields) + b") FROM stdin;\n"
            elif in_copy and line.rstrip(b"\r\n") == b"\\.":
                in_copy = False
                column = None
            elif in_copy and column is not None:
                values = line.rstrip(b"\r\n").split(b"\t")
                if not values.pop(column).isdigit():
                    raise ValueError("unexpected transaction fence")
                line = b"\t".join(values) + b"\n"
                rebound += 1
            replay.write(line)
        if in_copy:
            raise ValueError("unterminated COPY")
        replay.seek(0)
        result = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                SERVER,
                "psql",
                "-X",
                "-q",
                "--single-transaction",
                "--set",
                "ON_ERROR_STOP=on",
                "-U",
                owner,
                "-d",
                dbname,
                "-f",
                "-",
            ],
            stdin=replay,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
            timeout=180,
        )
        if result.returncode:
            raise RuntimeError("database restore failed; original backup retained")
    return rebound


def backup(settings, schema, directory):
    if not SCHEMA.fullmatch(schema):
        raise ValueError("invalid local schema")
    url = database(settings)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "objects").mkdir()
    started = time.perf_counter()
    with (
        psycopg.connect(url, row_factory=dict_row) as conn,
        closing(object_client(settings)) as store,
    ):
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshot = conn.execute(
            "SELECT pg_export_snapshot() AS id,transaction_timestamp() AS at"
        ).fetchone()
        quantities = counts(conn, schema)
        if not {"storage_objects", "alembic_version"} <= quantities.keys():
            raise ValueError("no evidence schema at supplied location")
        with (directory / "database.dump").open("xb") as dump:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    SERVER,
                    "pg_dump",
                    "--no-owner",
                    "--no-acl",
                    "--format=custom",
                    "--schema=" + schema,
                    "--snapshot=" + snapshot["id"],
                    "-U",
                    urlsplit(url).username,
                    "-d",
                    "citong_test",
                ],
                check=True,
                stdout=dump,
                timeout=180,
            )
        objects = registered(conn, schema)
        for item in objects:
            obj = store.get_object(Bucket=settings.s3_bucket, Key=item["key"])
            with closing(obj["Body"]) as stream:
                data = stream.read(item["length"] + 1)
            if (
                hashlib.sha256(data).hexdigest() != item["sha256"]
                or len(data) != item["length"]
                or obj["Metadata"] != item["metadata"]
                or obj["ContentType"] != item["media_type"]
            ):
                raise ValueError("object metadata or digest mismatch")
            blob = directory / "objects" / item["sha256"]
            if not blob.exists():
                blob.write_bytes(data)
    manifest = {
        "format": 1,
        "schema": schema,
        "snapshot_at": snapshot["at"].isoformat(),
        "dump_sha256": digest(directory / "database.dump"),
        "tables": quantities,
        "objects": objects,
        "backup_seconds": round(time.perf_counter() - started, 3),
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    return manifest


def restore(settings, directory):
    url = database(settings)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    schema = manifest["schema"]
    if (
        manifest["format"] != 1
        or not SCHEMA.fullmatch(schema)
        or digest(directory / "database.dump") != manifest["dump_sha256"]
    ):
        raise ValueError("unsupported or corrupt database backup")
    for obj in manifest["objects"]:
        if not re.fullmatch(r"[0-9a-f]{64}", obj["sha256"]) or not re.fullmatch(
            r"evidence/[0-9a-f]{32}/[0-9a-f]{32}/[1-9][0-9]*", obj["key"]
        ):
            raise ValueError("unexpected object manifest")
        if digest(directory / "objects" / obj["sha256"]) != obj["sha256"]:
            raise ValueError("corrupt evidence backup")
    run = uuid4().hex
    dbname = "citong_restore_" + run + "_test"
    bucket = "citong-restore-" + run
    started = time.perf_counter()
    owned_db = owned_bucket = False
    uploaded = []
    with psycopg.connect(url, autocommit=True) as admin, closing(object_client(settings)) as store:
        try:
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(dbname))
            )
            owned_db = True
            try:
                store.head_bucket(Bucket=bucket)
            except ClientError as exc:
                if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                    raise
            else:
                raise ValueError("restore bucket exists")
            store.create_bucket(Bucket=bucket)
            owned_bucket = True
            rebound = restore_sql(directory, dbname, url)
            with psycopg.connect(database(settings, dbname), row_factory=dict_row) as target:
                actual = counts(target, schema)
                if actual != manifest["tables"]:
                    raise ValueError("restored relation counts differ")
                expected_objects = registered(target, schema)
                if sorted(expected_objects, key=lambda o: o["key"]) != sorted(
                    manifest["objects"], key=lambda o: o["key"]
                ):
                    raise ValueError("evidence inventory differs from the restored registrations")
            for obj in manifest["objects"]:
                data = (directory / "objects" / obj["sha256"]).read_bytes()
                if len(data) != obj["length"] or hashlib.sha256(data).hexdigest() != obj["sha256"]:
                    raise ValueError("backup evidence changed during restoration")
                store.put_object(
                    Bucket=bucket,
                    Key=obj["key"],
                    Body=data,
                    ContentType=obj["media_type"],
                    Metadata=obj["metadata"],
                    IfNoneMatch="*",
                )
                uploaded.append(obj["key"])
                restored = store.get_object(Bucket=bucket, Key=obj["key"])
                with closing(restored["Body"]) as stream:
                    if (
                        hashlib.sha256(stream.read()).hexdigest() != obj["sha256"]
                        or restored["Metadata"] != obj["metadata"]
                        or restored["ContentType"] != obj["media_type"]
                        or restored["ContentLength"] != obj["length"]
                    ):
                        raise ValueError("restored object did not verify")
            with psycopg.connect(database(settings, dbname), row_factory=dict_row) as target:
                reset = 0
                if "background_job_outbox" in actual:
                    target.execute(
                        sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema))
                    )
                    reset = target.execute("""UPDATE background_job_outbox o SET published_at=NULL
                        FROM (SELECT DISTINCT ON (o.job_id) o.id FROM background_job_outbox o
                              JOIN background_jobs j ON j.id=o.job_id AND j.project_id=o.project_id
                              WHERE j.status='queued' ORDER BY o.job_id,o.seq DESC) pending
                        WHERE o.id=pending.id AND o.published_at IS NOT NULL""").rowcount
            return {
                "restored_at": datetime.now(UTC).isoformat(),
                "database": dbname,
                "bucket": bucket,
                "schema": schema,
                "tables_checked": len(actual),
                "rows": sum(actual.values()),
                "objects_checked": len(uploaded),
                "creation_fences_rebound": rebound,
                "queued_deliveries_rearmed": reset,
                "restore_seconds": round(time.perf_counter() - started, 3),
            }
        except BaseException as exc:
            try:
                if owned_bucket:
                    for key in uploaded:
                        store.delete_object(Bucket=bucket, Key=key)
                    store.delete_bucket(Bucket=bucket)
            except (BotoCoreError, ClientError, OSError):
                exc.add_note(f"restore bucket requires cleanup: {bucket}")
            try:
                if owned_db:
                    admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(dbname)))
            except (psycopg.Error, OSError):
                exc.add_note(f"restore database requires cleanup: {dbname}")
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Backup a test schema and its registered evidence; restore into a new local test database.')
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--schema", default="citong")
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    settings = Settings(_env_file=args.env_file)
    if args.operation == "backup":
        data = backup(settings, args.schema, args.directory)
        print(
            json.dumps(
                {
                    "tables": len(data["tables"]),
                    "objects": len(data["objects"]),
                    "dump_sha256": data["dump_sha256"],
                }
            )
        )
    else:
        print(json.dumps(restore(settings, args.directory)))
