"""Exact-version reads for an already authorized caller's transaction.

Project scope is mandatory. These helpers are not HTTP endpoints or permission
checks; T036/T045 must verify the actor before using them or exposing their data.
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from citong.infrastructure.database import TEST_SCHEMA
from citong.modules.assets.models import AssetKind, AssetRevision, AssetStatus

REVISION_COLUMNS = (
    "project_id",
    "asset_id",
    "version",
    "kind",
    "name",
    "status",
    "parent_id",
    "parent_version",
    "parent_kind",
    "location_description",
    "location_verification",
    "recapture_requirements",
    "source_kind",
    "source_reference",
    "changed_by_account_id",
    "changed_by_membership_id",
    "changed_by_authorization_version",
    "changed_by_authorization_status",
    "reason",
    "changed_at",
)


def _namespace(schema: str) -> str:
    if schema != "citong" and not TEST_SCHEMA.fullmatch(schema):
        raise ValueError("asset_schema_not_allowed")
    return '"' + schema + '"'


def _read_revision(connection, *, schema, project_id, asset_id, version):
    namespace = _namespace(schema)
    columns = ",".join("v." + column for column in REVISION_COLUMNS)
    version_clause = "v.version=a.current_version" if version is None else "v.version=:version"
    row = (
        connection.execute(
            text(
                f"SELECT {columns},a.code,a.place_id FROM {namespace}.heritage_asset_versions v "
                f"JOIN {namespace}.heritage_assets a ON a.project_id=v.project_id AND a.id=v.asset_id "
                "WHERE v.project_id=:project AND v.asset_id=:asset AND " + version_clause
            ),
            {"project": project_id, "asset": asset_id, "version": version},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return AssetRevision(
        **dict(
            row,
            kind=AssetKind(row["kind"]),
            status=AssetStatus(row["status"]),
            parent_kind=AssetKind(row["parent_kind"]) if row["parent_kind"] else None,
        )
    )


def get_asset_revision(
    connection: Connection, *, schema: str, project_id: UUID, asset_id: UUID, version: int
) -> AssetRevision | None:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("positive_exact_asset_version_required")
    return _read_revision(
        connection, schema=schema, project_id=project_id, asset_id=asset_id, version=version
    )


def get_current_asset(
    connection: Connection, *, schema: str, project_id: UUID, asset_id: UUID
) -> AssetRevision | None:
    return _read_revision(
        connection, schema=schema, project_id=project_id, asset_id=asset_id, version=None
    )
