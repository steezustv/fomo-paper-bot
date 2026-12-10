"""Live SOL <-> token swaps.

Signing and sendTransaction run only when Settings.live_trading is true.
The keypair is passed in by the caller, which loads it from WALLET_PRIVATE_KEY.
This module does not read or log that variable.
"""

from __future__ import annotations

import asyncio
import logging
import time

from config import Settings
from execution.tx import (
    build_signed_swap,
    capped_priority_fee,
    encode_transaction,
    sign_serialized_transaction,
)
from execution.types import Fill

logger = logging.getLogger(__name__)

REFUSAL = "LIVE_TRADING is false; refusing to sign or send"


class LiveExecutor:
    def __init__(self, settings: Settings, jupiter, rpc, keypair=None):
        self.settings = settings
        self.jupiter = jupiter
        self.rpc = rpc
        self._keypair = keypair

    def _refused(self) -> Fill | None:
        if not self.settings.live_trading:
            return Fill.refused(REFUSAL)
        if self._keypair is None:
            return Fill(ok=False, side="", mint="", source="refused", reason="wallet key is not loaded")
        return None

    @property
    def pubkey(self) -> str:
        refused = self._refused()
        if refused:
            raise RuntimeError(refused.reason)
        return str(self._keypair.pubkey())

    async def buy(
        self,
        *,
        mint: str,
        symbol: str,
        size_usd: float,
        mid: float,
        sol_price: float,
        decimals: int,
    ) -> Fill:
        refused = self._refused()
        if refused:
            return refused
        if sol_price <= 0 or size_usd <= 0 or decimals < 0:
            return Fill(ok=False, side="buy", mint=mint, symbol=symbol, reason="bad buy inputs")
        fee_lamports = capped_priority_fee(
            self.settings.priority_fee_lamports, self.settings.max_priority_fee_lamports,
        ) + self.settings.network_fee_lamports
        lamports = int(size_usd / sol_price * 1_000_000_000) - fee_lamports
        if lamports <= 0:
            return Fill(ok=False, side="buy", mint=mint, symbol=symbol, reason="size does not cover fees")
        owner = str(self._keypair.pubkey())
        before_sol = await self.rpc.get_balance_lamports(owner)
        before_accounts = await self.rpc.get_token_accounts(owner)
        before_raw = int((before_accounts or {}).get(mint, {}).get("raw") or 0)
        return await self._swap(
            side="buy",
            input_mint=self.settings.sol_mint,
            output_mint=mint,
            amount_raw=lamports,
            mint=mint,
            symbol=symbol,
            decimals=decimals,
            mid=mid,
            sol_price=sol_price,
            owner=owner,
            before_sol=before_sol,
            before_raw=before_raw,
        )

    async def sell(self, position: dict, fraction: float, *, mid: float, sol_price: float) -> Fill:
        refused = self._refused()
        if refused:
            return refused
        fraction = max(0.0, min(1.0, fraction))
        decimals = int(position.get("decimals") or 0)
        raw_total = int(position.get("tokens_raw") or 0)
        sold_raw = raw_total if fraction >= 0.999 else int(raw_total * fraction)
        if sold_raw <= 0:
            return Fill(ok=False, side="sell", mint=position["mint"], symbol=position.get("symbol") or "", reason="no raw balance")
        owner = str(self._keypair.pubkey())
        before_sol = await self.rpc.get_balance_lamports(owner)
        before_accounts = await self.rpc.get_token_accounts(owner)
        mint = position["mint"]
        before_raw = int((before_accounts or {}).get(mint, {}).get("raw") or raw_total)
        return await self._swap(
            side="sell",
            input_mint=mint,
            output_mint=self.settings.sol_mint,
            amount_raw=sold_raw,
            mint=mint,
            symbol=position.get("symbol") or "",
            decimals=decimals,
            mid=mid,
            sol_price=sol_price,
            owner=owner,
            before_sol=before_sol,
            before_raw=before_raw,
        )

    async def _swap(self, **kw) -> Fill:
        refused = self._refused()
        if refused:
            return refused
        last_reason = "no attempt"
        for attempt in range(max(1, self.settings.live_max_retries)):
            signed, last_valid = await self._build_signed(
                kw["input_mint"], kw["output_mint"], kw["amount_raw"],
            )
            if signed is None:
                last_reason = "swap build failed"
                continue
            signature = await self._send_signed(signed)
            if not signature:
                last_reason = "send failed"
                continue
            confirmed = await self._confirm(signature, last_valid)
            fill = await self._fill_from_chain(signature, confirmed, **kw)
            if fill and fill.ok:
                fill.signature = signature
                return fill
            # The signature may have landed even if confirmation polling raced.
            drifted = await self._fill_from_balances(signature, **kw)
            if drifted and drifted.ok:
                return drifted
            last_reason = "confirmation failed" if not confirmed else "could not read fill"
            logger.warning(
                "event=live_retry attempt=%s mint=%s reason=%s signature=%s",
                attempt + 1, kw["mint"], last_reason, signature,
            )
        return Fill(
            ok=False, side=kw["side"], mint=kw["mint"], symbol=kw["symbol"],
            source="live", reason=last_reason,
        )

    async def _build_signed(self, input_mint: str, output_mint: str, amount_raw: int) -> tuple[bytes | None, int]:
        refused = self._refused()
        if refused:
            return None, 0
        taker = str(self._keypair.pubkey())
        build = await self.jupiter.build(
            input_mint, output_mint, amount_raw, taker, self.settings.slippage_bps,
        )
        priority = capped_priority_fee(
            self.settings.priority_fee_lamports, self.settings.max_priority_fee_lamports,
        )
        if build:
            cu = await self._choose_cu(build, priority)
            try:
                raw, last_valid = build_signed_swap(
                    build, self._keypair, cu_limit=cu, priority_fee_lamports=priority,
                )
                return raw, last_valid
            except Exception as exc:
                logger.warning("event=tx_build_failed error=%s", type(exc).__name__)
        # Fallback: Jupiter-assembled versioned tx, still signed here and sent on our RPC.
        # JupiterZ RFQ routes need a co-signer, so they are excluded.
        order = await self.jupiter.quote(
            input_mint,
            output_mint,
            amount_raw,
            taker=taker,
            slippage_bps=self.settings.slippage_bps,
            exclude_routers="jupiterz",
        )
        tx_b64 = (order or {}).get("transaction")
        if not tx_b64:
            return None, 0
        try:
            raw = sign_serialized_transaction(tx_b64, self._keypair)
        except Exception as exc:
            logger.warning("event=tx_sign_failed error=%s", type(exc).__name__)
            return None, 0
        last_valid = int((order or {}).get("lastValidBlockHeight") or 0)
        return raw, last_valid

    async def _choose_cu(self, build: dict, priority: int) -> int:
        fallback = min(self.settings.cu_limit_fallback, self.settings.max_cu)
        try:
            probe, _ = build_signed_swap(
                build, self._keypair, cu_limit=self.settings.max_cu, priority_fee_lamports=priority,
            )
        except Exception:
            return fallback
        units = await self.rpc.simulate(encode_transaction(probe))
        if not units:
            return fallback
        buffered = int(units * self.settings.cu_buffer) + 1_000
        return max(50_000, min(self.settings.max_cu, buffered))

    async def _send_signed(self, raw: bytes) -> str | None:
        if not self.settings.live_trading:
            raise RuntimeError(REFUSAL)
        return await self.rpc.send(encode_transaction(raw))

    async def _confirm(self, signature: str, last_valid: int) -> bool:
        deadline = time.monotonic() + self.settings.confirm_timeout_seconds
        while time.monotonic() < deadline:
            status = await self.rpc.signature_status(signature)
            if status:
                if status.get("err"):
                    return False
                if status.get("confirmationStatus") in {"confirmed", "finalized"}:
                    return True
            if last_valid:
                height = await self.rpc.block_height()
                if height is not None and height > last_valid:
                    return False
            await asyncio.sleep(1.0)
        return False

    async def _fill_from_chain(self, signature: str, confirmed: bool, **kw) -> Fill | None:
        if not confirmed:
            return None
        tx = await self.rpc.get_transaction(signature)
        if not isinstance(tx, dict) or not isinstance(tx.get("meta"), dict):
            return None
        meta = tx["meta"]
        if meta.get("err"):
            return None
        parsed = _balance_deltas(tx, kw["owner"], kw["mint"])
        if parsed is None:
            return None
        return _fill_from_deltas(parsed, signature=signature, source="chain", **kw)

    async def _fill_from_balances(self, signature: str, **kw) -> Fill | None:
        after_sol = await self.rpc.get_balance_lamports(kw["owner"])
        accounts = await self.rpc.get_token_accounts(kw["owner"])
        if after_sol is None or accounts is None or kw["before_sol"] is None:
            return None
        after_raw = int(accounts.get(kw["mint"], {}).get("raw") or 0)
        sol_delta = after_sol - int(kw["before_sol"])
        token_delta = after_raw - int(kw["before_raw"])
        if kw["side"] == "buy" and token_delta <= 0:
            return None
        if kw["side"] == "sell" and token_delta >= 0 and sol_delta <= 0:
            return None
        parsed = {
            "sol_delta_lamports": sol_delta,
            "token_delta_raw": token_delta,
            "fee_lamports": self.settings.network_fee_lamports,
            "decimals": kw["decimals"],
        }
        return _fill_from_deltas(parsed, signature=signature, source="chain_balance", **kw)


