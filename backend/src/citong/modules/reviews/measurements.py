import hashlib
import re

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.evidence.measurement import measure
from citong.modules.identity.authentication import AuthError
from citong.modules.reviews import annotations, data

FIELDS = "id,source_snapshot_id,review_version::text AS review_version,account_id AS author_account_id,created_at,result"


def evaluate(service, conn, params, image, start, end, directory):
    quality = conn.execute(
        text(
            f"SELECT u.capture_claim->'quality' FROM {service.ns}.upload_intents u JOIN {service.ns}.storage_objects o "
            "ON (o.project_id,o.upload_id)=(u.project_id,u.id) "
            "WHERE o.project_id=:p AND o.file_id=:f AND o.representation='original' AND u.state='confirmed'"
        ),
        params,
    ).scalar_one()
    return measure(
        image,
        params["p"],
        quality or {},
        start,
        end,
        conn.scalar(text("SELECT clock_timestamp()")),
        directory,
    )


def save(service, scope, command, key, directory):
    if not re.fullmatch(r"[!-~]{8,128}", key):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    with annotations.context(service, *scope) as (conn, decision, review, params, image, _):
        annotations.writer(service, conn, decision, review)
        data.read_source(service, conn, review)
        if (command.source_snapshot_id, command.working_file_id, command.coordinate_space_id) != (
            params["src"],
            image["file_id"],
            image["coordinate_space_id"],
        ):
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        values = params | {
            "space": image["coordinate_space_id"],
            "a": decision.principal.account_id,
            "key": hashlib.sha256(key.encode("ascii")).hexdigest(),
            "digest": hashlib.sha256(
                canonical([[str(v) for v in scope[1:]], command.model_dump(mode="json")])
            ).hexdigest(),
        }
        find = text(
            f"SELECT {FIELDS},request_digest FROM {service.ns}.review_measurements "
            "WHERE project_id=:p AND account_id=:a AND key_digest=:key"
        )
        saved = conn.execute(find, values).mappings().one_or_none()
        if saved is None:
            result = evaluate(service, conn, params, image, command.start, command.end, directory)
            calibration = result.physical.calibration_sha256 if result.physical else None
            if (
                result.limitations != command.expected_limitations
                or calibration != command.expected_calibration_sha256
            ):
                raise AuthError("REVIEW_SOURCE_CHANGED", 409)
            conn.execute(
                text(
                    f"INSERT INTO {service.ns}.review_measurements "
                    "(project_id,review_id,review_version,observation_id,observation_version,source_snapshot_id,"
                    "original_file_id,working_file_id,coordinate_space_id,account_id,key_digest,request_digest,result) "
                    "VALUES(:p,:r,:rv,:o,:ov,:src,:f,:work,:space,:a,:key,:digest,CAST(:result AS jsonb)) "
                    "ON CONFLICT(project_id,account_id,key_digest) DO NOTHING"
                ),
                values | {"result": result.model_dump_json()},
            )
            saved = conn.execute(find, values).mappings().one()
        if saved["request_digest"] != values["digest"]:
            raise AuthError("REVIEW_IDEMPOTENCY_CONFLICT", 409)
        annotations.writer(service, conn, decision, review)
        return {k: v for k, v in saved.items() if k != "request_digest"}


def report_rows(service, conn, params):
    return (
        conn.execute(
            text(
                f"SELECT {FIELDS} FROM {service.ns}.review_measurements "
                "WHERE project_id=:p AND review_id=:r AND review_version<=:rv AND observation_id=:o "
                "AND observation_version=:ov AND source_snapshot_id=:src ORDER BY created_at,id"
            ),
            params,
        )
        .mappings()
        .all()
    )
