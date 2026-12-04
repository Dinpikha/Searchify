"""Current-request presentation preferences; never permissions to access data."""

import re

FORMATS = ("auto", "paragraph", "bullets", "table")


def request_language(request):
    # Literal search strings/paths are data, not presentation/privacy instructions.
    text = request
    text = re.sub(r'"[^"\n]*"|(?<!\w)\x27[^\x27\n]*\x27(?!\w)|`[^`\n]*`', " ", text)
    text = re.sub(r"(?<!\w)(?:/|~/|\./|\.\./)\S+", " ", text)
    return text.casefold().replace("’", "'")


def requested_format(request):
    text = request_language(request)
    choices = []
    excluded = set()
    for style, pattern in (
        ("paragraph", r"\bparagraphs?\b"),
        ("bullets", r"\bbullet(?:ed|s| points?)?\b"),
        ("table", r"\btable\b"),
    ):
        for match in re.finditer(pattern, text):
            prefix = text[max(0, match.start() - 60) : match.start()]
            negative = re.search(
                r"(?:\b(?:no|not|without)\s+(?:(?:in|as)\s+)?(?:a\s+)?|"
                r"\b(?:don't|do not|never)\s+(?:use|make(?: it)?|give(?: me)?|write(?: it)?|put(?: it)?)(?:\s+(?:in|as))?\s+(?:a\s+)?)$",
                prefix,
            )
            if negative:
                excluded.add(style)
            else:
                choices.append((match.start(), style))
    if choices:
        return max(choices)[1]
    if "paragraph" in excluded:
        return "bullets"
    if excluded or re.search(r"\b(?:summarize|summarise|summary|overview)\b", text):
        return "paragraph"
    return "auto"
