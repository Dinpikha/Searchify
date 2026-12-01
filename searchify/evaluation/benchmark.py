"""Metrics over the actual SearchService output, with explicit failure classes."""

import hashlib
import json
import math

BENCHMARK_VERSION = 1


def evaluate(search, dataset: dict, file_ids: dict[str, str], k: int = 3) -> dict:
    """IDs map stable dataset IDs to disposable DB IDs, never production records.

    MRR is truncated at K. Precision uses K as denominator even with fewer hits.
    Execution errors never masquerade as zero retrieval quality.
    """
    report = {
        "benchmark_version": BENCHMARK_VERSION,
        "dataset_version": dataset.get("version"),
        "dataset_sha256": hashlib.sha256(
            json.dumps(dataset, sort_keys=True).encode()
        ).hexdigest(),
        "k": k,
        "mrr_cutoff": k,
        "status": "execution_failed",
        "metrics": None,
        "configuration": {
            "retrieval": "SearchService -> SemanticSearch -> match_file_summaries",
            "embedding_model": search.embeddings.model_name,
            "dimensions": 768,
        },
    }
    try:
        if type(k) is not int or not 1 <= k <= 1000:
            raise ValueError("Invalid evaluation cutoff.")
        expected_ids = {file["id"] for file in dataset["files"]}
        if set(file_ids) != expected_ids or len(set(file_ids.values())) != len(
            file_ids
        ):
            raise ValueError("Dataset ID mapping is incomplete or ambiguous.")
        if not dataset["queries"]:
            raise ValueError("No evaluation queries.")
        inverse = {value: key for key, value in file_ids.items()}
        rows = []
        for query in dataset["queries"]:
            relevant = set(query["relevant"])
            if not relevant or not relevant <= expected_ids:
                raise ValueError("Invalid relevance labels.")
            result = search.search(query["text"], limit=k)
            ranked = [inverse[row["file_id"]] for row in result]
            if len(ranked) > k or len(set(ranked)) != len(ranked):
                raise ValueError("Invalid ranked results.")
            hits = len(relevant.intersection(ranked))
            reciprocal = next(
                (1 / rank for rank, file in enumerate(ranked, 1) if file in relevant),
                0.0,
            )
            rows.append(
                {
                    "query_id": query["id"],
                    "retrieved": ranked,
                    "expected": sorted(relevant),
                    "precision_at_k": hits / k,
                    "recall_at_k": hits / len(relevant),
                    "reciprocal_rank": reciprocal,
                }
            )
        metrics = {
            "precision_at_k": sum(row["precision_at_k"] for row in rows) / len(rows),
            "recall_at_k": sum(row["recall_at_k"] for row in rows) / len(rows),
            "mrr": sum(row["reciprocal_rank"] for row in rows) / len(rows),
        }
        thresholds = dataset.get("thresholds", {})
        if any(
            name not in metrics
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 <= value <= 1
            for name, value in thresholds.items()
        ):
            raise ValueError("Invalid quality threshold.")
        report.update(
            metrics=metrics,
            queries=rows,
            status="passed"
            if all(metrics[name] >= value for name, value in thresholds.items())
            else "evaluation_failed",
        )
    except Exception as error:  # noqa: BLE001 - Report execution failure by type, never raw content.
        report["error_type"] = type(error).__name__
        report["metrics"] = None
    return report
