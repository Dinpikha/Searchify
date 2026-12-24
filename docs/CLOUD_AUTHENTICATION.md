# Live cloud status and interactive session recovery

Run `searchify status --live --directory PATH --no-scan`, or ask Searchify to
check the live cloud database for a selected folder. The existing chat plan and
approval remain required. Recorded status (`--recorded --offline`) is local history,
not a cloud verification, and never initiates authentication.

## What happens when the session expires

```text
Cloud Connection
  Session   Expired
  Provider  Supabase
  Action    Sign in required — awaiting your permission

Your cloud session has expired. Would you like to sign in again? [Y/n]
```

No refresh, password request or session update happens before consent. Enter
accepts the displayed default; EOF, Ctrl-C, “n”, or repeated invalid answers cancel.
After consent, Searchify tries one refresh using the existing target-bound refresh
token. A rejected/expired refresh token can fall back to one password sign-in.
Network/unknown refresh errors stop instead of asking for unnecessary credentials.

If needed, both email and password use hidden terminal input. These inputs bypass
the Ask Searchify loop, conversation memory and command history. If hidden input
cannot be provided, Searchify refuses the visible `getpass` fallback. No API key or
service-role credential is requested; ordinary user authentication is sufficient.

Successful authentication saves only validated session tokens using the existing
Supabase Keychain service and hashed target account. Passwords are never persisted.
Python/SDK request memory is not guaranteed to be zeroized. The recovery SDK client
disables automatic background token refresh and SDK session persistence; Keychain
remains the token store. The matching old in-memory client entry is invalidated so
normal callers can restore the new session through their existing path. Other
projects' sessions and cached clients remain untouched.

The same database path, selected directory and frozen connection settings are used
for exactly one new read-only verification attempt. No scan, upload, reconciliation,
sync, summary generation or embedding generation is started.

```text
Cloud Connection
  Session       Authenticated
  Provider      Supabase
  Verification  Completed
```

“Verification completed” means the metadata check finished, not that every file
was synced. The resulting counts and issues still distinguish incomplete, missing,
stale, duplicate and mismatched records.

If sign-in fails, is cancelled, or succeeds but the subsequent read is denied,
cloud counts remain unknown. Provider responses and exception text are not printed.
Credential, permission, network and Keychain failures use controlled messages.
There is no automatic password retry or second recovery loop.

## Non-interactive behavior

Piped/background runs can use an existing valid cached session. Missing, expired,
invalid or rejected sessions return authentication-required/not-verified status
with a nonzero exit code. They never initiate the recovery SDK flow or terminal
credential prompts. OS-managed Keychain access remains subject to the backend's
existing system-permission behavior.

To authenticate separately in an active Python environment, the existing entry
point is `python -m searchify.supabase_client`. This is a terminal command, not an
assistant allowlist action. Interactive recovery does not require this manual step.
`doctor --auth` remains a read-only inspection and never refreshes or signs in.

## Data and count boundaries

Metadata reads remain owner-scoped GETs on directory/file identities, hashes,
summary metadata and embedding metadata. They never select original contents,
summary bodies or vector values. Authentication uses the existing Supabase SDK
only after consent, and may update the provider's authentication session and the
target's Keychain entry; it does not write file/index/summary/vector records.

Recorded completion is historical. Visible cloud file rows and verified indexed
files are different units: a verified indexed file requires a unique active file
identity, matching index/source hashes, completed processing, the expected summary
version and embedding-model metadata. Source-file existence/current eligibility
is not established by these checks. Reads are bounded and not an atomic snapshot;
RLS-hidden rows cannot be distinguished from absent rows by an ordinary owner read.

## Implementation

- `repositories/cloud_status.py`: typed `CloudAuthenticationRequired` reasons;
  read-only repository, no prompts or refreshes. HTTP 401 permits recovery;
  HTTP 403 is reported as an access problem without a login loop.
- `services/cloud_status.py`: unknown counts plus a recovery signal, or the actual
  metadata comparison. No authentication side effects.
- `cli/cloud_connection.py`: TTY detection, consent, hidden input, connection stages,
  frozen configuration and one retry of the original request.
- `supabase_client.py`: existing session format/storage and authentication reused
  with optional callbacks and a bounded consented refresh path. Legacy callers retain
  their normal restore/login behavior.
- `cli/workspace.py`, `status_report.py`, `execution.py`, `action_review.py`: integration,
  connection/result rendering and no misleading sync-failure footer for status errors.
- `cli/capabilities.py`, `app.py`, `actions.py`: truthful access/effect documentation;
  the command allowlist and existing approval boundaries remain intact.

No schema, migrations, dependencies, runtime agents or cloud AI providers changed.

## Verification

`tests/test_cloud_auth_recovery.py` uses exclusively synthetic credentials, fake
Keychain storage and mocked SDK/cloud boundaries. Coverage includes session expiry,
refresh-token recovery/rejection, secure login, missing sessions, invalid credentials,
target isolation, Keychain failures, cancellation/EOF, non-interactive execution,
hidden-input fallback refusal, unchanged read scope, one retry, and correct failure UI.
The existing Supabase session and live-status suites remain required.

No production login, Keychain mutation or live Supabase query is required by these
tests. Reauthentication cannot bypass row-level permissions, and MFA/SSO flows not
supported by the existing password authenticator are not added here.

Validation for this revision: baseline **609 tests passed**; final **634 passed**,
including **25 new recovery tests**. Existing authentication/session-isolation,
privacy, live-status, approval and CLI regression tests remain enabled. Ruff source
lint and formatting passed, and the wheel includes the recovery module. Tests used
the isolated Python 3.15 environment; source also parses as Python 3.10, which is
not a substitute for running the full CI interpreter matrix.

Baseline/final evidence is in `/tmp/searchify-auth-recovery-baseline.log` and
`/tmp/searchify-auth-recovery-tests.log`; package-build output is in
`/tmp/searchify-auth-wheel.log`. The existing SQL-string trailing-space warning in
`searchify/indexer.py:94` remains outside this change. No real cloud authentication
or production Keychain mutation was performed during validation. Nothing was
staged, committed or pushed.
