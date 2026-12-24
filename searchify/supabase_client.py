# Interactive Supabase authentication shared by owner-scoped repositories.
# SessionService validates target identities; keyring stores target-bound tokens.
# Authenticated clients are cached per target and API-key fingerprint, while
# read-only health diagnostics use a separate path that never refreshes sessions.

import hashlib
import json
from getpass import getpass

import keyring

from searchify.config.settings import settings
from searchify.services.session_service import (
    KEYRING_SERVICE,
    canonical_target,
    decode_session,
    session_account,
)
from supabase import Client, create_client

SERVICE = KEYRING_SERVICE
# Unscoped legacy sessions cannot be safely attributed and remain untouched.
_clients = {}


# Capture and validate the target and key together before any authentication work.
def _configuration(supabase_url=None, supabase_key=None):
    url = settings.SUPABASE_URL if supabase_url is None else supabase_url
    key = settings.SUPABASE_KEY if supabase_key is None else supabase_key
    if not url or not isinstance(key, str) or not key.strip():
        raise RuntimeError("Missing Supabase configuration.")
    return canonical_target(url), key


# Validate target-bound access/refresh tokens before replacing the matching keyring entry.
def save_session(session, supabase_url=None):
    target = canonical_target(
        settings.SUPABASE_URL if supabase_url is None else supabase_url
    )
    stored = json.dumps(
        {
            "target": target,
            "access_token": session.access_token,
            "refresh_token": session.refresh_token,
        }
    )
    decode_session(stored, target)
    keyring.set_password(SERVICE, session_account(target), stored)


# Delete only this target’s keyring entry; a missing entry is already logged out.
def clear_session(supabase_url=None):
    target = canonical_target(
        settings.SUPABASE_URL if supabase_url is None else supabase_url
    )
    try:
        keyring.delete_password(SERVICE, session_account(target))
    except keyring.errors.PasswordDeleteError:
        pass


# Construct an unauthenticated SDK client from validated configuration.
def create_supabase_client(
    supabase_url=None, supabase_key=None, *, session_recovery=False
) -> Client:
    target, key = _configuration(supabase_url, supabase_key)
    if session_recovery:
        from searchify.services.health_service import valid_supabase_url
        from supabase import ClientOptions

        if not valid_supabase_url(target):
            raise AuthenticationError(
                "The configured authentication target is invalid or insecure.",
                reason="configuration",
            )

        # Recovery is a bounded user-approved action, not a new background
        # refresh timer or an alternative persistent token store.
        return create_client(
            target,
            key,
            options=ClientOptions(auto_refresh_token=False, persist_session=False),
        )
    return create_client(target, key)


class AuthenticationError(RuntimeError):
    """Credential-free failure safe for the interactive recovery screen."""

    def __init__(self, message, *, reason="failed"):
        self.reason = reason
        super().__init__(message)