def _account_key(entry) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return entry.get("pubkey") or ""
    return ""


def _balance_deltas(tx: dict, owner: str, mint: str) -> dict | None:
    meta = tx["meta"]
    message = (tx.get("transaction") or {}).get("message") or {}
    keys = message.get("accountKeys") or []
    index = None
    for i, entry in enumerate(keys):
        if _account_key(entry) == owner:
            index = i
            break
    if index is None:
        return None
    pre_balances = meta.get("preBalances") or []
    post_balances = meta.get("postBalances") or []
    if index >= len(pre_balances) or index >= len(post_balances):
        return None

    def raw_for(side: str) -> tuple[int, int | None]:
        found = 0
        decimals = None
        for item in meta.get(side) or []:
            if item.get("mint") == mint and item.get("owner") == owner:
                token = item.get("uiTokenAmount") or {}
                found = int(token.get("amount") or 0)
                if token.get("decimals") is not None:
                    decimals = int(token["decimals"])
        return found, decimals

    pre_raw, _ = raw_for("preTokenBalances")
    post_raw, decimals = raw_for("postTokenBalances")
    return {
        "sol_delta_lamports": int(post_balances[index]) - int(pre_balances[index]),
        "token_delta_raw": post_raw - pre_raw,
        "fee_lamports": int(meta.get("fee") or 0),
        "decimals": decimals,
    }


