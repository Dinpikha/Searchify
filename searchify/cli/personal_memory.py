"""Personal names come from explicit introductions, never filesystem inference."""

import re
import sqlite3

from searchify.cli import output

INTRO = re.compile(
    r"(?:my name is|my name['’]s|call me|you can call me|i am called) "
    r"([^\W\d_]+(?:[ '\u2019-][^\W\d_]+){0,5})[.!]?",
    re.IGNORECASE,
)
QUESTION = re.compile(
    r"(?:(?:what(?:['’]s| is)|whats) my name|do you (?:know|remember) my name|"
    r"(?:can|could) you (?:tell me|recall|remember) my name|who am i)[?! .]*",
    re.IGNORECASE,
)
YES = {"y", "yes", "yes please", "sure", "go ahead"}
NO = {"n", "no", "no thanks", "no thank you"}


def introduction(text):
    """Accept explicit self-introductions rather than inferring identity from files or usernames."""
    match = INTRO.fullmatch(text.strip())
    return match[1] if match and len(match[1]) <= 80 else None


def answer(request, memory):
    """Offer a separate, explicit consent step; this function never reads storage."""
    memory.pending = None
    if memory.personal_name:
        message = f"You introduced yourself as {memory.personal_name}."
    else:
        message = (
            "You haven’t shared your name in this chat yet. "
            "Would you like me to check your saved chat summaries? [y/N]"
        )
        memory.pending_name_recall = True
    output.line(message)
    memory.remember(request, message)


def handle(request, memory, store):
    """Return True only for personal-name interactions, without running commands."""
    text = request.strip()
    normalized = text.lower().rstrip(".!?")
    pending = memory.pending_name_recall
    memory.pending_name_recall = False
    name = introduction(text)
    if name:
        memory.personal_name = name
        message = f"Nice to meet you, {name}."
    elif QUESTION.fullmatch(text):
        answer(request, memory)
        return True
    elif pending and normalized in YES:
        try:
            names = []
            for chat_id, _ in store.list(50):
                record = store.load(chat_id)
                if record is None:
                    continue
                for topic in record["summary"]["topics"]:
                    candidate = introduction(topic)
                    if candidate and candidate.casefold() not in {
                        n.casefold() for n in names
                    }:
                        names.append(candidate)
            if len(names) == 1:
                memory.personal_name = names[0]
                message = f"In a saved chat, you introduced yourself as {names[0]}."
            elif names:
                message = "Saved chats contain different introductions. What should I call you?"
            else:
                message = "I couldn’t find a clear introduction in the saved summaries I checked. What should I call you?"
        except (OSError, ValueError, sqlite3.Error):
            message = "I couldn’t read the saved summaries. What should I call you?"
    elif pending and normalized in NO:
        message = "No problem. What should I call you? You can say ‘call me Alex’."
    else:
        return False
    output.line(message)
    memory.remember(request, message)
    return True
