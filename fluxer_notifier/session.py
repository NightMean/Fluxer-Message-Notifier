"""Fluxer account session: a configured token, or a registered instant account."""

from __future__ import annotations

import random
import time

from .captcha import captcha_token
from .fluxer import ApiError, FluxerClient
from .log import log

REGISTRATION_COOLDOWN = 6 * 3600


def register_account(client: FluxerClient, state: dict) -> dict:
    for _attempt in range(3):
        body = {
            "global_name": f"notifier{random.randint(1000, 9999)}",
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


def open_session(client: FluxerClient, state: dict, configured_token: str) -> None:
    """Give the client a working token.

    Registers an account when ``state`` has none or its token was rejected. A
    replacement is noted in ``state["replacement_account"]`` until the owner is told.
    """
    if configured_token:
        client.token = configured_token
        client.current_user()
        return
    if state.get("token"):
        client.token = state["token"]
        try:
            client.current_user()
            return
        except ApiError as exc:
            if exc.status != 401:
                raise
            log("stored session token rejected (401)")
            client.token = ""
    if time.time() - int(state.get("last_register_at") or 0) < REGISTRATION_COOLDOWN:
        raise ApiError(401, "SESSION_LOST", "token invalid and recent registration")
    replaced = bool(state.get("token"))
    result = register_account(client, state)
    client.token = state["token"] = result["token"]
    state["user_id"] = result["user_id"]
    state["joined_invites"] = {}
    if replaced:
        state["replacement_account"] = result["user"]["username"]
