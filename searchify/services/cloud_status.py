"""Compare visible cloud metadata with one read-only local inventory snapshot."""

from collections import defaultdict
from datetime import datetime, timezone

from searchify.repositories.cloud_status import (
    CloudAuthenticationRequired,
    CloudReadError,
    CloudStatusRepository,
)
from searchify.services.sync_status import snapshot


def _group(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def _finalize(result):
    """Keep unavailable/partial reads separate from absence and local history."""
    if result["cloud_records"] is None:
        for evidence in result["files"]:
            evidence["verification"] = "Verification unavailable"
    result["reconciliation"] = {
        "local_completed": sum(
            row["local_status"] == "completed" for row in result["files"]
        ),
        "remote_verified": result["verified_files"],
        "not_visible": result["missing"],
        "hash_mismatches": sum(
            row["verification"] == "Hash mismatch" for row in result["files"]
        )
        if result["cloud_records"] is not None
        else None,
        "unverified": sum(
            row["verification"] != "Cloud verified" for row in result["files"]
        ),
    }
    return result


def verify_cloud(db_path, directory, repository=None, settings=None):
    """Report matching file identities, never equate rows with original-file uploads.

    Verification requires one active file row, one same-hash summary of the current
    schema version, and one embedding metadata row for the configured model.
    Duplicate or changing identities are never counted as verified. No text or
    vectors are retrieved, so this does not judge summary quality or vector values.
    """
    if settings is None:
        from searchify.config.settings import settings
    local = snapshot(db_path, directory, include_files=True)
    result = {
        "local": local,
        "verified_at": None,
        "state": "not verified",
        "cloud_records": None,
        "verified_files": None,
        "missing": None,
        "mismatched": None,
        "remote_only": None,
        "duplicates": None,
        "processing": None,
        "issues": [],
        "authentication_required": None,
        "files": [
            {
                "path": row["path"],
                "local_status": row["status"] or "unrecorded",
                "remote_id": row.get("remote_id"),
                "reason": row.get("reason"),
                "verification": "Verification unavailable",
                "remote_write_acknowledged": None,
            }
            for row in local.get("records") or ()
        ],
        "context": None,
        "scope": None,
    }
    if local["database"] != "available":
        result["issues"].append(
            "The local index is unavailable; no cloud comparison was attempted."
        )
        return _finalize(result)
    try:
        reader = repository or CloudStatusRepository(
            settings,
            recorded_ids=[
                row.get("remote_id") for row in local["records"] if row.get("remote_id")
            ],
        )
        data = reader.read(directory)
        result["context"] = data.get("context")
        result["scope"] = data.get("scope")
        recorded_ids = {row["id"]: row for row in data.get("recorded_id_matches", ())}
        files = data["files"]
        by_path = _group(files, "path")
        summaries = _group(data["summaries"], "file_id")
        vectors = _group(data["embeddings"], "summary_id")
        before = {str(row["id"]): row for row in files}
        after = {str(row["id"]): row for row in data["files_after"]}
        changing = before != after or any(
            row.get("summary_status") == "processing" for row in files
        )
        verified = missing = mismatch = 0
        duplicates = sum(len(rows) - 1 for rows in by_path.values())
        duplicates += sum(max(0, len(rows) - 1) for rows in summaries.values())
        duplicates += sum(max(0, len(rows) - 1) for rows in vectors.values())
        for entry, evidence in zip(local["records"], result["files"]):
            rows = by_path.get(entry["path"], [])
            if not rows:
                missing += 1
                evidence["verification"] = (
                    "Recorded remote ID found outside selected path — scope mismatch"
                    if entry.get("remote_id") in recorded_ids
                    else "Not visible remotely to this account/scope"
                    if (data.get("scope") or {}).get("matched_roots", 1)
                    else "Verification unavailable — no visible matching cloud root"
                )
                continue
            row = rows[0]
            derived = summaries.get(row["id"], [])
            vector = vectors.get(derived[0]["id"], []) if len(derived) == 1 else []
            consistent = (
                len(rows) == len(derived) == len(vector) == 1
                and entry["hash"]
                and row.get("content_hash") == entry["hash"]
                and derived[0].get("source_content_hash") == entry["hash"]
                and derived[0].get("summary_version") == settings.SUMMARY_VERSION
                and vector[0].get("model_name") == settings.EMBEDDING_MODEL
                and row.get("directory_enabled") is True
                and row.get("status") in ("indexed", "metadata_only")
                and row.get("summary_status") == "completed"
                and before.get(row["id"]) == after.get(row["id"])
            )
            if consistent and not changing:
                verified += 1
                evidence["verification"] = "Cloud verified"
            else:
                mismatch += 1
                if changing:
                    evidence["verification"] = (
                        "Verification unavailable — cloud changed during check"
                    )
                elif not entry["hash"]:
                    evidence["verification"] = (
                        "Verification unavailable — indexed hash missing"
                    )
                elif row.get("content_hash") != entry["hash"] or (
                    len(derived) == 1
                    and derived[0].get("source_content_hash") != entry["hash"]
                ):
                    evidence["verification"] = "Hash mismatch"
                else:
                    evidence["verification"] = "Cloud metadata incomplete or mismatched"

        local_paths = {entry["path"] for entry in local["records"]}
        result.update(
            state="partial observation" if changing else "live observation",
            verified_at=datetime.now(timezone.utc).isoformat(),
            cloud_records=len(files),
            summary_records=len({row["id"] for row in data["summaries"]}),
            verified_files=verified,
            missing=missing,
            mismatched=mismatch,
            remote_only=sum(path not in local_paths for path in by_path),
            duplicates=duplicates,
            processing=sum(row.get("summary_status") == "processing" for row in files),
        )
        if result["scope"] and not result["scope"]["matched_roots"]:
            result["issues"].append(
                "No visible cloud directory matched this folder. Check registration paths and the signed-in project/account; RLS may hide a root. No absence or deletion is proven."
            )
        if any(
            row["verification"].startswith("Recorded remote ID found")
            for row in result["files"]
        ):
            result["issues"].append(
                "Recorded file IDs exist under a different visible path. Check moved roots or path aliases before considering a resync."
            )
        if changing:
            result["issues"].append(
                "Cloud records changed or were processing during the check; retry after processing settles. No files are marked verified by this check."
            )
        if missing:
            result["issues"].append(
                "Some indexed paths have no visible cloud file row. They may be unsynced, moved, removed, or hidden by row-level access."
            )
        if mismatch:
            result["issues"].append(
                "Some paths have outdated hashes, missing summaries/vectors, incompatible models, disabled roots, or incomplete processing."
            )
        if result["remote_only"]:
            result["issues"].append(
                "Cloud-only paths may be from another device, moved/deleted files, or an older local inventory. Nothing was deleted."
            )
        if duplicates:
            result["issues"].append(
                "Duplicate identities were observed; affected files are not verified."
            )
        if local["indexed"] == 0:
            result["issues"].append(
                "No indexed files are available for comparison; an empty inventory does not prove the folder is fully synced."
            )
        # A local writer can commit while cloud reads are in flight. Do not use
        # the initial hashes as a claim about the newer inventory.
        latest = snapshot(db_path, directory, include_files=True)
        if latest["database"] != "available" or latest["records"] != local["records"]:
            result["verified_files"] = 0
            result["state"] = "partial observation"
            for evidence in result["files"]:
                evidence["verification"] = (
                    "Verification unavailable — local inventory changed"
                )
            result["issues"].append(
                "The local inventory changed during verification. Retry for a consistent comparison."
            )
    except CloudAuthenticationRequired as error:
        result["authentication_required"] = error.reason
        result["issues"].append(str(error))
    except CloudReadError as error:
        result["issues"].append(str(error))
    except Exception:  # noqa: BLE001 - Never display SDK responses, keys or metadata payloads.
        result["issues"].append(
            "Cloud metadata could not be validated. No complete counts were verified."
        )
    return _finalize(result)
