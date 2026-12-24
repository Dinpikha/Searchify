# Session feedback for route reuse

`cli/routing_feedback.py` implements a conservative first step toward adaptive
routing. It reuses a validated plan hint, not a result, embedding, permission or
model weight update. It adds no model, dependency, database table or background
profiling. The existing local interpreter remains the fallback.

## Learning lifecycle

Only single-step file searches and names-only inspections are eligible. Requests
with deictic/ordinal references, content reading, sequences or postprocessing are
excluded. Requests are matched exactly, including case and quoted literals; no
regex language rule or paraphrase is automatically induced from examples.

After a successful verified dispatch that returned file references, the next user
turn can acknowledge its interpretation. Exact positives such as thanks, good,
okay and that worked count as weak evidence. Two separately executed results must
receive feedback before the same context/request can use the cached route.
Repeated thanks for one result do not count twice. Silence, blank input, topic
changes and approvals are not positive training labels. Other control/help turns
clear pending feedback so an acknowledgment is not credited to an older result.

Recognized leading complaints remove and block the candidate for the remainder
of this session. A complaint with a new task continues to interpretation. Feedback
recognition is a limited explicit phrase vocabulary, not a universal sentiment
classifier; use `/feedback reset` to reliably forget all cached/rejected routes.
`/feedback` displays aggregate counts only. Positive feedback is not independent
proof of semantic correctness, so even a cached route retains every safety gate.

## Scope and privacy

Keys hash exact request text, cwd, discussed directory and the existing workspace/
policy fingerprint. Changed context misses the cache. Pending clarifications do
not use learned routes. Up to 64 candidates and 64 rejected keys are retained in
memory; no learned profile or raw training transcript is saved on exit/resume.
Proposals can retain query/path arguments in session memory just as normal plans
do, but the routing state is not included in model context or summary persistence.
Cross-session personalization needs a separately designed explicit opt-in policy.

A cache hit still goes through current semantic/schema checks, access limits,
path resolution, scope review, fresh approval, stale-state checks, local-only AI
dispatch and actual result verification. Search runs again and can return different
files; cached routing is not a stale search-result cache. Sync, source reads and
other modifying operations are not learned here.

Two broad fixed shortcuts were narrowed: file questions containing “this folder”
now reach interpretation unless they exactly ask for folder location, and a search
for documentation about deletion is no longer mistaken for a deletion request.
The closed command vocabulary and all execution restrictions remain in place.

## Verification

Baseline: 488 offline tests passed. Final: 501 passed, including 13 new unit/session
checks for thresholds, context/literal identity, rejection, bounds, cancellation,
no-result handling, help/feedback attribution, and actual approval-gated CLI reuse.
Ollama responses are mocked; these checks do not establish live small-model routing
accuracy or a production performance improvement. Ruff and source formatting pass.
The existing trailing-space warning in indexer.py's SQL string is unchanged.

## Supabase evidence is separate

`docs/phase1-local-pipeline-results.json` records an earlier disposable local-stack
run with real summary embeddings, persistence and pgvector retrieval. The saved
benchmark records eight synthetic files and seven queries. These artifacts are
historical evidence, not a live check of the user's current uploads. No production
Supabase data or credentials were accessed for this change. Dry-run does not write
embeddings; feedback-route reuse does not start sync or create missing embeddings.
