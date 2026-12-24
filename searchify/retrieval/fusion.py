"""Reciprocal-rank fusion for bounded semantic and exact-filename candidates.

Scores compare positions in two rankings, not relevance probabilities. Filename
matches never acquire fabricated summaries or semantic similarity values.
"""


def reciprocal_rank_fusion(semantic, lexical, limit, offset=60):
    """Deduplicate by validated path, retain actual evidence and break ties stably."""
    scores, rows = {}, {}
    for ranking in (semantic, lexical):
        seen = set()
        for rank, row in enumerate(ranking, 1):
            path = row["path"]
            if path in seen:
                continue
            seen.add(path)
            scores[path] = scores.get(path, 0) + 1 / (offset + rank)
            rows.setdefault(path, row)
    return [
        rows[path]
        for path in sorted(rows, key=lambda path: (-scores[path], path))[:limit]
    ]
