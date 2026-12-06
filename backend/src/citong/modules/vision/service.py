import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from citong.infrastructure.health import object_client
from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain
from citong.modules.jobs.models import (
    JobExecutionResult,
    JobKindSpec,
    RetryableJobError,
    RetryPolicy,
    TerminalJobError,
)
from citong.modules.knowledge.contracts import AssistanceRequest
from citong.modules.knowledge.lexical import INDEX_VERSION
from citong.modules.knowledge.rules import RULE_VERSION
from citong.modules.knowledge.service import KnowledgeService, clock
from citong.modules.storage.core import ContentExpectation, ObjectLocator, ObjectStore, StorageFault
from citong.modules.vision.baseline import FEATURE_VERSION, WEIGHTS

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_bytes())
ELIGIBLE = frozenset(CATALOG["eligible_sha256"])
WIDE_GRAY = json.loads(Path(__file__).with_name("wide-gray-catalog.json").read_bytes())
CARDS = {
    c["version"]: {k: v for k, v in c.items() if k != "eligible_sha256"}
    for c in (CATALOG, WIDE_GRAY)
}
WORKFLOW = "local-vision-reading-v1"


def selection(conn, ns, project):
    current = (
        conn.execute(
            text(f"""SELECT version,selected FROM {ns}.vision_model_selections
        WHERE project_id=:p ORDER BY version DESC LIMIT 1"""),
            {"p": project},
        )
        .mappings()
        .first()
    )
    return dict(current) if current else {"version": 0, "selected": "manual"}


