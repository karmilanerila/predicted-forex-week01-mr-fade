#!/usr/bin/env python3
"""Forex mean-reversion fade bot for predicted.gg (paper race).

Strategy, chosen by walk-forward on 721 hourly Kraken bars across 7 USD
pairs with 1.5bp turnover cost: fade the trailing-return z-score, blended
over 24h and 72h lookbacks. Momentum lost money in every variant tested;
the fade was positive in all three chronological folds (decaying, so gross
is capped well below the backtest optimum). Rebalance every 6 hours,
per-pair cap 45% of equity, gross cap 140%, hard flatten if equity falls
1.5% from its peak. Legacy positions outside the target set are flattened
on the first cycle.

Environment: PREDICTED_API_KEY (or CT_API_KEY), RACE_COMMIT8 for order
tagging, optional ONCE=1 for a single cycle, STATE_PATH for persistence.
Keys are read from the environment only and never printed.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_URL = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
PAIRS = ["EUR-USD", "GBP-USD", "AUD-USD", "USD-CAD", "USD-CHF"]
SYMBOLS = [p + ".KRAKEN" for p in PAIRS]
GROSS_CAP = 1.4
PAIR_CAP = 0.45
REBALANCE_SEC = 6 * 3600
POLL_SEC = 300
STOP_DRAWDOWN = 0.015
MIN_DELTA_FRAC = 0.01


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def api_key() -> str:
    key = os.environ.get("PREDICTED_API_KEY", "").strip() or os.environ.get("CT_API_KEY", "").strip()
    if not key:
        raise RuntimeError("missing PREDICTED_API_KEY/CT_API_KEY")
    return key


def api_json(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE_URL + path,
        data=data,
        headers={
            "Accept": "application/json",
            "Authorization": "Bearer " + api_key(),
            "Content-Type": "application/json",
            "User-Agent": "forex-mr-fade/1.0",
        },
        method="POST" if payload is not None else "GET",
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"{path} HTTP {exc.code}: {body}") from exc
        except Exception:
            if attempt == 2 or payload is not None:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{path} unreachable")


def kraken_closes(pair: str) -> list[float]:
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair.replace('-', '')}&interval=60"
    req = urllib.request.Request(url, headers={"User-Agent": "forex-mr-fade/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        doc = json.load(resp)
    for name, rows in (doc.get("result") or {}).items():
        if name != "last":
            return [float(r[4]) for r in rows]
    raise RuntimeError(f"Kraken OHLC empty for {pair}: {doc.get('error')}")


def kraken_mids() -> dict[str, float]:
    query = ",".join(p.replace("-", "") for p in PAIRS)
    url = f"https://api.kraken.com/0/public/Ticker?assetVersion=1&pair={query}"
    req = urllib.request.Request(url, headers={"User-Agent": "forex-mr-fade/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        doc = json.load(resp)
    out: dict[str, float] = {}
    for pair in PAIRS:
        tick = (doc.get("result") or {}).get(pair.replace("-", "/"))
        if tick:
            ask, bid = float(tick["a"][0]), float(tick["b"][0])
            if ask > 0 and bid > 0:
                out[pair + ".KRAKEN"] = (ask + bid) / 2.0
    return out


def fade_signal(closes: list[float]) -> float:
    """Negative tanh of blended trailing-return z-scores (24h, 72h)."""
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    scores = []
    for look in (24, 72):
        window = rets[-look:]
        if len(window) < look:
            continue
        sd = statistics.pstdev(window) or 1e-9
        z = statistics.mean(window) / (sd / math.sqrt(look))
        scores.append(-math.tanh(z / 2.0))
    return statistics.mean(scores) if scores else 0.0


def unit_value_usd(symbol: str, price: float) -> float:
    base, _, quote = symbol.split(".")[0].partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise RuntimeError(f"{symbol} has no USD side")


class Bot:
    def __init__(self) -> None:
        self.commit8 = os.environ.get("RACE_COMMIT8", "dev00000")[:8]
        self.state_path = Path(os.environ.get("STATE_PATH", "bot-state.json"))
        self.state: dict[str, Any] = {"seq": 0, "peak_equity": 0.0, "last_rebalance": 0, "halted": False}
        if self.state_path.exists():
            try:
                self.state.update(json.loads(self.state_path.read_text()))
            except (OSError, ValueError):
                pass

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state))

    def order(self, symbol: str, side: str, *, notional: float | None = None, qty: float | None = None) -> bool:
        self.state["seq"] = int(self.state["seq"]) + 1
        req: dict[str, Any] = {
            "client_order_id": f"mf1.{self.commit8}.{self.state['seq']}",
            "symbol": symbol,
            "asset_class": "fx",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
        }
        if notional is not None:
            req["notional"] = f"{notional:.2f}"
        else:
            req["qty"] = f"{math.floor((qty or 0) * 100) / 100:.2f}"
            if float(req["qty"]) <= 0:
                return False
        try:
            accepted = api_json("/v1/orders", req)
        except (RuntimeError, OSError) as exc:
            log(f"order refused {side} {symbol}: {exc}")
            self.save()
            return False
        order = accepted.get("order") if isinstance(accepted.get("order"), dict) else {}
        receipt = accepted.get("receipt") if isinstance(accepted.get("receipt"), dict) else {}
        log(f"{side} {req.get('notional') or req.get('qty')} {symbol} "
            f"id={req['client_order_id']} order={receipt.get('order_id') or order.get('id') or ''} "
            f"status={order.get('status', 'accepted')}")
        self.save()
        return True

    def positions(self) -> dict[str, dict[str, Any]]:
        doc = api_json("/v1/positions")
        return {str(p["symbol"]): p for p in doc.get("items") or []}

    def flatten(self, positions: dict[str, dict[str, Any]], only: set[str] | None = None) -> None:
        for symbol, pos in positions.items():
            if only is not None and symbol not in only:
                continue
            qty = float(pos.get("qty") or 0)
            if abs(qty) < 1e-9:
                continue
            if qty > 0:
                self.order(symbol, "sell", qty=qty)
            else:
                self.order(symbol, "buy", notional=abs(float(pos.get("market_value") or 0)) * 1.001)

    def cycle(self) -> None:
        account = api_json("/v1/account")
        equity = float(account.get("equity") or 0)
        if not math.isfinite(equity) or equity <= 0:
            raise RuntimeError("equity unavailable")
        peak = max(float(self.state["peak_equity"]), equity)
        self.state["peak_equity"] = peak
        positions = self.positions()
        gross = sum(abs(float(p.get("market_value") or 0)) for p in positions.values())
        log(f"equity={equity:.2f} peak={peak:.2f} positions={len(positions)} gross={gross:.0f} seq={account.get('seq')}")
        if self.state.get("halted"):
            log("halted after stop; holding flat")
            self.save()
            return
        if equity < peak * (1 - STOP_DRAWDOWN):
            log("stop drawdown hit; flattening and halting")
            self.flatten(positions)
            self.state["halted"] = True
            self.save()
            return
        # Remove legacy exposure outside the target set immediately.
        legacy = {s for s in positions if s not in SYMBOLS}
        if legacy:
            log(f"flattening legacy {sorted(legacy)}")
            self.flatten(positions, only=legacy)
            positions = self.positions()
        now = time.time()
        if now - float(self.state["last_rebalance"]) < REBALANCE_SEC and self.state["last_rebalance"]:
            self.save()
            return
        prices = kraken_mids()
        targets: dict[str, float] = {}
        for pair, symbol in zip(PAIRS, SYMBOLS):
            try:
                signal = fade_signal(kraken_closes(pair))
            except Exception as exc:
                log(f"price history failed {pair}: {exc}; target flat")
                signal = 0.0
            targets[symbol] = max(-PAIR_CAP, min(PAIR_CAP, signal * PAIR_CAP)) * equity
        total = sum(abs(v) for v in targets.values())
        if total > GROSS_CAP * equity:
            scale = GROSS_CAP * equity / total
            targets = {k: v * scale for k, v in targets.items()}
        for symbol, target in targets.items():
            price = prices.get(symbol)
            if not price:
                continue
            current = float((positions.get(symbol) or {}).get("market_value") or 0)
            delta = target - current
            if abs(delta) < MIN_DELTA_FRAC * equity:
                continue
            if delta > 0:
                self.order(symbol, "buy", notional=delta)
            else:
                self.order(symbol, "sell", qty=abs(delta) / unit_value_usd(symbol, price))
        self.state["last_rebalance"] = now
        self.save()
        after = self.positions()
        log(f"rebalanced targets={ {k: round(v) for k, v in targets.items()} } positions={len(after)}")


def main() -> int:
    bot = Bot()
    if os.environ.get("ONCE") == "1":
        bot.cycle()
        return 0
    while True:
        try:
            bot.cycle()
        except Exception as exc:  # keep the race bot alive across transient API errors
            log(f"cycle error: {type(exc).__name__}: {exc}")
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    sys.exit(main())
