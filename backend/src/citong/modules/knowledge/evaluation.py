import argparse
import hashlib
import json
from collections import Counter
from difflib import SequenceMatcher
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from citong.api.contracts import version_string
from citong.modules.knowledge.lexical import INDEX_VERSION, tokens


def fragment_key(values):
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ValueError("expected an exact document/version/ordinal fragment key")
    document, version, ordinal = values
    if not isinstance(document, str) or not document.strip() or not isinstance(version, str):
        raise ValueError("invalid document or version in fragment key")
    if type(ordinal) is not int or ordinal < 1:
        raise ValueError("fragment ordinal must be a positive integer")
    return document, version_string(version), ordinal


def similar_queries(left, right):
    return (
        SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.85
        or SequenceMatcher(None, right, left, autojunk=False).ratio() >= 0.85
    )


def check_frozen_split(manifest, split, raw_queries):
    for group in ("development", "final"):
        recorded = split.get(f"{group}_query_ids")
        actual = [case["id"] for case in manifest["queries"] if case["split"] == group]
        if not isinstance(recorded, list) or not all(isinstance(q, str) for q in recorded):
            raise ValueError(f"invalid frozen {group} query IDs")
        if len(set(recorded)) != len(recorded) or set(recorded) != set(actual):
            raise ValueError(f"queries disagree with frozen {group} split")
    if (
        "query_set_sha256" in split
        and hashlib.sha256(raw_queries).hexdigest() != split["query_set_sha256"]
    ):
        raise ValueError("query set hash differs from the frozen split")


def evaluate(manifest, search, *, expected_index_version=INDEX_VERSION):
    evaluation_scope = manifest.get("evaluation_scope", "field")
    if evaluation_scope not in {"field", "public_archive_lookup"}:
        raise ValueError("unrecognized evaluation scope")
    reference = (
        "archive_review_basis"
        if evaluation_scope == "public_archive_lookup"
        else "expert_review_reference"
    )
    k = manifest["k"]
    if type(k) is not int or not 1 <= k <= 100:
        raise ValueError("invalid top k")
    cases = manifest["queries"]
    ids = set()
    prepared = []
    for case in cases:
        if not all(
            isinstance(case.get(key), str) and case[key].strip()
            for key in (
                "id",
                "group",
                "source_group",
                "query",
                "scenario",
                reference,
            )
        ):
            raise ValueError(f"query, scenario, split groups, ID and {reference} required")
        if (
            case["id"].strip() in ids
            or case["split"] not in {"development", "final"}
            or len(case["query"].strip()) > 200
        ):
            raise ValueError("duplicate ID, invalid split or query too long")
        ids.add(case["id"].strip())
        normalized = " ".join(tokens(case["query"]))
        if any(
            other["split"] != case["split"]
            and (
                other["source_group"].strip() == case["source_group"].strip()
                or other["group"].strip() == case["group"].strip()
                or similar_queries(old, normalized)
            )
            for other, old, _ in prepared
        ):
            raise ValueError("similar queries or shared source cross development/final split")
        if type(case.get("no_answer")) is not bool or not isinstance(
            case.get("acceptable_fragments"), list
        ):
            raise ValueError("exact gold fragments and boolean answerability required")
        gold = {fragment_key(key) for key in case["acceptable_fragments"]}
        if bool(gold) == case["no_answer"]:
            raise ValueError("answerability disagrees with exact gold fragments")
        prepared.append((case, normalized, gold))
    results = []
    for case, _, gold in prepared:
        if case["split"] != "final":
            continue
        reply = search(case["query"], case.get("material"), k)
        if reply["index_version"] != expected_index_version:
            raise ValueError("retrieval index version changed")
        retrieved = [
            fragment_key(
                (
                    hit["fragment"]["document_id"],
                    hit["fragment"]["version"],
                    hit["fragment"]["ordinal"],
                )
            )
            for hit in reply["items"][:k]
        ]
        relevant = [i for i, r in enumerate(retrieved, 1) if r in gold]
        results.append(
            {
                "id": case["id"],
                "scenario": case["scenario"],
                "retrieved": retrieved,
                "gold": sorted(gold),
                "no_answer": case["no_answer"],
                "recall": len(set(retrieved) & gold) / len(gold) if gold else None,
                "reciprocal_rank": (1 / relevant[0] if relevant else 0) if gold else None,
                "incorrect_top_hit": bool(retrieved and retrieved[0] not in gold),
            }
        )
    answerable = [r for r in results if r["gold"]]
    return {
        **({"evaluation_scope": evaluation_scope} if evaluation_scope != "field" else {}),
        "index_version": expected_index_version,
        "k": k,
        "frozen_query_set_sha256": hashlib.sha256(
            json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest(),
        "development_count": sum(c["split"] == "development" for c in cases),
        "final_count": len(results),
        "answerable_final": len(answerable),
        "scenario_counts": dict(Counter(r["scenario"] for r in results)),
        "recall_at_k": sum(r["recall"] for r in answerable) / len(answerable)
        if answerable
        else None,
        "mrr": sum(r["reciprocal_rank"] for r in answerable) / len(answerable)
        if answerable
        else None,
        "incorrect_top_hits": sum(r["incorrect_top_hit"] for r in results),
        "answer_citation_support_rate": None,
        "queries": results,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--origin")
    parser.add_argument("--project", type=UUID)
    parser.add_argument("--split-manifest", type=Path, help="verify frozen query membership")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    for source in (args.manifest, args.split_manifest):
        if source and (
            args.output.resolve() == source.resolve()
            or args.output.exists()
            and source.samefile(args.output)
        ):
            parser.error("evaluation output must not replace a frozen input manifest")
    raw_queries = args.manifest.read_bytes()
    manifest = json.loads(raw_queries)
    if args.split_manifest:
        raw_split = args.split_manifest.read_bytes()
        try:
            check_frozen_split(manifest, json.loads(raw_split), raw_queries)
        except (KeyError, ValueError, TypeError) as exc:
            parser.error(str(exc))
    if manifest["queries"]:
        import httpx

        url = urlsplit(args.origin or "")
        if (
            not args.project
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
            or url.username
            or (url.scheme != "https" and (url.scheme != "http" or url.hostname != "127.0.0.1"))
        ):
            parser.error("provide a trusted HTTPS or loopback HTTP origin and project")
        cookie = "__Host-citong_session" if url.scheme == "https" else "citong_dev_session"
        with httpx.Client(
            base_url=args.origin,
            cookies={cookie: getpass("Session token: ")},
            follow_redirects=False,
        ) as client:

            def lookup(query, material, limit):
                response = client.get(
                    f"/api/projects/{args.project}/knowledge/search",
                    params={
                        "q": query,
                        "limit": limit,
                        **({"material": material} if material else {}),
                    },
                )
                response.raise_for_status()
                return response.json()

            result = evaluate(manifest, lookup)
    else:
        result = evaluate(manifest, None)
    if args.split_manifest:
        result["split_manifest_sha256"] = hashlib.sha256(raw_split).hexdigest()
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