class ModelOptions:
    def resolve(self, conn, identity, *, lock):
        return ResourceFacts(
            ResourceRef("vision_options", identity),
            identity,
            1,
            frozenset({"vision.configure", "task.read"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, conn, project_id):
        return [project_id]


class Captures:
    def __init__(self, ns):
        self.ns = ns

    def source(self, conn, identity, *, lock=False):
        return (
            conn.execute(
                text(
                    f"""SELECT c.project_id,c.original_file_id,o.id,o.generation,o.sha256,
            o.byte_length,o.media_type,o.object_version_id FROM {self.ns}.evidence_captures c
            JOIN {self.ns}.storage_objects o ON (o.project_id,o.file_id)=(c.project_id,c.original_file_id)
            JOIN {self.ns}.evidence_files f ON (f.project_id,f.id)=(c.project_id,c.original_file_id)
            WHERE c.id=:id AND f.source_kind IN ('field_record','user_provided')
            AND c.privacy_state='reviewed_clear' AND c.allowed_uses @> ARRAY['store','review']
            AND (c.retain_until IS NULL OR c.retain_until>clock_timestamp())
            AND o.representation='original' AND o.state='registered' AND o.integrity_fault_code IS NULL
            """
                    + (" FOR SHARE OF c,o" if lock else "")
                ),
                {"id": identity},
            )
            .mappings()
            .first()
        )

    def resolve(self, conn, identity, *, lock):
        obj = self.source(conn, identity, lock=lock)
        if obj is None:
            return None
        return ResourceFacts(
            ResourceRef("vision_capture", identity),
            obj["project_id"],
            1,
            frozenset({"analysis.request", "suggestion.read", "task.read"}),
            "restricted",
            professional_required=False,
        )

    def list_ids(self, conn, project_id):
        return conn.scalars(
            text(f"SELECT id FROM {self.ns}.evidence_captures WHERE project_id=:p"),
            {"p": project_id},
        ).all()


class VisionService:
    def __init__(self, authorization, jobs):
        self.authz = authorization
        self.auth = authorization.auth
        self.settings = self.auth.settings
        self.ns = '"' + self.settings.auth_schema + '"'
        self.jobs = jobs
        self.captures = Captures(self.ns)
        self.knowledge = KnowledgeService(authorization)
        authorization.adapters["vision_capture"] = self.captures
        authorization.adapters["vision_options"] = ModelOptions()
        jobs.register_kind(
            JobKindSpec(
                kind="vision.masonry",
                required_action="analysis.request",
                handler=self.execute,
                pin_payload=self.pin,
                server_retry_policy=True,
                allowed_target_kinds=frozenset({"vision_capture"}),
                default_retry=RetryPolicy(
                    max_attempts=self.settings.vision_max_attempts,
                    initial_backoff_ms=1000,
                    backoff_multiplier=2,
                    lease_seconds=60,
                ),
            )
        )
        jobs.register_kind(
            JobKindSpec(
                kind="vision.assess",
                server_retry_policy=True,
                required_action="analysis.request",
                handler=self.execute,
                pin_payload=self.pin_assessment,
                allowed_target_kinds=frozenset({"vision_capture"}),
                default_retry=jobs.kinds["vision.masonry"].default_retry,
            )
        )

    def available(self, conn):
        if not conn.scalar(
            text("SELECT to_regclass(:t)"), {"t": self.ns + ".vision_model_selections"}
        ):
            raise AuthError("JOB_UNAVAILABLE", 503)

    def registry(self, token, project, request_id):
        with self.authz.resources(
            token,
            project,
            "task.read",
            [ResourceRef("vision_options", project)],
            request_id=request_id,
        ) as (conn, _):
            self.available(conn)
            history = (
                conn.execute(
                    text(f"""SELECT version,prior,selected,reason,created_at,actor_id FROM {self.ns}.vision_model_selections
                WHERE project_id=:p ORDER BY version DESC LIMIT 100"""),
                    {"p": project},
                )
                .mappings()
                .all()
            )
            return {
                "current": selection(conn, self.ns, project),
                "research_enabled": self.settings.vision_research_enabled,
                "model": CARDS[CATALOG["version"]],
                "models": list(CARDS.values()),
                "history": [dict(h) for h in history],
            }

    def switch(self, token, project, body, key, request_id):
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        ref = ResourceRef("vision_options", project)
        with self.authz.resources(
            token,
            project,
            "vision.configure",
            [ref],
            expected_versions={ref: 1},
            request_id=request_id,
        ) as (conn, ds):
            self.available(conn)
            lock_domain(conn, project)
            actor = ds[0].principal.account_id
            fingerprint = hashlib.sha256(canonical(body.model_dump(mode="json"))).hexdigest()
            params = {
                "p": project,
                "a": actor,
                "k": hashlib.sha256(key.encode()).hexdigest(),
                "h": fingerprint,
            }
            old = (
                conn.execute(
                    text(f"""SELECT version,selected,input_hash FROM {self.ns}.vision_model_selections
                WHERE project_id=:p AND actor_id=:a AND key_hash=:k"""),
                    params,
                )
                .mappings()
                .first()
            )
            if old:
                if old["input_hash"] != fingerprint:
                    raise AuthError("JOB_IDEMPOTENCY_CONFLICT", 409)
                return {"version": old["version"], "selected": old["selected"]}
            current = selection(conn, self.ns, project)
            if body.expected_version != current["version"]:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if body.selected != "manual":
                try:
                    compatible = self.settings.vision_research_enabled and self.valid_model(
                        body.selected
                    )
                except (OSError, ValueError, TypeError, KeyError):
                    compatible = False
                if not compatible:
                    raise AuthError("JOB_UNAVAILABLE", 503)
            params.update(
                v=current["version"] + 1,
                old=current["selected"],
                new=body.selected,
                reason=body.reason,
            )
            conn.execute(
                text(f"""INSERT INTO {self.ns}.vision_model_selections
                (project_id,version,selected,prior,reason,actor_id,key_hash,input_hash)
                VALUES(:p,:v,:new,:old,:reason,:a,:k,:h)"""),
                params,
            )
            return {"version": params["v"], "selected": body.selected}

    @staticmethod
    def valid_model(version):
        card = CARDS[version]
        raw = WEIGHTS[version].read_bytes()
        model = json.loads(raw)
        return (
            hashlib.sha256(raw).hexdigest() == card["weight_sha256"]
            and model["version"] == version
            and model["feature_version"] == card["feature_version"] == FEATURE_VERSION
            and model["thresholds"] == card["thresholds"]
            and len(model["means"]) == len(model["coefficients"]) == len(model["scales"]) == 36
            and all(s > 0 for s in model["scales"])
            and 0 < model["thresholds"][0] < model["thresholds"][1] < 1
            and all(
                isinstance(card["metrics"].get(k), (int, float))
                for k in ("accuracy", "positive_recall", "positive_precision")
            )
            and bool(re.fullmatch("[0-9a-f]{64}", card["evaluation_sha256"]))
        )

    def pin_assessment(self, conn, project, target, actor, payload):
        if (
            set(payload) - {"question", "material", "sop_instance_id"}
            or type(payload.get("question")) is not str
            or type(payload.get("material")) is not str
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if (
            not 0 < len(payload["question"].strip()) <= 200
            or not 0 < len(payload["material"].strip()) <= 200
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if not conn.scalar(text("SELECT to_regclass(:t)"), {"t": self.ns + ".vision_readings"}):
            raise AuthError("JOB_UNAVAILABLE", 503)
        sop = payload.get("sop_instance_id")
        if sop is not None:
            try:
                identity = UUID(sop)
            except (TypeError, ValueError, AttributeError):
                raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None
            linked = conn.scalar(
                text(f"""SELECT EXISTS(SELECT 1 FROM {self.ns}.sop_instances s
                JOIN {self.ns}.upload_intents u ON (u.project_id,u.context_id)=(s.project_id,s.subject_id)
                JOIN {self.ns}.storage_objects o ON (o.project_id,o.upload_id)=(u.project_id,u.id)
                JOIN {self.ns}.evidence_captures c ON (c.project_id,c.original_file_id)=(o.project_id,o.file_id)
                WHERE s.project_id=:p AND s.id=:s AND s.created_by_account_id=:a AND c.id=:c
                  AND s.subject_kind='inspection' AND u.context_kind='inspection' AND o.representation='original')"""),
                {"p": project, "s": identity, "a": actor, "c": target},
            )
            if not linked:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return {
            **self.pin(conn, project, target, actor, {}),
            **payload,
            "workflow_version": WORKFLOW,
        }

    def pin(self, conn, project, target, actor, payload):
        self.available(conn)
        if payload:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        lock_domain(conn, project)
        active = selection(conn, self.ns, project)
        src = self.captures.source(conn, target, lock=True)
        if not self.settings.vision_research_enabled or active["selected"] not in CARDS:
            raise AuthError("JOB_UNAVAILABLE", 503)
        if not src or src["project_id"] != project or src["sha256"] not in ELIGIBLE:
            raise AuthError("AUTH_FORBIDDEN", 403)
        return {
            "model_version": active["selected"],
            "model_sha256": CARDS[active["selected"]]["weight_sha256"],
            "selection_version": active["version"],
            "image_sha256": src["sha256"],
        }

    def execute(self, claimed):
        pinned = claimed.input_snapshot["payload"]
        if not self.settings.vision_research_enabled or pinned["model_version"] not in CARDS:
            raise TerminalJobError(summary="vision_manual_review")
        start = time.perf_counter()
        with self.auth.transaction() as conn:
            if not any(
                conn.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k,0))"),
                    {"k": f"{self.ns}:vision-cpu:{i}"},
                )
                for i in range(self.settings.vision_concurrency)
            ):
                raise RetryableJobError(summary="vision_capacity_busy")
            src = self.captures.source(conn, claimed.target_id, lock=True)
            if (
                not src
                or src["project_id"] != claimed.project_id
                or src["sha256"] != pinned["image_sha256"]
                or src["sha256"] not in ELIGIBLE
            ):
                raise TerminalJobError(summary="vision_source_unavailable")
            loc = ObjectLocator(claimed.project_id, src["id"], src["generation"])
            exp = ContentExpectation(src["sha256"], src["byte_length"], src["media_type"])
            try:
                with (
                    tempfile.TemporaryDirectory() as tmp,
                    closing(object_client(self.settings)) as client,
                ):
                    store = ObjectStore(client, self.settings.s3_bucket, Path(tmp))
                    with store.read_verified(
                        loc, exp, version_id=src["object_version_id"]
                    ) as verified:
                        child = subprocess.run(
                            [
                                sys.executable,
                                "-m",
                                "citong.modules.vision.predict",
                                str(verified.path),
                                pinned["model_sha256"],
                                pinned["model_version"],
                            ],
                            capture_output=True,
                            timeout=self.settings.vision_timeout_seconds,
                            check=True,
                        )
                        result = json.loads(child.stdout)
            except subprocess.TimeoutExpired:
                raise RetryableJobError(summary="vision_cpu_timeout") from None
            except StorageFault as exc:
                if exc.code == "STORAGE_IO_UNAVAILABLE":
                    raise RetryableJobError(summary="vision_storage_unavailable") from None
                raise TerminalJobError(summary="vision_evidence_integrity") from None
            except (OSError, ValueError, subprocess.CalledProcessError):
                raise TerminalJobError(summary="vision_model_or_image_unavailable") from None
        result["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)
        result["requires_expert"] = True

        def save(conn, job):
            fresh = self.captures.source(conn, claimed.target_id, lock=True)
            if (
                not fresh
                or fresh["project_id"] != claimed.project_id
                or fresh["sha256"] != result["image_sha256"]
            ):
                raise TerminalJobError(summary="vision_source_unavailable")
            conn.execute(
                text(f"""INSERT INTO {self.ns}.vision_candidates
              (job_id,project_id,capture_id,evidence_file_id,selection_version,result)
              VALUES(:j,:p,:c,:f,:v,CAST(:r AS jsonb))"""),
                {
                    "j": claimed.job_id,
                    "p": claimed.project_id,
                    "c": claimed.target_id,
                    "f": fresh["original_file_id"],
                    "v": pinned["selection_version"],
                    "r": json.dumps(result),
                },
            )
            if claimed.job_kind == "vision.assess":
                self.save_reading(conn, claimed, result)

        return JobExecutionResult(
            result_payload={"candidate_job_id": str(claimed.job_id)},
            result_key=str(claimed.job_id),
            result_summary={"requires_expert": True},
            on_commit=save,
        )

    def save_reading(self, conn, claimed, result):
        pinned = claimed.input_snapshot["payload"]
        reading_started = time.perf_counter()
        stages = [
            {
                "name": "visual_inference",
                "outcome": "succeeded",
                "elapsed_ms": result["elapsed_ms"],
                "version": result["model_version"],
                "input": result["image_sha256"],
                "output": result["band"],
            },
        ]
        try:
            with conn.begin_nested():
                body = AssistanceRequest(question=pinned["question"], material=pinned["material"])
                output = self.knowledge.select(
                    None,
                    claimed.project_id,
                    claimed.request_id,
                    search=body.question,
                    material=body.material,
                    limit=3,
                    assistance=body,
                    key="vision-" + claimed.job_id.hex,
                    connection=conn,
                    initiator_account_id=claimed.initiator_account_id,
                )
            source_refs = [
                {
                    "document_id": str(h["fragment"]["document_id"]),
                    "version": h["fragment"]["version"],
                    "ordinal": h["fragment"]["ordinal"],
                    "sha256": h["document"]["source_sha256"],
                }
                for h in output["references"]
            ]
            summary = {
                "disposition": output["disposition"],
                "rule_version": RULE_VERSION,
                "generator": output["generator"],
                "prompt_version": output["prompt_version"],
                "material": pinned["material"],
                "citations": source_refs,
                "evidence_requests": output["evidence_requests"],
                "hints": output["hints"],
                "requires_expert": True,
            }
            knowledge_run = output["run_id"]
            outcome = "succeeded" if source_refs else "no_supporting_sources"
        except AuthError as exc:
            if exc.status not in {403, 404, 503}:
                raise
            knowledge_run = None
            outcome = "unavailable" if exc.status == 503 else "access_unavailable"
            summary = {
                "disposition": "expert_review",
                "rule_version": RULE_VERSION,
                "citations": [],
                "evidence_requests": ["请核对现场原图并补充可用依据。"],
                "hints": [],
                "requires_expert": True,
            }
        stages.append(
            {
                "name": "knowledge_and_rules",
                "outcome": outcome,
                "version": INDEX_VERSION,
                "input": hashlib.sha256(
                    canonical([pinned["question"], pinned["material"]])
                ).hexdigest(),
                "output": str(knowledge_run) if knowledge_run else None,
                "elapsed_ms": round((time.perf_counter() - reading_started) * 1000, 2),
            }
        )
        summary["sop_instance_id"] = pinned.get("sop_instance_id")
        conn.execute(
            text(f"""INSERT INTO {self.ns}.vision_readings (job_id,knowledge_run,workflow_version,stages,summary)
            VALUES(:j,:k,:v,CAST(:s AS jsonb),CAST(:r AS jsonb))"""),
            {
                "j": claimed.job_id,
                "k": knowledge_run,
                "v": WORKFLOW,
                "s": json.dumps(stages),
                "r": json.dumps(summary),
            },
        )

    def candidates(self, token, project, capture, request_id):
        with self.authz.resources(
            token,
            project,
            "suggestion.read",
            [ResourceRef("vision_capture", capture)],
            request_id=request_id,
        ) as (conn, decisions):
            self.available(conn)
            with_readings = bool(
                conn.scalar(text("SELECT to_regclass(:t)"), {"t": self.ns + ".vision_readings"})
            )
            rows = (
                conn.execute(
                    text(f"""SELECT v.job_id,v.capture_id,v.evidence_file_id,v.selection_version,v.result,v.created_at
                        {", r.workflow_version,r.stages,r.summary AS reading" if with_readings else ""}
                        FROM {self.ns}.vision_candidates v
                        {f"LEFT JOIN {self.ns}.vision_readings r ON r.job_id=v.job_id" if with_readings else ""}
                        WHERE v.project_id=:p AND v.capture_id=:c ORDER BY v.created_at DESC LIMIT 100"""),
                    {"p": project, "c": capture},
                )
                .mappings()
                .all()
            )
            items = [dict(r) for r in rows]
            decision = decisions[0]
            now = clock(conn)
            ctx = (
                None,
                decision.principal,
                decision.project,
                self.authz._lock_inputs(conn, decision.principal, decision.project),
            )
            for item in items:
                reading = item.get("reading")
                if not reading:
                    continue
                visible = []
                for ref in reading["citations"]:
                    doc = self.knowledge.load(
                        conn, project, UUID(ref["document_id"]), int(ref["version"])
                    )
                    if (
                        doc
                        and doc["state"] == "effective"
                        and not doc["quarantined_source"]
                        and doc["source_sha256"] == ref["sha256"]
                        and doc["valid_from"] <= now
                        and (doc["valid_until"] is None or now < doc["valid_until"])
                        and self.knowledge.can(ctx, doc, "knowledge.search", now)
                    ):
                        visible.append(ref)
                if len(visible) != len(reading["citations"]):
                    reading["disposition"] = "expert_review"
                    reading["evidence_requests"] = [
                        "部分引用已撤回、到期或权限已变化，请重新核对依据。"
                    ]
                    reading["hints"] = []
                reading["citations"] = visible
            runs = (
                conn.execute(
                    text(f"""SELECT id,status,version,last_error_summary FROM {self.ns}.background_jobs
                WHERE project_id=:p AND target_id=:c AND target_kind='vision_capture'
                  AND job_kind IN ('vision.masonry','vision.assess') AND initiator_account_id=:a
                ORDER BY created_at DESC LIMIT 20"""),
                    {"p": project, "c": capture, "a": decision.principal.account_id},
                )
                .mappings()
                .all()
            )
            return {
                "items": items,
                "runs": [
                    {
                        "id": r["id"],
                        "status": r["status"],
                        "version": str(r["version"]),
                        "error": r["last_error_summary"],
                    }
                    for r in runs
                ],
            }
