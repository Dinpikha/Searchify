"""Group only recorded skipped outcomes, once per report entry.

A pruned directory is not a count of the files inside it: those files were never
visited. Do not invent exclusion totals from scanner traversal metrics.
"""

from collections import Counter

LABELS = {
    "run_aborted_before_processing": "Not attempted — interrupted",
    "excluded_pattern": "Excluded by folder rules",
    "unsupported_file_type": "Unsupported extension",
    "size_restriction": "File size limit",
    "protected_file": "Protected or sensitive file",
    "protected_directory": "Protected directory",
    "unchanged": "Unchanged source metadata",
    "already_synchronized": "Already up to date",
    "processing_elsewhere": "Processing elsewhere",
    "already_completed": "Recorded completed",
    "internal_metadata": "Searchify internal metadata",
    "nested_registered_root": "Nested registered root",
    "sync_disabled": "Sync disabled",
    "symlink": "Symbolic link",
    "empty_or_binary": "Empty or binary content",
    "missing_file": "Missing file",
    "moved_file": "Moved file",
    "concurrent_claim_lost": "Claim owned by another worker",
    "concurrent_processing": "Processing elsewhere",
}


def groups(outcomes):
    """Count disjoint skip labels from recorded outcomes, excluding failures."""
    return dict(
        Counter(
            LABELS.get(row.get("reason"), "Other recorded skip")
            for row in outcomes
            if row.get("outcome") == "skipped"
        )
    )