def _fill_from_deltas(parsed: dict, *, signature: str, source: str, side: str, mint: str,
                      symbol: str, decimals: int, mid: float, sol_price: float, **_ignored) -> Fill | None:
    dec = parsed.get("decimals") if parsed.get("decimals") is not None else decimals
    token_delta = int(parsed["token_delta_raw"])
    sol_delta = int(parsed["sol_delta_lamports"]) / 1e9
    fee_sol = int(parsed.get("fee_lamports") or 0) / 1e9
    if side == "buy":
        tokens_raw = token_delta
        sol_amount = abs(sol_delta)  # already includes the fee
    else:
        tokens_raw = abs(token_delta)
        sol_amount = max(sol_delta, 0.0)
    if tokens_raw <= 0 or dec is None:
        return None
    tokens = tokens_raw / (10 ** int(dec))
    if tokens <= 0 or sol_price <= 0:
        return None
    usd = sol_amount * sol_price
    price = usd / tokens
    if mid > 0 and price > 0:
        slip = ((price / mid) - 1.0) * 10_000.0 if side == "buy" else ((mid / price) - 1.0) * 10_000.0
    else:
        slip = 0.0
    return Fill(
        ok=True,
        side=side,
        mint=mint,
        symbol=symbol,
        tokens=tokens,
        tokens_raw=tokens_raw,
        price_usd=price,
        usd_amount=usd,
        sol_amount=sol_amount,
        fee_usd=fee_sol * sol_price,
        fee_sol=fee_sol,
        slippage_bps=slip,
        price_impact_pct=0.0,
        source=source,
        signature=signature,
        decimals=int(dec),
        reason="confirmed transaction",
    )
