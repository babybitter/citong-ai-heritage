import json
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.evidence.repository import _ns
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row


def ensure_video_schema(connection, schema: str) -> str:
    ns = _ns(schema)
    if (
        connection.execute(text("SELECT to_regclass(:t)"), {"t": f"{ns}.video_assets"}).scalar_one()
        is None
    ):
        raise AuthError("VIDEO_EXTENSION_UNAVAILABLE", 503)
    return ns


def find_video(connection, ns: str, project_id: UUID, video_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.video_assets WHERE project_id=:p AND id=:id"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"p": project_id, "id": video_id})


def find_video_by_id(connection, ns: str, video_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.video_assets WHERE id=:id"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"id": video_id})


def find_video_by_key(connection, ns: str, project_id: UUID, account_id: UUID, key_digest: str):
    return row(
        connection,
        f"SELECT * FROM {ns}.video_assets "
        "WHERE project_id=:p AND created_by_account_id=:acc AND key_digest=:kd",
        {"p": project_id, "acc": account_id, "kd": key_digest},
    )


def list_videos(connection, ns: str, project_id: UUID, *, limit: int, point_id: UUID | None = None):
    clauses = ["project_id=:p"]
    params: dict = {"p": project_id, "lim": limit + 1}
    if point_id is not None:
        clauses.append("point_id=:pt")
        params["pt"] = point_id
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.video_assets WHERE "
                + " AND ".join(clauses)
                + " ORDER BY created_at DESC, id DESC LIMIT :lim"
            ),
            params,
        )
        .mappings()
        .all()
    )


def list_frames(
    connection,
    ns: str,
    project_id: UUID,
    video_id: UUID,
    *,
    status: str | None = None,
):
    clauses = ["project_id=:p", "video_id=:v"]
    params: dict = {"p": project_id, "v": video_id}
    if status is not None:
        clauses.append("status=:st")
        params["st"] = status
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.video_frame_candidates WHERE "
                + " AND ".join(clauses)
                + " ORDER BY extraction_generation DESC, frame_index ASC"
            ),
            params,
        )
        .mappings()
        .all()
    )


def insert_frame_candidate(
    connection,
    ns: str,
    *,
    project_id: UUID,
    video_id: UUID,
    extraction_generation: int,
    job_id: UUID,
    frame_index: int,
    timestamp_ms: int,
    pts_seconds: float,
    media_type: str,
    width: int,
    height: int,
    byte_length: int,
    frame_sha256: str,
    object_key: str,
    extraction_params: dict,
    series_id: str,
    sample_group_key: str,
) -> UUID:
    fid = uuid4()
    connection.execute(
        text(
            f"INSERT INTO {ns}.video_frame_candidates ("
            "id, project_id, video_id, extraction_generation, job_id, frame_index, "
            "timestamp_ms, pts_seconds, media_type, width, height, byte_length, "
            "frame_sha256, object_key, extraction_params, series_id, sample_group_key, status"
            ") VALUES ("
            ":id, :p, :v, :gen, :jid, :idx, :tms, :pts, :mt, :w, :h, :blen, "
            ":sha, :okey, CAST(:params AS jsonb), :ser, :grp, 'candidate'"
            ")"
        ),
        {
            "id": fid,
            "p": project_id,
            "v": video_id,
            "gen": extraction_generation,
            "jid": job_id,
            "idx": frame_index,
            "tms": timestamp_ms,
            "pts": pts_seconds,
            "mt": media_type,
            "w": width,
            "h": height,
            "blen": byte_length,
            "sha": frame_sha256,
            "okey": object_key,
            "params": json.dumps(extraction_params, ensure_ascii=False),
            "ser": series_id,
            "grp": sample_group_key,
        },
    )
    return fid


def list_selections(
    connection,
    ns: str,
    project_id: UUID,
    *,
    video_id: UUID | None = None,
    point_id: UUID | None = None,
):
    clauses = ["project_id=:p"]
    params: dict = {"p": project_id}
    if video_id is not None:
        clauses.append("video_id=:v")
        params["v"] = video_id
    if point_id is not None:
        clauses.append("point_id=:pt")
        params["pt"] = point_id
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.video_frame_selections WHERE "
                + " AND ".join(clauses)
                + " ORDER BY selected_at ASC, id ASC"
            ),
            params,
        )
        .mappings()
        .all()
    )
