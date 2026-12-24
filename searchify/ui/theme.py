"""Shared terminal tokens and geometry; presentation policy, never permissions."""

from dataclasses import dataclass

MAX_WIDTH = 104
GUTTER = 2
PANEL_PADDING = (0, 1)
REPORT_LABEL_WIDTH = 23
BRAND = "bold magenta"
MUTED = "bright_black"
ACCENT = "cyan"
TONES = {
    "info": "cyan",
    "success": "green",
    "warning": "yellow",
    "error": "red",
    "cancelled": "bright_black",
    "auth": "yellow",
}
REPORT_COLORS = {
    "verified": TONES["success"],
    "recorded": TONES["info"],
    "info": TONES["info"],
    "pending": TONES["warning"],
    "partial": TONES["warning"],
    "unknown": TONES["warning"],
    "failed": TONES["error"],
    "missing": TONES["error"],
    "detail": MUTED,
}

LABELS = {
    "info": "Info",
    "success": "Done",
    "warning": "Attention",
    "error": "Error",
    "cancelled": "Cancelled",
    "auth": "Sign-in required",
}


@dataclass(frozen=True)
class Viewport:
    """One width calculation for panels, live displays and input at every resize."""

    columns: int
    centered: bool = True

    @property
    def width(self):
        return max(1, min(MAX_WIDTH, self.columns - GUTTER * 2))

    @property
    def left(self):
        return (self.columns - self.width) // 2 if self.centered else 0

    @property
    def right(self):
        return max(0, self.columns - self.width - self.left)
