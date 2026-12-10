"""JSON-RPC helpers for mint safety, balances, send, and confirmation."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from config import Settings
from data.http_client import HostLimiter

logger = logging.getLogger(__name__)

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


class SolanaRpc:
    def __init__(self, settings: Settings, http: HostLimiter, session: aiohttp.ClientSession):
        self.settings = settings
        self.http = http
        self.session = session

    async def call(self, method: str, params: list) -> Any:
        result = await self.http.request(
            self.session,
            "POST",
            self.settings.rpc_url,
            json_body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        )
        if not result.ok or not isinstance(result.data, dict):
            return None
        if result.data.get("error"):
            logger.warning("event=rpc_error method=%s", method)
            return None
        return result.data.get("result")

    async def get_mint_info(self, mint: str) -> dict | None:
        result = await self.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        if not result or not result.get("value"):
            return None
        parsed = (((result["value"].get("data") or {}).get("parsed") or {}).get("info"))
        if not isinstance(parsed, dict):
            return None
        return parsed

    async def get_supply_ui(self, mint: str) -> tuple[float | None, int | None]:
        result = await self.call("getTokenSupply", [mint])
        value = (result or {}).get("value") if isinstance(result, dict) else None
        if not isinstance(value, dict):
            return None, None
        try:
            return float(value.get("uiAmount") or 0), int(value.get("decimals"))
        except (TypeError, ValueError):
            return None, None

    async def get_largest_holder_amounts(self, mint: str) -> list[float] | None:
        result = await self.call("getTokenLargestAccounts", [mint])
        value = (result or {}).get("value") if isinstance(result, dict) else None
        if not isinstance(value, list):
            return None
        amounts = []
        for item in value:
            try:
                amounts.append(float(item.get("uiAmount") or 0))
            except (TypeError, ValueError):
                continue
        return amounts

    async def get_balance_lamports(self, owner: str) -> int | None:
        result = await self.call("getBalance", [owner, {"commitment": "confirmed"}])
        if not isinstance(result, dict) or "value" not in result:
            return None
        try:
            return int(result["value"])
        except (TypeError, ValueError):
            return None

    async def get_token_accounts(self, owner: str) -> dict[str, dict] | None:
        """Map mint -> {raw, ui, decimals}. None means the RPC call failed."""
        merged: dict[str, dict] = {}
        for program in (TOKEN_PROGRAM, TOKEN_2022):
            result = await self.call(
                "getTokenAccountsByOwner",
                [owner, {"programId": program}, {"encoding": "jsonParsed", "commitment": "confirmed"}],
            )
            if result is None:
                return None
            for item in result.get("value") or []:
                info = (((item.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
                amount = info.get("tokenAmount") or {}
                mint = info.get("mint")
                if not mint:
                    continue
                try:
                    raw = int(amount.get("amount") or 0)
                    ui = float(amount.get("uiAmount") or 0)
                    decimals = int(amount.get("decimals") or 0)
                except (TypeError, ValueError):
                    continue
                current = merged.get(mint)
                if current is None or raw > current["raw"]:
                    merged[mint] = {"raw": raw, "ui": ui, "decimals": decimals}
        return merged

    async def get_transaction(self, signature: str) -> dict | None:
        result = await self.call(
            "getTransaction",
            [signature, {
                "encoding": "jsonParsed",
                "commitment": "confirmed",
                "maxSupportedTransactionVersion": 0,
            }],
        )
        return result if isinstance(result, dict) else None

    async def simulate(self, tx_b64: str) -> int | None:
        result = await self.call(
            "simulateTransaction",
            [tx_b64, {
                "encoding": "base64",
                "replaceRecentBlockhash": True,
                "sigVerify": False,
                "commitment": "processed",
            }],
        )
        value = (result or {}).get("value") if isinstance(result, dict) else None
        if not isinstance(value, dict) or value.get("err"):
            return None
        units = value.get("unitsConsumed")
        try:
            return int(units) if units is not None else None
        except (TypeError, ValueError):
            return None

    async def send(self, tx_b64: str) -> str | None:
        options = {
            "encoding": "base64",
            "skipPreflight": self.settings.skip_preflight,
            "preflightCommitment": "confirmed",
            "maxRetries": 2,
        }
        result = await self.call("sendTransaction", [tx_b64, options])
        return result if isinstance(result, str) else None

    async def signature_status(self, signature: str) -> dict | None:
        result = await self.call(
            "getSignatureStatuses",
            [[signature], {"searchTransactionHistory": True}],
        )
        if not isinstance(result, dict):
            return None
        values = result.get("value") or [None]
        status = values[0] if values else None
        return status if isinstance(status, dict) else None

    async def block_height(self) -> int | None:
        result = await self.call("getBlockHeight", [{"commitment": "confirmed"}])
        try:
            return int(result) if result is not None else None
        except (TypeError, ValueError):
            return None
