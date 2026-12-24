"""Bounded owner-scoped GETs for verification; no SDK login/refresh or writes.

Use the same target-bound cached-session validation as read-only diagnostics.
Never select summaries, source text, vector values, or raw provider errors.
"""

import base64
import hashlib
import json
import time
import uuid
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from searchify.services.health_service import NoRedirects, valid_supabase_url
from searchify.services.session_service import (
    KEYRING_SERVICE,
    canonical_target,
    decode_session,
    session_account,
)


class CloudReadError(ValueError):
    """Only fixed, credential-free messages cross the presentation boundary."""


class CloudAuthenticationRequired(CloudReadError):
    """Typed recovery signal; repository reads themselves never authenticate."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(
            {
                "missing": "No cached cloud session. Sign in is required to verify cloud records.",
                "expired": "Your cloud session has expired. Sign in is required to verify cloud records.",
                "invalid": "The cached cloud session could not be validated. Sign in is required.",
                "rejected": "The cloud rejected the cached session. Sign in is required.",
            }[reason]
        )


def read_metadata(url, headers, timeout):
    """GET with exact row totals, bounded response size and no redirects/proxies."""
    try:
        opener = build_opener(ProxyHandler({}), NoRedirects())
        request = Request(
            url,
            headers={**headers, "Prefer": "count=exact", "Accept-Profile": "public"},
            method="GET",
        )
        with opener.open(request, timeout=timeout) as response:
            payload = response.read(1024 * 1024 + 1)
            if len(payload) > 1024 * 1024:
                raise ValueError
            content_range = response.headers.get("Content-Range", "")
            total = int(content_range.rsplit("/", 1)[1])
            return {"status": "available", "data": json.loads(payload), "total": total}
    except HTTPError as error:
        code = error.code
        error.close()
        return {"status": "unavailable", "http_status": code}
    except (OSError, ValueError, IndexError):
        return {"status": "unavailable"}


class CloudStatusRepository:
    """Read minimal metadata within a 20-second / 10,000-row request budget.

    Construction is inert. Authentication is consulted only after the operation
    is explicitly selected and approved. Returned counts concern visible RLS rows.
    """

    def __init__(self, settings=None, recorded_ids=()):
        if settings is None:
            from searchify.config.settings import settings
        self.settings = settings
        self.recorded_ids = tuple(recorded_ids)

    def _authenticate(self):
        """Read an unexpired target-bound session; never log in or refresh it."""
        try:
            target = canonical_target(self.settings.SUPABASE_URL)
            if not valid_supabase_url(target) or not self.settings.SUPABASE_KEY:
                raise CloudReadError(
                    "Cloud configuration is missing or invalid. Check provider setup."
                )
            import keyring

            stored = keyring.get_password(KEYRING_SERVICE, session_account(target))
            if not stored:
                raise CloudAuthenticationRequired("missing")
            token = decode_session(stored, target)["access_token"]
            part = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            owner = str(uuid.UUID(claims["sub"]))
            if claims.get("exp", 0) <= time.time():
                raise CloudAuthenticationRequired("expired")
            return (
                target,
                owner,
                {
                    "apikey": self.settings.SUPABASE_KEY,
                    "Authorization": "Bearer " + token,
                },
            )
        except CloudReadError:
            raise
        except Exception:  # noqa: BLE001 - Keyring errors must never expose cached credentials.
            raise CloudAuthenticationRequired("invalid") from None

    def _pages(self, table, columns, filters):
        """Require complete exact-count pages within the shared time/row budget."""
        if {"owner_id", "select", "order", "limit", "offset"}.intersection(filters):
            raise CloudReadError(
                "Cloud verification filters cannot override authenticated ownership or pagination."
            )
        rows = []
        expected_total = None
        order = "summary_id.asc" if table == "file_summary_embeddings" else "id.asc"
        for offset in range(0, 10000, 200):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise CloudReadError(
                    "Cloud verification timed out. No complete counts were verified; retry later."
                )
            query = {
                "select": columns,
                "owner_id": "eq." + self.owner,
                "order": order,
                "limit": 200,
                "offset": offset,
                **filters,
            }
            response = read_metadata(
                self.target + "/rest/v1/" + table + "?" + urlencode(query),
                self.headers,
                timeout=min(3, remaining),
            )
            if response.get("status") != "available":
                code = response.get("http_status")
                if code == 401:
                    raise CloudAuthenticationRequired("rejected")
                message = (
                    "Cloud permission or authentication was denied. Check the session and row-level access."
                    if code in (401, 403)
                    else "Cloud verification is unavailable or timed out. No complete counts were verified."
                )
                raise CloudReadError(message)
            page = response.get("data")
            total = response.get("total")
            if (
                type(total) is not int
                or total < 0
                or not isinstance(page, list)
                or not all(isinstance(row, dict) for row in page)
            ):
                raise CloudReadError(
                    "The cloud returned an invalid metadata response. No complete counts were verified."
                )
            if expected_total is not None and total != expected_total:
                raise CloudReadError(
                    "Cloud pagination changed during the read. No complete counts were verified; retry later."
                )
            expected_total = total
            self.rows_read += len(page)
            if self.rows_read > 10000:
                raise CloudReadError(
                    "This check exceeded its metadata budget. Use a smaller folder; no complete counts were verified."
                )
            rows.extend(page)
            if offset + len(page) == total:
                return rows
            if len(page) != 200 or offset + len(page) > total:
                raise CloudReadError(
                    "Cloud pagination changed or was truncated. No complete counts were verified; retry later."
                )
        raise CloudReadError(
            "This check exceeded its metadata budget. Use a smaller folder."
        )

    def read(self, directory):
        """Fetch selected-folder identities/hashes and summary/vector existence metadata.

        Read file identities twice to detect concurrent processing. This is not a
        cross-table database transaction; consumers must disclose that limitation.
        """
        from pathlib import Path, PurePosixPath

        from searchify.services.sync_status import normalized, within

        self.target, self.owner, self.headers = self._authenticate()
        self.deadline, self.rows_read = time.monotonic() + 20, 0
        target = normalized(directory)
        directories = self._pages("directories", "id,path,enabled", {})
        selected = {}
        for row in directories:
            raw_root = row.get("path")
            if not isinstance(raw_root, str):
                continue
            # Sync registrations legitimately store ~/ roots. Expand the same
            # home alias before testing absoluteness; otherwise every file below
            # such a root disappears from read-only verification. Do not accept
            # arbitrary relative roots or another user's ~name shorthand.
            if not (
                Path(raw_root).is_absolute()
                or raw_root == "~"
                or raw_root.startswith("~/")
            ):
                continue
            root = normalized(raw_root)
            if within(root, target) or within(target, root):
                selected[str(uuid.UUID(row["id"]))] = (root, row.get("enabled") is True)

        def files():
            found = []
            for identifier, (root, enabled) in selected.items():
                entries = self._pages(
                    "files",
                    "id,directory_id,relative_path,content_hash,status,summary_status,summary_updated_at",
                    {"directory_id": "eq." + identifier},
                )
                for row in entries:
                    if row.get("directory_id") != identifier:
                        raise CloudReadError(
                            "The cloud returned a file outside the selected directory identity."
                        )
                    relative = row.get("relative_path")
                    if not isinstance(relative, str):
                        raise CloudReadError(
                            "The cloud returned an invalid file identity."
                        )
                    rel = PurePosixPath(relative)
                    if rel.is_absolute() or ".." in rel.parts or "\\" in relative:
                        raise CloudReadError(
                            "The cloud returned an unsafe file identity."
                        )
                    path = normalized(root / relative)
                    if within(path, target) and within(path, root):
                        found.append(
                            {**row, "path": str(path), "directory_enabled": enabled}
                        )
            return found

        first = files()
        summaries, embeddings = [], []
        identifiers = list(dict.fromkeys(str(uuid.UUID(row["id"])) for row in first))
        for start in range(0, len(identifiers), 100):
            batch = identifiers[start : start + 100]
            summaries.extend(
                self._pages(
                    "file_summaries",
                    "id,file_id,source_content_hash,summary_version,updated_at",
                    {"file_id": "in.(" + ",".join(batch) + ")"},
                )
            )
        ids = list(dict.fromkeys(str(uuid.UUID(row["id"])) for row in summaries))
        for start in range(0, len(ids), 100):
            embeddings.extend(
                self._pages(
                    "file_summary_embeddings",
                    "summary_id,model_name,created_at",
                    {"summary_id": "in.(" + ",".join(ids[start : start + 100]) + ")"},
                )
            )
        second = files()
        # A recorded ID may survive a renamed/moved remote root. Probe only
        # those explicit IDs, under the same authenticated owner and RLS. Finding
        # one outside the requested path is diagnostic, not scope verification.
        known_ids = {row["id"] for row in first}
        missing_ids = []
        for value in self.recorded_ids:
            try:
                identifier = str(uuid.UUID(value))
            except (TypeError, ValueError, AttributeError):
                continue
            if identifier not in known_ids:
                missing_ids.append(identifier)
        recovered = []
        for start in range(0, len(missing_ids), 100):
            recovered.extend(
                self._pages(
                    "files",
                    "id,directory_id,relative_path,content_hash,status,summary_status",
                    {"id": "in.(" + ",".join(missing_ids[start : start + 100]) + ")"},
                )
            )
        return {
            "files": first,
            "summaries": summaries,
            "embeddings": embeddings,
            "files_after": second,
            "scope": {
                "visible_roots": len(directories),
                "matched_roots": len(selected),
            },
            "recorded_id_matches": [*first, *recovered],
            "context": {
                "project_ref": hashlib.sha256(self.target.encode()).hexdigest()[:16],
                "owner_ref": hashlib.sha256(self.owner.encode()).hexdigest()[:16],
                "schema": "public",
            },
        }
