import re
import unicodedata
from bisect import bisect_left
from collections import Counter
from math import log

INDEX_VERSION = "lexical-han-bigram-bm25-v1"
TOKENS = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")


def tokens(text):
    words = []
    for run in TOKENS.findall(unicodedata.normalize("NFKC", text).lower()):
        if ord(run[0]) >= 0x3400:
            words.extend(run[i : i + 2] for i in range(len(run) - 1))
            words.extend(run)
        else:
            words.append(run)
    return words


def rank(query, rows, limit):
    terms = set(tokens(query))
    indexed = [(r, Counter(tokens(r["text"]))) for r in rows]
    if not terms or not indexed:
        return []
    mean = sum(sum(count.values()) for _, count in indexed) / len(indexed) or 1
    weights = {
        t: log(1 + (len(indexed) - n + 0.5) / (n + 0.5))
        for t in terms
        if (n := sum(t in counts for _, counts in indexed))
    }
    scored = []
    for row, counts in indexed:
        length = sum(counts.values())
        score = sum(
            w * counts[t] * 2.2 / (counts[t] + 1.2 * (0.25 + 0.75 * length / mean))
            for t, w in weights.items()
            if counts[t]
        )
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], str(pair[1]["document_id"]), pair[1]["ordinal"]))
    return [{**r, "score": round(s, 8)} for s, r in scored[:limit]]


def split_original(original):
    pages = [i for i, c in enumerate(original) if c == "\f"]
    paragraphs = []
    start = 0
    for separator in re.finditer(r"(?:\r?\n)[ \t]*(?:\r?\n)+", original):
        paragraphs.append((start, separator.start()))
        start = separator.end()
    paragraphs.append((start, len(original)))
    pieces = []
    for para, (start, end) in enumerate(paragraphs, 1):
        while start < end:
            stop = min(start + 1800, end)
            if stop < end:
                line = original.rfind("\n", start + 1, stop)
                if line >= 0:
                    stop = line + 1
            fragment = original[start:stop]
            leading_space = len(fragment) - len(fragment.lstrip())
            if leading_space < len(fragment):
                first_content = start + leading_space
                last_content = start + len(fragment.rstrip()) - 1
                pieces.append(
                    {
                        "ordinal": len(pieces) + 1,
                        "start_offset": start,
                        "end_offset": stop,
                        "page_from": 1 + bisect_left(pages, first_content),
                        "page_to": 1 + bisect_left(pages, last_content),
                        "paragraph": para,
                        "text": fragment,
                    }
                )
            start = stop
    return pieces
