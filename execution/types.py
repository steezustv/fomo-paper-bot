"""Fill records shared by paper and live execution."""

from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass
class Fill:
    ok: bool
    side: str
    mint: str
    symbol: str = ""
    tokens: float = 0.0
    tokens_raw: int = 0
    price_usd: float = 0.0
    usd_amount: float = 0.0
    sol_amount: float = 0.0
    fee_usd: float = 0.0
    fee_sol: float = 0.0
    slippage_bps: float = 0.0
    price_impact_pct: float = 0.0
    source: str = ""
    signature: str | None = None
    reason: str = ""
    decimals: int | None = None

    def as_log(self) -> dict:
        data = asdict(self)
        data.pop("ok", None)
        return data

    @staticmethod
    def refused(reason: str) -> "Fill":
        return Fill(ok=False, side="", mint="", source="refused", reason=reason)

    @staticmethod
    def zero(mint: str, side: str, reason: str, symbol: str = "") -> "Fill":
        return Fill(
            ok=True,
            side=side,
            mint=mint,
            symbol=symbol,
            price_usd=0.0,
            usd_amount=0.0,
            source="dead",
            reason=reason,
        )
