# Respecting shallow folder requests

“Inspect just the outer directories of Desktop; do not peek inside” means a
one-level, folder-only listing. It does not authorize indexing, sync, hashing,
source review or recursive directory discovery.

The local interpreter returns explicit read limits alongside goal and subject.
`ai/request_limits.py` conservatively recognizes explicit restrictions in the
original request too; the model cannot omit them to grant itself more access.
Directory questions with those limits select the existing inspect capability.
Before any directory discovery, the session rechecks limits and refuses
incompatible operations, including injected planners and multi-step proposals.
Every execution still needs approval.

`inspect --directories-only PATH` lists immediate subfolders and skips file sizes
and contents. It never enumerates a child folder. Default `inspect PATH` remains
an immediate metadata listing of files and folders. Hidden/protected entries and
symbolic links retain existing exclusions. Output remains bounded by display and
scan limits.

For restricted requests, names resolve through known paths and direct-child path
checks. The resolver never descends while finding the target. If those checks do
not resolve a name, supply the full path; broader discovery is not substituted.

The interactive plan explains the intended listing, path, one-level access and
absence of changes. A blocked plan leads with “I stopped this plan. Nothing was
run,” then explains the mismatch. An incompatible operation is not presented as a
command ready for approval. This is a concise policy explanation, not model
chain-of-thought or a claim that any operation succeeded.

Validation is in [shallow-planning-validation.json](shallow-planning-validation.json).
The opt-in `tests/shallow_live.py` uses local Ollama, synthetic temporary folders,
a disposable SQLite database and empty Supabase credentials. Its directory guard
permits application report checks and the requested target, while rejecting
recursive discovery and child enumeration. The deterministic tests also trap
source-content reads and deliberately supply the wrong sync classification.

Limits: model language understanding is fallible. Explicit restriction recognition
is conservative and does not cover every possible paraphrase. Restrictive requests
whose only available operation exceeds the boundary are refused. Name resolution
under a shallow restriction is intentionally less extensive. These changes do not
add recursive browsing, arbitrary source reading or automatic execution.