def authenticate(
    supabase_url=None,
    supabase_key=None,
    *,
    force_refresh=False,
    read_input=None,
    read_secret=None,
    notify=None,
):
    """Restore/login using existing target-bound storage, with one attempt per stage.

    Existing callers retain session restoration and normal terminal prompts.
    Consented recovery supplies secure input callbacks and force_refresh=True;
    network/unknown refresh failures then stop rather than ask for more secrets.
    No password is persisted. Only validated session tokens go to keyring.
    """
    target, key = _configuration(supabase_url, supabase_key)
    client = (
        create_supabase_client(target, key, session_recovery=True)
        if force_refresh
        else create_supabase_client(target, key)
    )
    report = notify or print
    ask = read_input or input
    password_input = read_secret or getpass
    stored = keyring.get_password(SERVICE, session_account(target))
    if stored:
        try:
            tokens = decode_session(stored, target)
        except ValueError:
            tokens = None
        if tokens is not None:
            try:
                response = (
                    client.auth.refresh_session(tokens["refresh_token"])
                    if force_refresh
                    else client.auth.set_session(
                        tokens["access_token"], tokens["refresh_token"]
                    )
                )
                if response.session and response.user:
                    try:
                        save_session(response.session, target)
                    except Exception:
                        if force_refresh:
                            raise AuthenticationError(
                                "The refreshed session could not be saved securely. Check Keychain access.",
                                reason="storage",
                            ) from None
                        raise
                    return client, response.user.id
            except AuthenticationError:
                raise
            except Exception as error:  # noqa: BLE001 - Provider bodies can contain credentials.
                code = str(getattr(error, "status", ""))
                if force_refresh and code not in {"400", "401", "403", "422"}:
                    raise AuthenticationError(
                        "Session refresh could not complete. Check the network and Keychain access, then retry.",
                        reason="network",
                    ) from None
            report(
                "Session restoration failed. Cached credentials were not displayed; sign in again."
            )
        clear_session(target)
    email = ask("Supabase email: ").strip()
    if not email:
        raise AuthenticationError(
            "Sign-in cancelled: email was not provided.", reason="cancelled"
        )
    password = password_input("Supabase password: ")
    if not email or not password:
        raise AuthenticationError(
            "Sign-in cancelled: email and password are required.", reason="cancelled"
        )
    try:
        response = client.auth.sign_in_with_password(
            {"email": email, "password": password}
        )
        if not response.session or not response.user:
            raise AuthenticationError("Authentication failed.")
    except AuthenticationError:
        raise
    except Exception as error:  # noqa: BLE001 - Never surface provider messages or credential payloads.
        code = str(getattr(error, "status", ""))
        if code in {"400", "401", "422"}:
            raise AuthenticationError(
                "Sign-in was rejected. Check your email and password.",
                reason="credentials",
            ) from None
        if code == "403":
            raise AuthenticationError(
                "Sign-in is not permitted for this account or project.",
                reason="permission",
            ) from None
        raise AuthenticationError(
            "Sign-in could not complete. Check your connection and provider availability.",
            reason="network",
        ) from None
    finally:
        # Do not retain plaintext beyond the one SDK request; Python cannot
        # guarantee zeroization of immutable strings or the SDK's request memory.
        password = None
    try:
        save_session(response.session, target)
    except Exception:  # noqa: BLE001 - Keyring messages may contain session values.
        raise AuthenticationError(
            "Signed in, but the login could not be saved securely. Check Keychain access.",
            reason="storage",
        ) from None
    report("Authentication successful.")
    return client, response.user.id


def reauthenticate(
    supabase_url=None,
    supabase_key=None,
    *,
    read_input=None,
    read_secret=None,
    notify=None,
):
    """Renew a consented session and invalidate only its matching SDK cache entry.

    The CLI owns consent and TTY checks. This function does not touch file tables,
    start sync, change target configuration, or retry a failed password request.
    """
    try:
        target, key = _configuration(supabase_url, supabase_key)
        authenticate(
            target,
            key,
            force_refresh=True,
            read_input=read_input,
            read_secret=read_secret,
            notify=notify,
        )
        # Normal sync callers restore the new keyring session through their
        # existing path; never hand them the timer-free recovery client.
        _clients.pop(target, None)
    except (EOFError, KeyboardInterrupt):
        raise
    except AuthenticationError:
        raise
    except Exception:  # noqa: BLE001 - Configuration/Keychain/SDK errors stay credential-free.
        raise AuthenticationError(
            "Cloud sign-in could not complete. Check provider configuration, network and Keychain access."
        ) from None


# Reuse a client only while both target URL and API-key fingerprint match.
def _authenticated_entry():
    target, key = _configuration()
    fingerprint = hashlib.sha256(key.encode()).digest()
    cached = _clients.get(target)
    if cached is None or cached[2] != fingerprint:
        client, owner = authenticate(target, key)
        cached = (client, owner, fingerprint)
        _clients[target] = cached
    return cached


# Resolve the authenticated SDK client; first use may prompt for credentials.
def get_client():
    return _authenticated_entry()[0]


# Return the same cached authentication identity used by repository owner filters.
def get_owner_id():
    return _authenticated_entry()[1]


# Evict this target’s client and tokens even if remote sign-out fails.
def logout():
    target = canonical_target(settings.SUPABASE_URL)
    cached = _clients.pop(target, None)
    if cached is not None:
        try:
            cached[0].auth.sign_out()
        except Exception:  # noqa: BLE001,S110 - sign-out failure is non-fatal
            pass
    clear_session(target)
    print("Logged out successfully.")


if __name__ == "__main__":
    client = get_client()
    print(f"Connected. User: {get_owner_id()}")
