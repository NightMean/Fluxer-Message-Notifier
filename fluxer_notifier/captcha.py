"""Solver for the ALTCHA proof of work that Fluxer asks for on registration."""

from __future__ import annotations

import base64
import hashlib
import json
import time

from .log import log


def solve_altcha(challenge: dict) -> dict:
    params = challenge["parameters"]
    nonce = bytes.fromhex(params["nonce"])
    salt = bytes.fromhex(params["salt"])
    prefix = bytes.fromhex(params["keyPrefix"])
    cost = int(params["cost"])
    key_len = int(params.get("keyLength") or 32)
    started = time.monotonic()
    counter = 0
    while counter < 3_000_000:
        if counter % 200 == 0 and time.monotonic() - started > 120:
            raise RuntimeError("captcha solve timed out")
        key = hashlib.pbkdf2_hmac(
            "sha256", nonce + counter.to_bytes(4, "big"), salt, cost, key_len
        )
        if key.startswith(prefix):
            log(f"captcha solved (counter={counter}, {time.monotonic() - started:.1f}s)")
            return {"counter": counter, "derivedKey": key.hex()}
        counter += 1
    raise RuntimeError("captcha counter bound exhausted")


def captcha_token(body: dict) -> str:
    challenge = body["altcha_challenge"]
    solution = solve_altcha(challenge)
    payload = {
        "challenge": {
            "parameters": challenge["parameters"],
            "signature": challenge["signature"],
        },
        "solution": solution,
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()
