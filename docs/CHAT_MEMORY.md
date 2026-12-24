# Chat IDs and summary-only memory

Every interactive chat receives a UUID. `/exit` offers:

- **c**: continue this same in-memory chat and ID.
- **s**: save a structured summary locally, then exit.
- **Enter**: exit without saving new context.

Ctrl-D/closed input exits without saving. A failed save keeps the chat open. Declining
a new summary does not update or remove previously saved summaries. An unsaved chat
ID cannot resume discarded in-memory history after the process exits.

```sh
searchify chat --list
searchify chat --resume CHAT_ID
searchify chat --fresh
```

The default new chat gets a new ID and reads the most recently saved summary plus
up to two ancestors. Its parent link is persisted only if this new chat is saved.
Explicit resume retains the selected ID and merges new notes with its saved notes;
saving updates one summary row, not a transcript or successive message rows. If the same saved ID is edited simultaneously in multiple windows, the last successful save wins; use separate new chat IDs for independent threads.
`--fresh` starts without prior notes. Listing summaries works without a TTY or model.

## Summary contents and bounds

Summaries retain distinct goals/questions, observed decisions and outcomes, recorded
operations with scope and verification status, discussed paths, historical access
requests, and the unresolved question/selected file. In-memory rolling notes cover
more than the recent six exchanges. Repeated notes are deduplicated. Old routine
detail is removed first when the configured size is exceeded; omitted counts and
ellipsis disclose compaction. This is a structured factual digest, not a lossless
transcript or unrestricted model-written narrative. No extra AI call creates it.

| Setting | Default | Valid range |
| --- | --- | --- |
| `SEARCHIFY_CHAT_SUMMARY_CHARS` | 6000 | 2000–12000 |
| `SEARCHIFY_CHAT_CONTEXT_CHARS` | 12000 | 6000–24000 |

The summary budget must leave at least 2000 characters of the conversation budget
for other context. Both budgets use serialized JSON characters, including escape
sequences. They are not token counts. Model input contains bounded recent exchanges,
a rolling digest and available saved summaries; it does not contain a whole-chat
transcript. The conversation budget covers those fields and current conversation
references. Existing limits on the full planning prompt and the model token window
remain separate. Critical scope is not truncated into a different executable path;
an over-budget critical context fails safely.

## Storage and privacy

The private SQLite sidecar is `<workspace database path>.chats.sqlite`. It is created
only on explicit save. The application stores versioned, validated JSON summaries,
chat IDs, parent IDs and save times. Reads use read-only SQLite connections; writes
are transactional and use parameterized statements. New database files use mode
0600. The scanner excludes the database and its WAL/SHM/journal sidecars.

There are no remote chat writes, embeddings, transcript files or new dependencies.
The primary workspace database and existing migrations are unchanged. Known secret
patterns and credential assignments are redacted; arbitrary personal information
is not automatically anonymized. Saved notes may contain sensitive user-supplied
context or paths, so saving remains an explicit choice. File/report bodies and
source bodies are not copied into the chat summary. Optional bounded review citations
and search path/provenance references can be retained; stored search descriptions
are not retained.

Loaded summaries are historical, potentially stale reference data. They do not
restore command approvals, pending live actions or current source verification. Historical
path/citation metadata may be restored; it grants neither current verification nor
directory-policy overrides. Current cwd and actual policy still apply.
Old instructions cannot authorize execution. Current files and online counts must
be checked anew through existing approved operations.

## Verification

[chat-memory-validation.json](chat-memory-validation.json) records the baseline,
tests, build and real local-model check. Deterministic tests cover consent, continue,
save/resume/link/fresh, context budgets and Unicode, older rolling notes, malformed
history, secret redaction, source-evidence exclusion, concurrent writes, scanner
exclusion and approval isolation.

The opt-in live test uses temporary synthetic files and empty Supabase configuration:

```sh
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/chat_history_live.py
```

It saves an approved synthetic inspection summary, starts a second chat, asks local
Ollama to recall the previous discussion, and verifies no operation is replayed and
no database write occurs when saving is declined. No real user documents or
production Supabase data are used. Existing live-test harnesses explicitly choose
the no-save exit option so their original assertions remain focused.

Personal-name questions use a separate answer path, never a chat recap. Searchify
uses explicit introductions such as “my name is Alex” or “call me Alex” in the
current session. Otherwise it offers to check saved summaries and waits for an
explicit yes. That read-only lookup checks up to 50 recent saved summaries for
explicit introductions in user topics; it does not infer identity from paths,
usernames, files or assistant replies. Conflicting introductions require a new
self-introduction. Changing the subject cancels the pending lookup. General
summary loading at chat startup remains unchanged. A name is persisted only as
part of a chat summary when the user explicitly saves that summary on exit.

Personal-name regression verification: baseline 439 tests passed; updated offline
suite 448 tests passed. Nine added tests cover consent, cancellation, semantic
routing, CLI integration, ambiguous/absent names, redacted failures and a read-only
lookup against a synthetic SQLite summary store. Ollama responses are mocked;
this verification makes no claim about live-model paraphrase accuracy.


## Concise save actions

“Save summary”, “Save this conversation” and “Remember this chat” save through the
existing opt-in local store and display only “Conversation summary saved locally.”
“Save summary and exit” exits only after successful saving. A failed save keeps the
chat open. Plain `/exit` retains the continue/save/discard choice. The summary is
displayed only on an explicit viewing request such as “Show me the saved summary.”
Chat IDs remain internal until requested through `searchify chat --list`; startup
and save acknowledgments do not print them automatically. See
[Composed status and search](COMPOSED_STATUS_SEARCH.md) for reference retention limits.

## Typed conversation state

Saved summaries optionally include the versioned [ConversationContext](CONVERSATION_CONTEXT.md): bounded file identities, evidence versions, workflow progress and historical observations. Saving does not preserve active confirmations or access grants. Restored unfinished tasks require replanning and fresh approval; cloud results restore as historical, never as a fresh live check.
