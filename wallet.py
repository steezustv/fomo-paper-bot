"""Load a signing key from the environment. The key is never logged."""

from __future__ import annotations

import os


def wallet_secret_from_env() -> str:
    return os.environ.get("WALLET_PRIVATE_KEY", "").strip()


def load_keypair():
    secret = wallet_secret_from_env()
    if not secret:
        raise SystemExit("LIVE_TRADING is true but WALLET_PRIVATE_KEY is empty")
    try:
        from solders.keypair import Keypair
        return Keypair.from_base58_string(secret)
    except Exception:
        raise SystemExit("WALLET_PRIVATE_KEY is not a valid base58 secret key")
