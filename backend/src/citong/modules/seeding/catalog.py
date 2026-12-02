"""Read and verify the already quarantined sources; never publish their content."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid5

from citong.modules.state_contracts import CONTRACT_VERSION

DATASET_KEY = "citong.legacy-demo"
DATASET_VERSION = "1"
NAMESPACE = UUID("d8dac19c-f8eb-4c93-ac56-05774d980bd5")
PINNED = {
    "app.js": "eefe2b569a92d5413702d1f4dda2ffeea166fcc92209da3a65d715c616ed653c",
    "benchmarks/minnan_heritage_rag_kb.json": "d70444c59ae79aa2ff20d9f70c5144c6f73788290ef119fa32bb105d14748431",
    "docs/deliverables/T067/legacy-knowledge-manifest.json": "ba1114f99cf11de1725ceda1bd8e0caca0c523dd6cd91c7a3d4f32c49b022fd0",
    "docs/deliverables/T068/knowledge-verification-ledger.json": "cec489237e5e40db83426eef6cbf842fa53ab43ab693f016810b07f2a10ba2d9",
    "docs/deliverables/T041/preparation/legacy-mapping.json": "74d032c2065597834f1b6beeac15f19ab49408da254779f74be25a22f4ab785d",
    "docs/deliverables/T034/review-record.json": "40bf727d0205b1a2d38d4fe9a17f9f729413e7eee2e60cdd16ec9ef576586ade",
    "backend/src/citong/modules/state_contracts.py": "2e86527c3b3ded0bcb31ad2765ca81b3daf9bfd2057418d495d49e76ede40ee0",
    "backend/src/citong/modules/reports/snapshot_contract.py": "541afbdd9ebfda222f74dbaddcc6d872d5d438ce9f68efad749bbda158468977",
    "docs/deliverables/T034/business-state-matrix.json": "7f59b472b7e7a78a0c90b883b1a9f406a8dccc8ce82a7e792b2ddf6c3746d3bc",
}


class SeedError(ValueError):
    """A value-free stable failure code, safe for CLI output."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def identity(key):
    return uuid5(NAMESPACE, DATASET_KEY + ":" + key)


@dataclass(frozen=True)
class SeedPackage:
    # Serialized payload avoids accidentally sharing mutable validated inputs.
    serialized: str

    @property
    def data(self):
        return json.loads(self.serialized)

    @property
    def sha256(self):
        return hashlib.sha256(self.serialized.encode()).hexdigest()


def load_package(root: Path) -> SeedPackage:
    root = root.resolve()
    loaded = {}
    for relative, expected in PINNED.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise SeedError("seed_source_missing_or_outside_root")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise SeedError("seed_source_hash_mismatch")
        if path.suffix == ".json":
            loaded[relative] = json.loads(raw)
    source = loaded["benchmarks/minnan_heritage_rag_kb.json"]
    original = loaded["docs/deliverables/T067/legacy-knowledge-manifest.json"]["records"]
    ledger = loaded["docs/deliverables/T068/knowledge-verification-ledger.json"]["rows"]
    mapping = loaded["docs/deliverables/T041/preparation/legacy-mapping.json"]
    if loaded["docs/deliverables/T034/review-record.json"]["decision"] != "通过":
        raise SeedError("seed_dependency_not_accepted")
    validate_knowledge(source, original, ledger, mapping["knowledge"])
    scenes = mapping["legacy_scenes"]
    if [row["legacy_id"] for row in scenes] != ["kaiyuan", "xijie", "luoyang", "xunpu"]:
        raise SeedError("seed_scene_mapping_mismatch")
    return SeedPackage(
        canonical(
            {
                "dataset_key": DATASET_KEY,
                "dataset_version": DATASET_VERSION,
                "inputs": PINNED,
                "legacy_scenes": scenes,
                "knowledge_index": mapping["knowledge"],
                "pilot_candidates": mapping["pilot_candidates"],
                "simulation_contract": {
                    "contract_version": CONTRACT_VERSION,
                    "accepted_source_revision": "T034 frozen-v3",
                    "accepted_review_sha256": PINNED["docs/deliverables/T034/review-record.json"],
                    "scope": "engineering_contract_only",
                    "execution_status": "not_executed",
                    "persistent_tasks_created": 0,
                    "professional_decisions_created": 0,
                },
            }
        )
    )


def validate_knowledge(source, original, ledger, index):
    if not all(len(rows) == 50 for rows in (source, original, ledger, index)):
        raise SeedError("seed_knowledge_count_mismatch")
    ids = set()
    for item, preserved, review, mapped in zip(source, original, ledger, index, strict=True):
        key = item["id"]
        digest = hashlib.sha256(
            json.dumps(item, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        if (
            key in ids
            or key != preserved["legacy_id"]
            or key != review["original_id"]
            or key != mapped["legacy_id"]
            or digest != preserved["record_sha256"]
            or digest != review["original_record_sha256"]
            or digest != mapped["original_record_sha256"]
            or preserved["original_record"] != item
        ):
            raise SeedError("seed_knowledge_identity_or_hash_mismatch")
        ids.add(key)
        for row in (review, mapped):
            if (
                row["publication_status"] != "隔离"
                or row["eligible_for_production_retrieval"] is not False
                or row["approved_revision"] is not None
            ):
                raise SeedError("seed_unreviewed_knowledge_cannot_be_published")
    if Counter(row["conclusion"] for row in ledger) != {"需修订": 24, "无法确认": 26}:
        raise SeedError("seed_knowledge_disposition_mismatch")


def production_knowledge_candidates(package: SeedPackage):
    """This legacy package has no approved records and is never a RAG endpoint."""
    rows = package.data["knowledge_index"]
    if any(
        row["eligible_for_production_retrieval"] is not False
        or row["approved_revision"] is not None
        or row["publication_status"] != "隔离"
        for row in rows
    ):
        raise SeedError("seed_unreviewed_knowledge_cannot_be_published")
    return ()
