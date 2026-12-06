from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, HttpUrl, model_validator

from citong.api.contracts import ResponseModel, VersionString
from citong.modules.identity.authentication import AuthError

Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Pair = tuple[Longitude, Latitude]
Ring = Annotated[list[Pair], Field(min_length=4, max_length=2048)]
Name = Annotated[str, Field(min_length=1, max_length=160, pattern=r".*\S.*")]
Note = Annotated[str, Field(min_length=1, max_length=1200, pattern=r".*\S.*")]


class ReferenceLineString(ResponseModel):
    type: Literal["LineString"]
    coordinates: Annotated[list[Pair], Field(min_length=2, max_length=2048)]


class ReferencePolygon(ResponseModel):
    type: Literal["Polygon"]
    coordinates: Annotated[list[Ring], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def closed_rings(self):
        if any(r[0] != r[-1] or len(set(r)) < 3 for r in self.coordinates):
            raise ValueError("invalid_reference_ring")
        return self


class ReferenceFeature(ResponseModel):
    id: Name
    label: Name
    status: Literal["public_reference", "proposed_for_field_check"]
    source_url: HttpUrl
    basis: Note
    geometry: Annotated[ReferenceLineString | ReferencePolygon, Field(discriminator="type")]


class ReferenceFeatures(ResponseModel):
    attribution: Name
    license_url: HttpUrl
    note: Note
    features: Annotated[list[ReferenceFeature], Field(min_length=1, max_length=48)]

    @model_validator(mode="after")
    def distinct_features(self):
        if len({feature.id for feature in self.features}) != len(self.features):
            raise ValueError("duplicate_reference_feature")
        return self


class ArchiveSpatialReference(ResponseModel):
    project_id: UUID
    asset_id: UUID
    asset_version: VersionString
    reference: ReferenceFeatures | None


def read_reference(directory: Path | None, project: UUID, asset: UUID, version: str):
    scope = {"project_id": project, "asset_id": asset, "asset_version": version}
    if directory is not None:
        path = directory / "references" / str(project) / str(asset) / f"{version}.json"
        try:
            with path.open("rb") as file:
                raw = file.read(512 * 1024 + 1)
            if len(raw) > 512 * 1024:
                raise ValueError("reference_size")
            packet = ArchiveSpatialReference.model_validate_json(raw)
            if (packet.project_id, packet.asset_id, packet.asset_version) != (
                project,
                asset,
                version,
            ):
                raise ValueError("reference_binding_mismatch")
            return packet
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503) from None
    return ArchiveSpatialReference(**scope, reference=None)
