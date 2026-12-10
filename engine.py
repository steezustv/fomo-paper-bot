"""Scan, gate, size, and manage positions. Executors only fill; this module persists."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from agents.checks import full_evaluation
from config import kill_switch_tripped
from data.fetchers import get_new_solana_pools, get_token_info_dexscreener, get_trending_solana
from data.rugcheck import fetch_summary
from execution.pricing import to_raw
from execution.types import Fill
from logging_setup import log
from risk.limits import RiskSnapshot, approve_order, size_order
from strategy.exits import ExitDecision, evaluate_exit, parse_time
from strategy.gates import (
    judge_authorities,
    judge_holders,
    judge_liquidity,
    judge_pool_age,
    judge_rugcheck,
    judge_sell_quote,
)
from strategy.seen import retry_after

logger = logging.getLogger("bot")


def merge_token(base: dict, info: dict | None) -> dict:
    token = dict(base)
    token["mint"] = base.get("mint") or base.get("base_token_address")
    if not info:
        return token
    for key, value in info.items():
        if value is None:
            continue
        if key == "liquidity_usd":
            token["liquidity_usd"] = max(float(token.get("liquidity_usd") or 0), float(value or 0))
        elif key == "created_at":
            token["created_at"] = token.get("created_at") or value
        else:
            token[key] = value
    return token


class Bot:
    def __init__(self, settings, db, market, paper, live, rpc, jupiter, session, http, alerts, stop: asyncio.Event):
        self.settings = settings
        self.db = db
        self.market = market
        self.paper = paper
        self.live = live
        self.rpc = rpc
        self.jupiter = jupiter
        self.session = session
        self.http = http
        self.alerts = alerts
        self.stop = stop
        self.trade_lock = asyncio.Lock()
        self._halt_reason = ""

    async def startup(self) -> None:
        mode = "live" if self.settings.live_trading else "paper"
        if self.settings.live_trading:
            await self.reconcile()
            log(logger, logging.INFO, "startup", mode=mode, pubkey=self.live.pubkey, db=self.settings.db_path)
        else:
            log(logger, logging.INFO, "startup", mode=mode, db=self.settings.db_path)
        await self.db.log_event("info", f"bot started mode={mode}")

    async def reconcile(self) -> None:
        if not self.settings.live_trading or self.live is None:
            return
        owner = self.live.pubkey
        accounts = await self.rpc.get_token_accounts(owner)
        lamports = await self.rpc.get_balance_lamports(owner)
        if accounts is None or lamports is None:
            raise SystemExit("refusing to start live: wallet reconcile failed")
        known = set()
        for pos in await self.db.open_positions():
            if pos.get("mode") != "live":
                continue
            known.add(pos["mint"])
            chain = accounts.get(pos["mint"])
            if chain is None or int(chain["raw"]) == 0:
                await self.db.apply_exit(
                    pos["id"],
                    exit_price=0.0,
                    proceeds_usd=0.0,
                    sold_tokens=float(pos.get("tokens") or 0),
                    sold_raw=int(pos.get("tokens_raw") or 0),
                    reason="reconcile: wallet balance is zero",
                    fraction=1.0,
                    message=f"reconcile flat {pos.get('symbol')}",
                )
                log(logger, logging.WARNING, "reconcile_flat", mint=pos["mint"], symbol=pos.get("symbol"))
            elif int(chain["raw"]) != int(pos.get("tokens_raw") or 0):
                await self.db.adjust_tokens(pos["id"], float(chain["ui"]), int(chain["raw"]))
                log(logger, logging.INFO, "reconcile_adjust", mint=pos["mint"], tokens=chain["ui"])
        sol_price = await self.market.sol_price() or 0.0
        for mint, chain in accounts.items():
            if mint in known or mint in {self.settings.sol_mint, self.settings.usdc_mint}:
                continue
            if float(chain["ui"]) <= 0 or int(chain["raw"]) <= 0:
                continue
            quote = await self.jupiter.quote(mint, self.settings.sol_mint, int(chain["raw"]))
            usd = float(quote.get("outUsdValue") or 0) if quote else 0.0
            if usd < 1.0 or float(chain["ui"]) <= 0:
                continue
            price = usd / float(chain["ui"])
            await self.db.apply_entry(
                mint=mint,
                symbol=mint[:4],
                name=mint[:4],
                mode="live",
                entry_price=price,
                size_usd=usd,
                tokens=float(chain["ui"]),
                tokens_raw=int(chain["raw"]),
                decimals=int(chain["decimals"]),
                stop_price=price * (1.0 - self.settings.stop_pct / 100.0),
                trail_pct=self.settings.trail_pct,
                size_sol=(usd / sol_price) if sol_price else 0.0,
                entry_sol=(usd / sol_price) if sol_price else 0.0,
                notes="reconciled from wallet",
                message=f"reconcile adopt {mint[:4]}",
            )
            log(logger, logging.WARNING, "reconcile_adopt", mint=mint, usd=usd, tokens=chain["ui"])

    async def status(self) -> dict:
        balance = await self.db.balance()
        positions = await self.db.open_positions()
        risk = await self.db.risk_state()
        unrealized = 0.0
        rows = []
        for pos in positions:
            last = pos.get("last_price")
            mark_usd = None
            if last:
                mark_usd = float(pos.get("tokens") or 0) * float(last)
                unrealized += mark_usd - float(pos.get("remaining_cost_usd") or 0)
            rows.append({
                "symbol": pos.get("symbol"),
                "mode": pos.get("mode"),
                "cost_usd": float(pos.get("remaining_cost_usd") or 0),
                "entry": float(pos.get("entry_price") or 0),
                "last": float(last) if last else None,
                "high": float(pos.get("high_water_price") or 0),
            })
        sol_balance = None
        if self.settings.live_trading and self.live is not None:
            lamports = await self.rpc.get_balance_lamports(self.live.pubkey)
            if lamports is not None:
                sol_balance = lamports / 1e9
        return {
            "mode": "live" if self.settings.live_trading else "paper",
            "balance_usd": balance,
            "sol_balance": sol_balance,
            "open": len(positions),
            "positions": rows,
            "daily_pnl_usd": float(risk.get("realized_pnl_usd") or 0),
            "daily_pnl_sol": float(risk.get("realized_pnl_sol") or 0),
            "consecutive_losses": int(risk.get("consecutive_losses") or 0),
            "halted": bool(risk.get("entries_halted")) or kill_switch_tripped(self.settings),
            "halt_reason": risk.get("halt_reason") or ("kill switch" if kill_switch_tripped(self.settings) else ""),
            "unrealized_usd": unrealized,
        }

    async def log_status(self) -> None:
        snap = await self.status()
        log(
            logger, logging.INFO, "status",
            mode=snap["mode"],
            balance_usd=snap["balance_usd"],
            sol_balance=snap["sol_balance"],
            open=snap["open"],
            daily_pnl_usd=snap["daily_pnl_usd"],
            unrealized_usd=snap["unrealized_usd"],
            consecutive_losses=snap["consecutive_losses"],
            halted=snap["halted"],
            halt_reason=snap["halt_reason"] or None,
        )
        for row in snap["positions"]:
            log(
                logger, logging.INFO, "position",
                symbol=row["symbol"], mode=row["mode"], cost_usd=row["cost_usd"],
                entry=row["entry"], last=row["last"], high=row["high"],
            )

    async def manage_positions(self) -> None:
        if kill_switch_tripped(self.settings) and self.settings.kill_switch_mode == "flatten":
            await self.flatten("kill_switch")
            return
        sol_price = await self.market.sol_price() or 0.0
        for pos in await self.db.open_positions():
            if self.stop.is_set():
                return
            if pos.get("mode") == "live" and not self.settings.live_trading:
                log(logger, logging.WARNING, "skip_live_position", symbol=pos.get("symbol"), mint=pos.get("mint"),
                    reason="LIVE_TRADING is false")
                continue
            mark = await self.market.mark(pos)
            decision = evaluate_exit(
                pos,
                mark_price=mark.price,
                liquidity=mark.liquidity,
                fetch_ok=mark.fetch_ok,
                rate_limited=mark.rate_limited,
                now=datetime.now(timezone.utc),
                settings=self.settings,
            )
            if decision.needs_spike_confirm:
                confirmed = await self.market.confirm_spike(pos, decision.mark_price)
                if confirmed is None:
                    log(logger, logging.INFO, "spike_suppressed", symbol=pos.get("symbol"), mark=decision.mark_price,
                        pnl_pct=decision.pnl_pct)
                    await self.db.update_mark(
                        pos["id"], price=pos.get("last_price"), high_water=float(pos.get("high_water_price") or pos["entry_price"]),
                        failures=int(pos.get("fetch_failures") or 0), liquidity=mark.liquidity,
                    )
                    continue
                decision = evaluate_exit(
                    pos,
                    mark_price=confirmed.price,
                    liquidity=mark.liquidity,
                    fetch_ok=True,
                    rate_limited=False,
                    now=datetime.now(timezone.utc),
                    settings=self.settings,
                    mark_confirmed=True,
                )
                confirmed.liquidity = mark.liquidity
                mark = confirmed
            if decision.action == "hold":
                await self.db.update_mark(
                    pos["id"],
                    price=decision.mark_price if decision.mark_price > 0 else pos.get("last_price"),
                    high_water=decision.high_water,
                    failures=decision.fetch_failures,
                    liquidity=mark.liquidity,
                )
                continue
            await self._execute_exit(pos, decision, mark, sol_price)

    async def flatten(self, reason: str) -> None:
        sol_price = await self.market.sol_price() or 0.0
        for pos in await self.db.open_positions():
            if self.stop.is_set():
                return
            if pos.get("mode") == "live" and not self.settings.live_trading:
                continue
            mark = await self.market.mark(pos)
            price = mark.price or 0.0
            decision = ExitDecision(
                action="kill_switch",
                fraction=1.0,
                reason=reason,
                mark_price=price,
                pnl_pct=0.0,
                high_water=float(pos.get("high_water_price") or pos.get("entry_price") or 0),
                effective_stop=float(pos.get("stop_price") or 0),
                force_zero=price <= 0,
            )
            await self._execute_exit(pos, decision, mark, sol_price)

    async def _execute_exit(self, pos: dict, decision: ExitDecision, mark, sol_price: float) -> None:
        async with self.trade_lock:
            current = await self.db.get_position(pos["id"])
            if not current or current["status"] != "open":
                return
            fill = await self._fill_exit(current, decision, mark, sol_price)
            if fill is None:
                return
            if not fill.ok:
                log(logger, logging.WARNING, "exit_failed", symbol=current.get("symbol"), reason=fill.reason,
                    action=decision.action)
                return
            if decision.action in {"stop", "trail"} and fill.source == "jupiter" and fill.price_usd > decision.effective_stop:
                await self.db.update_mark(
                    current["id"], price=fill.price_usd, high_water=max(decision.high_water, fill.price_usd),
                    failures=0, liquidity=getattr(mark, "liquidity", None),
                )
                log(logger, logging.INFO, "stop_cleared", symbol=current.get("symbol"), fill_price=fill.price_usd,
                    stop=decision.effective_stop)
                return
            if decision.action == "partial_tp":
                entry = float(current["entry_price"] or 0)
                pnl_pct = ((fill.price_usd - entry) / entry * 100.0) if entry else 0.0
                if fill.source != "jupiter" or pnl_pct < self.settings.tp_pct:
                    log(logger, logging.INFO, "tp_deferred", symbol=current.get("symbol"), source=fill.source,
                        pnl_pct=pnl_pct)
                    return
            fraction = 1.0 if decision.fraction >= 0.999 or decision.force_zero else decision.fraction
            result = await self.db.apply_exit(
                current["id"],
                exit_price=fill.price_usd,
                proceeds_usd=fill.usd_amount,
                sold_tokens=float(current.get("tokens") or 0) if decision.force_zero else fill.tokens,
                sold_raw=int(current.get("tokens_raw") or 0) if decision.force_zero else fill.tokens_raw,
                fee_usd=fill.fee_usd,
                fee_sol=fill.fee_sol,
                slippage_bps=fill.slippage_bps,
                signature=fill.signature,
                reason=decision.reason,
                fraction=fraction,
                sol_price=sol_price,
                high_water=decision.high_water,
                message=f"{decision.action} {current.get('symbol')}",
                data=fill.as_log(),
            )
            if not result:
                return
            log(
                logger, logging.INFO, "exit",
                action=decision.action,
                mode=result["mode"],
                symbol=result["symbol"],
                mint=result["mint"],
                reason=decision.reason,
                pnl_usd=result["pnl_usd"],
                pnl_pct=result["pnl_pct"],
                fill_price=fill.price_usd,
                proceeds_usd=fill.usd_amount,
                fee_usd=fill.fee_usd,
                fee_sol=fill.fee_sol,
                slippage_bps=fill.slippage_bps,
                source=fill.source,
                signature=fill.signature,
                partial=not result["full"],
            )
            await self.alerts.send(
                f"{decision.action} {result['symbol']} pnl ${result['pnl_usd']:+.2f} ({result['pnl_pct']:+.1f}%) "
                f"fill {fill.price_usd:.8g} source {fill.source}"
            )

    async def _fill_exit(self, pos: dict, decision: ExitDecision, mark, sol_price: float) -> Fill | None:
        if decision.force_zero and pos.get("mode") != "live":
            return Fill.zero(pos["mint"], "sell", decision.reason, pos.get("symbol") or "")
        if decision.force_zero and pos.get("mode") == "live":
            accounts = await self.rpc.get_token_accounts(self.live.pubkey)
            chain_raw = None if accounts is None else int(accounts.get(pos["mint"], {}).get("raw") or 0)
            if chain_raw == 0:
                return Fill.zero(pos["mint"], "sell", decision.reason, pos.get("symbol") or "")
            fill = await self.live.sell(pos, 1.0, mid=mark.mid or 0.0, sol_price=sol_price)
            if fill.ok:
                return fill
            log(logger, logging.WARNING, "dead_sell_failed", symbol=pos.get("symbol"), reason=fill.reason)
            return None
        if pos.get("mode") == "live":
            return await self.live.sell(pos, decision.fraction, mid=mark.mid or decision.mark_price or 0.0, sol_price=sol_price)
        return await self.paper.sell(
            pos,
            decision.fraction,
            mid=mark.mid or decision.mark_price or float(pos.get("last_price") or pos["entry_price"]),
            liquidity_usd=mark.liquidity if mark.liquidity is not None else float(pos.get("last_liquidity_usd") or 0),
            sol_price=sol_price,
            quote=getattr(mark, "quote", None),
        )

    async def scan(self) -> None:
        if kill_switch_tripped(self.settings):
            if self.settings.kill_switch_mode == "flatten":
                await self.flatten("kill_switch")
            log(logger, logging.WARNING, "entries_halted", reason="kill switch")
            await self._alert_halt("kill switch")
            return
        risk = await self.db.risk_state()
        if risk.get("entries_halted"):
            log(logger, logging.WARNING, "entries_halted", reason=risk.get("halt_reason"))
            await self._alert_halt(risk.get("halt_reason") or "halted")
            return
        self._halt_reason = ""
        sol_price = await self.market.sol_price()
        if not sol_price:
            log(logger, logging.WARNING, "scan_skipped", reason="sol price unavailable")
            return
        balance_usd, balance_sol = await self._cash(sol_price)
        positions = await self.db.open_positions()
        if len(positions) >= self.settings.max_open_positions:
            log(logger, logging.INFO, "scan_skipped", reason="max open positions", open=len(positions))
            return
        pools = await get_new_solana_pools(self.session, self.http, self.settings)
        pools += await get_trending_solana(self.session, self.http, self.settings)
        blocked = await self.db.blocked_mints()
        open_mints = {p["mint"] for p in positions}
        candidates = []
        queued = set()
        for pool in pools:
            mint = pool.get("mint") or pool.get("base_token_address")
            if not mint or mint in blocked or mint in open_mints or mint in queued:
                continue
            queued.add(mint)
            candidates.append(pool)
        log(logger, logging.INFO, "candidates", count=len(candidates), blocked=len(blocked))
        evaluated = 0
        for cand in candidates:
            if self.stop.is_set() or evaluated >= self.settings.max_evals_per_scan:
                break
            evaluated += 1
            await self._consider(cand, balance_usd, balance_sol, sol_price)

    async def _consider(self, cand: dict, balance_usd: float, balance_sol: float, sol_price: float) -> None:
        mint = cand.get("mint") or cand.get("base_token_address")
        info, _ = await get_token_info_dexscreener(self.session, self.http, self.settings, mint, fresh=True)
        token = merge_token(cand, info)
        symbol = token.get("symbol") or token.get("name") or mint[:4]
        token["symbol"] = symbol
        local = full_evaluation(
            token, balance_usd, self.settings,
            sol_price=sol_price, live=self.settings.live_trading, balance_sol=balance_sol,
        )
        if not local["passed"]:
            await self._remember(token, local["reason_code"], "; ".join(local["kill_reasons"]))
            log(logger, logging.INFO, "kill", symbol=symbol, mint=mint, reasons="; ".join(local["kill_reasons"][:3]))
            return
        size = local["size"]
        ok, code, reasons, extra = await self._gates(token, float(size["size_usd"]), sol_price)
        if not ok:
            await self._remember(token, code, "; ".join(reasons))
            log(logger, logging.INFO, "kill", symbol=symbol, mint=mint, reasons="; ".join(reasons[:3]))
            return
        async with self.trade_lock:
            await self._enter(token, local, extra, sol_price)

    async def _enter(self, token: dict, local: dict, extra: dict, sol_price: float) -> None:
        mint = token["mint"]
        symbol = token.get("symbol") or mint[:4]
        balance_usd, balance_sol = await self._cash(sol_price)
        sized = size_order(
            balance_usd, float(token["price_usd"]), sol_price, self.settings,
            balance_sol=balance_sol, live=self.settings.live_trading,
        )
        if not sized.ok:
            log(logger, logging.INFO, "risk_block", symbol=symbol, mint=mint, reason=sized.reason)
            return
        size = {
            "size_usd": sized.size_usd,
            "size_sol": sized.size_sol,
            "stop_price": sized.stop_price,
        }
        positions = await self.db.open_positions()
        if any(p["mint"] == mint for p in positions):
            return
        exposure_usd, exposure_sol = await self.db.exposure()
        risk = await self.db.risk_state()
        snapshot = RiskSnapshot(
            balance_usd=balance_usd,
            balance_sol=balance_sol,
            open_count=len(positions),
            exposure_usd=exposure_usd,
            exposure_sol=exposure_sol,
            realized_pnl_usd=float(risk.get("realized_pnl_usd") or 0),
            realized_pnl_sol=float(risk.get("realized_pnl_sol") or 0),
            consecutive_losses=int(risk.get("consecutive_losses") or 0),
            entries_halted=bool(risk.get("entries_halted")),
            halt_reason=risk.get("halt_reason") or "",
            kill_switch=kill_switch_tripped(self.settings),
            live=self.settings.live_trading,
        )
        allowed, why = approve_order(snapshot, float(size["size_usd"]), float(size["size_sol"]), self.settings)
        if not allowed:
            log(logger, logging.INFO, "risk_block", symbol=symbol, mint=mint, reason=why)
            return
        decimals = int(extra["decimals"])
        if self.settings.live_trading:
            fill = await self.live.buy(
                mint=mint, symbol=symbol, size_usd=float(size["size_usd"]),
                mid=float(token["price_usd"]), sol_price=sol_price, decimals=decimals,
            )
        else:
            fill = await self.paper.buy(
                mint=mint, symbol=symbol, size_usd=float(size["size_usd"]),
                mid=float(token["price_usd"]), liquidity_usd=float(token.get("liquidity_usd") or 0),
                sol_price=sol_price, decimals=decimals,
            )
        if not fill.ok:
            log(logger, logging.INFO, "entry_failed", symbol=symbol, mint=mint, reason=fill.reason, source=fill.source)
            return
        if not self.settings.live_trading and fill.sol_amount > self.settings.max_sol_per_trade * 1.05:
            log(logger, logging.INFO, "entry_rejected", symbol=symbol, reason="fill exceeds SOL cap", sol=fill.sol_amount)
            return
        stop_price = fill.price_usd * (1.0 - self.settings.stop_pct / 100.0)
        position_id = await self.db.apply_entry(
            mint=mint,
            symbol=symbol,
            name=token.get("name"),
            mode="live" if self.settings.live_trading else "paper",
            entry_price=fill.price_usd,
            size_usd=fill.usd_amount,
            tokens=fill.tokens,
            tokens_raw=fill.tokens_raw,
            decimals=fill.decimals if fill.decimals is not None else decimals,
            stop_price=stop_price,
            trail_pct=self.settings.trail_pct,
            strategy="auto",
            notes=f"score {local['score']:.0f}",
            size_sol=fill.sol_amount,
            entry_sol=fill.sol_amount,
            fee_usd=fill.fee_usd,
            fee_sol=fill.fee_sol,
            slippage_bps=fill.slippage_bps,
            signature=fill.signature,
            message=f"entry {symbol}",
            data={
                "score": local["score"],
                "source": fill.source,
                "slippage_bps": fill.slippage_bps,
                "fee_usd": fill.fee_usd,
                "impact_pct": fill.price_impact_pct,
            },
        )
        if not position_id:
            log(logger, logging.INFO, "entry_rejected", symbol=symbol, reason="balance or duplicate")
            return
        await self._remember(token, "pass", "entered")
        log(
            logger, logging.INFO, "entry",
            mode="live" if self.settings.live_trading else "paper",
            symbol=symbol, mint=mint, size_usd=fill.usd_amount, price=fill.price_usd,
            tokens=fill.tokens, fee_usd=fill.fee_usd, fee_sol=fill.fee_sol,
            slippage_bps=fill.slippage_bps, source=fill.source, score=local["score"],
            signature=fill.signature, impact_pct=fill.price_impact_pct,
        )
        await self.alerts.send(
            f"entry {symbol} ${fill.usd_amount:.2f} @ {fill.price_usd:.8g} "
            f"slip {fill.slippage_bps:.0f}bps fee ${fill.fee_usd:.3f} via {fill.source}"
        )

    async def _gates(self, token: dict, size_usd: float, sol_price: float) -> tuple[bool, str, list[str], dict]:
        settings = self.settings
        now = datetime.now(timezone.utc)
        mint = token["mint"]
        info = await self.rpc.get_mint_info(mint)
        reasons, code = judge_authorities(info)
        if reasons:
            return False, code, reasons, {}
        decimals = int(info["decimals"])
        supply, _ = await self.rpc.get_supply_ui(mint)
        holders = await self.rpc.get_largest_holder_amounts(mint)
        h_reasons, h_code, top10, dev = judge_holders(supply, holders, settings)
        if h_reasons:
            return False, h_code, h_reasons, {"decimals": decimals}
        reasons, code = judge_pool_age(token.get("created_at"), now, settings)
        if reasons:
            return False, code, reasons, {"decimals": decimals}
        reasons, code = judge_liquidity(token.get("liquidity_usd"), settings)
        if reasons:
            return False, code, reasons, {"decimals": decimals}
        price = float(token.get("price_usd") or 0)
        test_usd = max(size_usd, settings.honeypot_test_usd)
        raw = to_raw(test_usd / price, decimals) if price > 0 else 0
        quote = await self.jupiter.quote(mint, settings.sol_mint, raw, slippage_bps=settings.slippage_bps) if raw else None
        reasons, code, impact = judge_sell_quote(quote, settings)
        if reasons:
            return False, code, reasons, {"decimals": decimals}
        if settings.rugcheck_enabled:
            report = await fetch_summary(self.session, self.http, settings, mint)
            reasons, code = judge_rugcheck(report, settings)
            if reasons:
                return False, code, reasons, {"decimals": decimals}
        return True, "pass", [], {
            "decimals": decimals,
            "sell_impact_pct": impact,
            "top10_pct": top10,
            "dev_pct": dev,
        }

    async def _remember(self, token: dict, reason_code: str, reason: str) -> None:
        when = retry_after(reason_code, datetime.now(timezone.utc), self.settings, parse_time(token.get("created_at")))
        if when is None:
            return
        mint = token.get("mint")
        if not mint:
            return
        await self.db.mark_seen(mint, token.get("symbol"), reason_code, reason, when)

    async def _cash(self, sol_price: float) -> tuple[float, float]:
        if self.settings.live_trading and self.live is not None:
            lamports = await self.rpc.get_balance_lamports(self.live.pubkey)
            sol = (lamports or 0) / 1e9
            return sol * sol_price, sol
        return await self.db.balance(), 0.0

    async def _alert_halt(self, reason: str) -> None:
        if reason and reason != self._halt_reason:
            self._halt_reason = reason
            await self.alerts.send(f"entries halted: {reason}")
