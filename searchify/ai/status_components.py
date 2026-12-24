"""Compositional status requirements mapped to the existing single scoped verifier.

Components describe required evidence, not executable model instructions. One live
status operation already reads SQLite, cloud metadata and reconciles versions; a
second status query would duplicate work. Offline/declined reports retain the
requested cloud component explicitly as unverified.
"""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

_files = ContextVar("searchify_requested_status_files", default=())
_file = ContextVar("searchify_requested_status_file", default=None)
_pending = ContextVar("searchify_pending_files", default=False)
_complete = ContextVar("searchify_complete_status", default=False)


@dataclass(frozen=True)
class StatusComponents:
    """Required evidence facets; only the trusted verifier executes their reads."""

    operations: tuple[str, ...]
    requires_network: bool
    mutates_data: bool = False


def requirements(request):
    """Identify complete/local-plus-cloud evidence without authorizing a connection."""
    text = request.casefold()
    if re.search(r"\b(explain|how (?:do|can|to)|start|run|begin)\b", text):
        return None
    if re.search(
        r"(?:^|[;?!])\s*(?:(?:can|could|would) you\s+|please\s+)?(?:sync|upload|summari[sz]e|register|index)\b",
        text,
    ):
        return None
    if re.search(
        r"\b(saved|last|previous) (?:sync )?report\b|\breport history\b", text
    ):
        return None
    complete = bool(
        re.search(
            r"\b(complete|full)\b.*\b(report|status|synchronization)\b|\bis everything synchroni[sz]ed\b",
            text,
        )
    )
    cloud = bool(re.search(r"\b(cloud|supabase|remote)\b", text))
    status = bool(
        re.search(
            r"\b(status|progress|records|saved|stored|synced|synchroni[sz]ed|sync)\b",
            text,
        )
    )
    if not (complete or (cloud and status)):
        if pending_files(request):
            return StatusComponents(
                (
                    "read_local_registration",
                    "read_local_index",
                    "read_local_processing",
                    "list_pending_filenames",
                ),
                False,
            )
        return None
    offline = bool(
        re.search(
            r"\boffline\b|\brecorded\b|\bwithout (?:network|internet|connecting)\b|\b(?:no|don.t|do not) (?:network|connect|internet)\b",
            text,
        )
    )
    return StatusComponents(
        (
            "read_local_registration",
            "read_local_index",
            "read_local_processing",
            "verify_live_cloud_status",
            "reconcile_versions",
        ),
        not offline,
    )


def pending_files(request):
    return bool(
        re.search(
            r"\b(which|list|name|show)\b.*\bfiles\b.*\bpending\b|\bpending files\b",
            request,
            re.IGNORECASE,
        )
    )


def pending_active():
    return _pending.get()


def active_files():
    return _files.get()


def active_file():
    return _file.get()


def active():
    return _complete.get()


@contextmanager
def report_scope(request, selected_file=None, selected_files=()):
    files_token = _files.set(
        tuple(selected_files)
        if re.search(r"\b(those|these)(?: synced)? files\b", request, re.IGNORECASE)
        else ()
    )
    token = _complete.set(requirements(request) is not None)
    pending_token = _pending.set(pending_files(request))
    file_token = _file.set(
        selected_file
        if selected_file
        and re.search(r"\b(it|that file|this file)\b", request, re.IGNORECASE)
        and not re.search(r"\b(folder|directory)\b|(?:/|~/)", request)
        else None
    )
    try:
        yield
    finally:
        _complete.reset(token)
        _pending.reset(pending_token)
        _file.reset(file_token)
        _files.reset(files_token)
