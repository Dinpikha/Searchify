"""Session-only, feedback-confirmed reuse of narrow read-only plans.

This caches exact requests, not generalized language rules or permissions. A
successful command is only a candidate: two separate acknowledged results are
required. Silence is unknown feedback. Current context and all executor guards
still apply, and nothing here is written to chat history or sent to a model.
"""

import hashlib
import re
from collections import OrderedDict
from dataclasses import dataclass

from searchify.cli.actions import Proposal

POSITIVE = re.compile(
    r"(?:thanks|thank you|good|great|okay|ok|perfect|that worked|that['’]s right|yes that['’]s right)[.! ]*",
    re.IGNORECASE,
)
NEGATIVE = re.compile(
    r"(?:no[, ]+)?(?:that(?:['’]s| is) wrong|that didn['’]t work|"
    r"not what i (?:asked|wanted|meant)|you misunderstood|wrong result|wrong file)",
    re.IGNORECASE,
)
REFERENTIAL = re.compile(
    r"\b(it|that|this|these|those|them|previous|last|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|more|again|same|another)\b",
    re.IGNORECASE,
)


@dataclass
class Candidate:
    """Hold an immutable proposal and acknowledgments from separate executions."""

    proposal: Proposal
    confirmations: int = 0


class FeedbackRouter:
    """Bound personal routing hints to one session and fresh execution context."""

    def __init__(self, capacity=64):
        self.capacity = capacity
        self.candidates = OrderedDict()
        self.blocked = OrderedDict()
        self.pending = None

    @staticmethod
    def key(request, cwd, directory, fingerprint):
        """Hash exact text and scope/policy state; never normalize quoted arguments."""
        return hashlib.sha256(
            repr((request.strip(), str(cwd), directory, fingerprint)).encode()
        ).hexdigest()

    @staticmethod
    def eligible(request, proposal):
        """Restrict reuse to unambiguous read-only file searches and name listings."""
        action = proposal.action
        return (
            not REFERENTIAL.search(request)
            and action is not None
            and not proposal.steps
            and not proposal.after
            and not proposal.question
            and action.name in ("search", "inspect_folder")
            and not action.get("read_contents")
            and not action.get("directories_only")
        )

    def lookup(self, key):
        """Return a confirmed plan hint; execution still needs full validation."""
        candidate = self.candidates.get(key)
        if candidate and candidate.confirmations >= 2 and key not in self.blocked:
            self.candidates.move_to_end(key)
            return candidate.proposal
        return None

    def stage(self, key, request, proposal, report):
        """Await feedback only after a verified result containing real references."""
        self.pending = None
        if (
            key not in self.blocked
            and self.eligible(request, proposal)
            and report is not None
            and report.references
        ):
            self.pending = (key, proposal)

    def feedback(self, request):
        """Consume explicit feedback; silence or a topic change never promotes a rule.

        Returns (kind, consumed), or None for ordinary input. Corrections with a
        new task invalidate the prior candidate but continue through interpretation.
        """
        if self.pending is None:
            return None
        key, proposal = self.pending
        self.pending = None
        request = request.strip()
        negative = NEGATIVE.match(request)
        if negative:
            self.candidates.pop(key, None)
            self.blocked[key] = True
            self._bound(self.blocked)
            return "negative", not request[negative.end() :].strip(" .,!?")
        if not POSITIVE.fullmatch(request.strip()):
            return None
        candidate = self.candidates.get(key)
        if candidate is None or candidate.proposal != proposal:
            candidate = Candidate(proposal)
        candidate.confirmations += 1
        self.candidates[key] = candidate
        self.candidates.move_to_end(key)
        self._bound(self.candidates)
        return "positive", True

    def _bound(self, values):
        """Evict oldest entries without retaining an unbounded request history."""
        while len(values) > self.capacity:
            values.popitem(last=False)

    def reset(self):
        """Forget learned and rejected routes; no persisted state exists to delete."""
        self.candidates.clear()
        self.blocked.clear()
        self.pending = None

    def status(self):
        """Expose aggregate counts only, never stored queries or paths."""
        confirmed = sum(c.confirmations >= 2 for c in self.candidates.values())
        return f"Session routing: {confirmed} confirmed, {len(self.candidates) - confirmed} awaiting more feedback, {len(self.blocked)} rejected. Nothing is saved."
