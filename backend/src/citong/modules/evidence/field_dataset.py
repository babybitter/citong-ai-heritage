import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from citong.modules.storage.contexts import KNOWN_FIXTURES


def text_value(row, key):
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def canonical_sha256(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def photo_key(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    with Image.open(path) as photo:
        if photo.format not in {"JPEG", "PNG", "WEBP"} or photo.width * photo.height > 40_000_000:
            raise ValueError("unsupported_photo")
        with ImageOps.exif_transpose(photo) as upright:
            pixels = upright.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bits = sum(
        (pixels[y * 9 + x] > pixels[y * 9 + x + 1]) << (y * 8 + x)
        for y in range(8)
        for x in range(8)
    )
    return digest.hexdigest(), bits


def frozen_members(previous, included, seed):
    if previous.get("split_ready") is not True or previous.get("seed") != seed:
        raise ValueError("incompatible_frozen_split")
    current = {row["sample_id"]: (row, digest, label) for row, digest, _, label, _ in included}
    members = {}
    seen = set()
    held_out_groups = {
        row["group"] for row in previous["assignments"] if row["split"] in {"validation", "test"}
    }
    for prior in previous["assignments"]:
        sid, split = prior["sample_id"], prior["split"]
        if sid in seen or split not in {"train", "validation", "test", "unallocated"}:
            raise ValueError("invalid_frozen_assignment: " + sid)
        seen.add(sid)
        if split == "unallocated":
            if prior["group"] in held_out_groups:
                if sid not in current:
                    raise ValueError("frozen_neighbour_missing_or_ineligible: " + sid)
                if prior["source_sha256"] != current[sid][1]:
                    raise ValueError("frozen_source_or_use_changed: " + sid)
                members[sid] = prior
            continue
        if sid not in current:
            raise ValueError("frozen_sample_missing_or_ineligible: " + sid)
        row, digest, label = current[sid]
        purpose = "train" if split == "train" else "evaluate"
        if digest != prior["source_sha256"] or purpose not in row["permitted_uses"]:
            raise ValueError("frozen_source_or_use_changed: " + sid)
        if split != "train" and label != prior["label"]:
            raise ValueError("frozen_evaluation_label_changed: " + sid)
        members[sid] = prior
    if not {"train", "validation", "test"} <= {p["split"] for p in members.values()}:
        raise ValueError("incomplete_frozen_split")
    return members


def initial_group_splits(ordered):
    rights = [
        set.intersection(*(set(row[0]["permitted_uses"]) for row in group)) for group in ordered
    ]
    train_groups = sorted(
        (i for i, r in enumerate(rights) if "train" in r), key=lambda i: "evaluate" in rights[i]
    )
    train = train_groups[0] if train_groups else None
    evaluation = sorted(
        (i for i, r in enumerate(rights) if "evaluate" in r and i != train),
        key=lambda i: "train" in rights[i],
    )
    if train is None or len(evaluation) < 2:
        return ["unallocated"] * len(ordered)
    splits = [
        "train" if "train" in r else "validation" if "evaluate" in r else "unallocated"
        for r in rights
    ]
    splits[evaluation[0]], splits[evaluation[1]] = "test", "validation"
    return splits


def prepare(manifest, directory, as_of, seed, *, frozen_split=None):
    rows = manifest["samples"]
    if not isinstance(rows, list) or as_of.tzinfo is None or not seed:
        raise ValueError("invalid_dataset_input")
    directory = directory.resolve()
    included, excluded, ids = [], [], set()
    disputes = []
    for row in rows:
        sid = text_value(row, "sample_id")
        if not sid or sid in ids:
            raise ValueError("missing_or_repeated_sample_id")
        ids.add(sid)
        uses = row.get("permitted_uses")
        reason = None
        if row.get("source_kind") != "field_record" or row.get("source_sha256") in KNOWN_FIXTURES:
            reason = "non_field_source"
        elif not all(
            text_value(row, k)
            for k in (
                "site_id",
                "component_id",
                "series_id",
                "capture_id",
                "authority_ref",
                "capture_ref",
                "source_sha256",
            )
        ):
            reason = "missing_capture_or_authority"
        elif (
            not isinstance(uses, list)
            or not all(isinstance(use, str) for use in uses)
            or not {"train", "evaluate"}.intersection(uses)
        ):
            reason = "uses_not_cleared_for_split"
        else:
            try:
                until = datetime.fromisoformat(row["authorization_until"])
                if until.tzinfo is None or until <= as_of:
                    reason = "expired_or_undated_permission"
            except (KeyError, ValueError, TypeError):
                reason = "expired_or_undated_permission"
        if reason is None:
            path = (directory / text_value(row, "file")).resolve()
            if not path.is_relative_to(directory) or not path.is_file():
                raise ValueError("photo_outside_dataset_or_missing")
            digest, visual = photo_key(path)
            if digest != row["source_sha256"]:
                raise ValueError("photo_hash_mismatch: " + sid)
            votes = row.get("annotations", [])
            valid = isinstance(votes, list) and all(
                isinstance(v, dict)
                and text_value(v, "annotator_id")
                and text_value(v, "label")
                and text_value(v, "version")
                for v in votes
            )
            annotators = {text_value(v, "annotator_id") for v in votes} if valid else set()
            if not valid or len(annotators) < 2 or len(annotators) != len(votes):
                reason = "independent_annotations_required"
            else:
                labels = {v["label"] for v in votes}
                decision = row.get("adjudication") or {}
                if len(labels) == 1:
                    label = next(iter(labels))
                elif (
                    isinstance(decision, dict)
                    and all(
                        text_value(decision, k)
                        for k in ("expert_id", "decision_ref", "label", "reason")
                    )
                    and text_value(decision, "expert_id") not in annotators
                ):
                    label = decision["label"]
                else:
                    reason = "unresolved_disagreement"
                if len(labels) > 1:
                    source_review = {
                        "annotations": sorted(votes, key=lambda v: text_value(v, "annotator_id")),
                        "adjudication": row.get("adjudication"),
                    }
                    disputes.append(
                        {
                            "sample_id": sid,
                            "source_review_sha256": canonical_sha256(source_review),
                            "decision_ref": None
                            if reason
                            else text_value(decision, "decision_ref"),
                        }
                    )
                if reason is None:
                    included.append((row, digest, visual, label, len(labels) == 1))
        if reason:
            excluded.append({"sample_id": sid, "reason": reason})

    included.sort(key=lambda x: x[0]["sample_id"])
    frozen = frozen_members(frozen_split, included, seed) if frozen_split is not None else {}
    parent = list(range(len(included)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    keys, blocks = {}, {}
    for i, (row, digest, visual, _, _) in enumerate(included):
        grouping_keys = [
            ("site", text_value(row, "site_id")),
            ("component", text_value(row, "component_id")),
            ("series", text_value(row, "series_id")),
            ("capture", text_value(row, "capture_id")),
            ("sha", digest),
        ]
        if row["sample_id"] in frozen:
            grouping_keys.append(("frozen_group", frozen[row["sample_id"]]["group"]))
        for group in grouping_keys:
            if group in keys:
                parent[root(i)] = root(keys[group])
            keys[group] = i
        matches = set()
        for n in range(5):
            band = (n, (visual >> (13 * n)) & 8191)
            matches.update(blocks.get(band, []))
            blocks.setdefault(band, []).append(i)
        for j in matches:
            if (visual ^ included[j][2]).bit_count() <= 4:
                parent[root(i)] = root(j)
    groups = {}
    for i, sample in enumerate(included):
        groups.setdefault(root(i), []).append(sample)

    def group_hash(group):
        return hashlib.sha256(
            json.dumps(
                [seed, sorted(r[0]["sample_id"] for r in group)], ensure_ascii=False
            ).encode()
        ).hexdigest()

    ordered = sorted(groups.values(), key=group_hash)
    assignments = []
    initial = initial_group_splits(ordered) if frozen_split is None else []
    for i, group in enumerate(ordered):
        group_id = group_hash(group)
        locked = {
            frozen[row["sample_id"]]["split"] for row, *_ in group if row["sample_id"] in frozen
        } - {"unallocated"}
        if len(locked) > 1:
            raise ValueError("new_link_crosses_frozen_partitions: " + group_id)
        for row, digest, _, label, agreement in group:
            sid = row["sample_id"]
            if frozen_split is None:
                split = initial[i]
            elif sid in frozen:
                split = frozen[sid]["split"]
            elif (
                not locked.intersection({"test", "validation"}) and "train" in row["permitted_uses"]
            ):
                split = "train"
            else:
                split = "unallocated"
            assignments.append(
                {
                    "sample_id": sid,
                    "source_sha256": digest,
                    "group": group_id,
                    "split": split,
                    "label": label,
                    "initial_agreement": agreement,
                    "authority_ref": row["authority_ref"],
                    "capture_ref": row["capture_ref"],
                }
            )
    unanimous = sum(agreement for *_, agreement in included)
    compared = unanimous + len(disputes)
    unresolved = sum(d["decision_ref"] is None for d in disputes)
    result = {
        "schema_version": 2,
        "as_of": as_of.isoformat(),
        "seed": seed,
        "dataset_version": manifest["dataset_version"],
        "eligible_samples": len(included),
        "independent_groups": len(groups),
        "split_ready": {"train", "validation", "test"} <= {a["split"] for a in assignments},
        "assignments": assignments,
        "excluded": sorted(excluded, key=lambda r: r["sample_id"]),
        "labels": dict(Counter(a["label"] for a in assignments)),
        "annotation_quality": {
            "compared_samples": compared,
            "unanimous_samples": unanimous,
            "initial_label_agreement_rate": unanimous / compared if compared else None,
            "adjudicated_samples": len(disputes) - unresolved,
            "unresolved_samples": unresolved,
            "incomplete_samples": sum(
                e["reason"] == "independent_annotations_required" for e in excluded
            ),
            "disputes": sorted(disputes, key=lambda d: d["sample_id"]),
        },
    }
    if frozen_split is not None:
        result["frozen_from"] = {
            "dataset_version": frozen_split["dataset_version"],
            "canonical_sha256": canonical_sha256(frozen_split),
        }
    return result


def main():
    p = argparse.ArgumentParser(
        description="Prepare a versioned, local dataset index without changing any source photo."
    )
    p.add_argument("manifest", type=Path)
    p.add_argument("--as-of", required=True, type=datetime.fromisoformat)
    p.add_argument("--seed", required=True)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument(
        "--frozen-split",
        type=Path,
        help="Reuse an existing train/validation/test allocation and keep the evaluation cohorts fixed.",
    )
    args = p.parse_args()
    data = json.loads(args.manifest.read_text("utf8"))
    frozen = json.loads(args.frozen_split.read_text("utf8")) if args.frozen_split else None
    result = prepare(data, args.manifest.parent, args.as_of, args.seed, frozen_split=frozen)
    with args.output.open("x", encoding="utf8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
