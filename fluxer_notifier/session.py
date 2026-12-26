"""Fluxer account session: a configured token, or a registered instant account."""

from __future__ import annotations

import random
import time

from .captcha import captcha_token
from .fluxer import ApiError, FluxerClient
from .log import log

REGISTRATION_COOLDOWN = 6 * 3600
# A new account cannot read what the old one was verified for, so one rejection is not enough.
REJECTION_GRACE = 6 * 3600


def register_account(client: FluxerClient, state: dict, name: str = "") -> dict:
    """Create an instant account. ``name`` is its display name, from which Fluxer makes the username."""
    for _attempt in range(3):
        body = {
            "global_name": name or f"notifier{random.randint(1000, 9999)}",
            "consent": True,
            "date_of_birth": "1996-04-12",
        }
        try:
            result = client.request("POST", "/auth/register", body, retry=False)
        except ApiError as exc:
            if exc.code == "CAPTCHA_REQUIRED" and isinstance(exc.body, dict):
                headers = {"X-Captcha-Token": captcha_token(exc.body)}
                try:
                    result = client.request(
                        "POST", "/auth/register", body, headers, retry=False
                    )
                except ApiError as retry_exc:
                    log(f"register retry failed: {retry_exc.code} {retry_exc.body}")
                    continue
            else:
                log(f"register failed: {exc.code} {exc.body}")
                continue
        if result.get("token"):
            state["last_register_at"] = int(time.time())
            log(f"registered instant account {result['user']['username']}")
            return result
    raise RuntimeError("could not register a Fluxer account")


def open_session(
    client: FluxerClient, state: dict, configured_token: str, account_name: str = ""
) -> None:
    """Give the client a working token.

    Registers an account when ``state`` has none, or when its token has been rejected for
    ``REJECTION_GRACE``. The old account then stays in ``state["previous_accounts"]``, and the
    new one is noted in ``state["replacement_account"]`` until the owner is told.
    """
    if configured_token:
        client.token = configured_token
        try:
            use_invites_of(client.current_user()["id"], state)
        except ApiError as exc:
            if exc.status == 401:
                exc.add_note("FLUXER_TOKEN is no longer valid. Set a new one in the stack settings.")
            raise
        return
    if state.get("token"):
        client.token = state["token"]
        try:
            use_invites_of(client.current_user()["id"], state)
            state.pop("token_rejected_at", None)
            return
        except ApiError as exc:
            if exc.status != 401:
                raise
            log("stored session token rejected (401)")
            if time.time() - state.setdefault("token_rejected_at", time.time()) < REJECTION_GRACE:
                exc.add_note(
                    f"If this lasts for {REJECTION_GRACE // 3600} hours, the notifier registers a "
                    "new account, which you must then verify in each server. To avoid that, set "
                    "FLUXER_TOKEN to a valid token of the current account."
                )
                raise
            client.token = ""
    if time.time() - int(state.get("last_register_at") or 0) < REGISTRATION_COOLDOWN:
        exc = ApiError(401, "SESSION_LOST", "token invalid and recent registration")
        exc.add_note(
            "The notifier registered a new account less than "
            f"{REGISTRATION_COOLDOWN // 3600} hours ago, so it waits before it registers another. "
            "To use an existing account, set FLUXER_TOKEN."
        )
        raise exc
    replaced = bool(state.get("token"))
    result = register_account(client, state, account_name)
    if replaced:
        old = {"token": state["token"], "user_id": state.get("user_id")}
        state.setdefault("previous_accounts", []).append(old)
    client.token = state["token"] = result["token"]
    state["user_id"] = result["user_id"]
    state.pop("token_rejected_at", None)
    use_invites_of(result["user_id"], state)
    if replaced:
        state["replacement_account"] = result["user"]["username"]


def use_invites_of(user_id: str, state: dict) -> None:
    """Forget the accepted invites when they belong to another account."""
    if state.get("invites_account", state.get("user_id")) != user_id:
        state["joined_invites"] = {}
    state["invites_account"] = user_id
