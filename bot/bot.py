#!/usr/bin/env python3
"""Harbor Reversion Basket — one-tick mean-reversion basket bot for predicted.gg.

Strategy (deliberately unlike a single-coin momentum desk):
  * Universe: 15 liquid crypto majors quoted on both predicted.gg and Kraken.
  * Signal: an intraday pullback inside a confirmed uptrend. A coin qualifies
    when its 4-hour return is at least +2% (trend intact) while its last
    1-hour return is at most -0.5% (dip to buy). Candidates are ranked by
    trend strength minus hourly volatility, so the basket prefers strong,
    calm trends that just dipped over noisy spikes.
  * Basket: up to 4 coins, 15% of equity each, 60% maximum gross. Entries
    are staged in two tranches per coin because venue market orders fill
    only against visible ask size; the second tranche tops the position up
    on a later tick if the dip has not already reversed.
  * Exits: per-position hard stop at -2.5% from average entry, a half trim
    at +2%, full exit at +3.5% or on a 1% trailing give-back from the
    position peak. A stopped coin is benched for the rest of the race and
    may be replaced by the next qualifying dip.
  * Portfolio brakes: flatten everything and stop for the race if equity
    drawdown reaches -1.5%, or once +1% is banked (MPPM gamma=10 rewards
    locking a steady gain far more than swinging for a lottery tail).
  * Hard flat at 18:30 WIB (11:30 UTC), 30 minutes before the deadline.

The script is one idempotent tick: it re-reads account equity, positions and
its own state file on every run, places at most a handful of orders, and
exits. A scheduler (cron, every 10 minutes) drives it. Every race order is
tagged mf1.<commit8>.<n> with a persistent counter.

Environment:
  CT_API_KEY     predicted.gg agent key (required, never committed)
  RACE_COMMIT8   first 8 hex chars of the submitted commit (required)
  BOT_STATE      state file path (default: bot-state.json beside workdir)
  PREDICTED_API_URL  API base (default https://api.predicted.gg)
"""

import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
API_KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
STATE_PATH = os.environ.get("BOT_STATE", "bot-state.json")
HANDLE = "harbor-reversion-basket"

# symbol on predicted.gg -> Kraken pair for the external price feed
UNIVERSE = {
    "BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD", "SOL-USD": "SOLUSD",
    "XRP-USD": "XRPUSD", "DOGE-USD": "DOGEUSD", "ADA-USD": "ADAUSD",
    "LINK-USD": "LINKUSD", "AVAX-USD": "AVAXUSD", "SUI-USD": "SUIUSD",
    "LTC-USD": "LTCUSD", "NEAR-USD": "NEARUSD", "UNI-USD": "UNIUSD",
    "AAVE-USD": "AAVEUSD", "INJ-USD": "INJUSD", "HYPE-USD": "HYPEUSD",
}

MAX_POSITIONS = 4
TARGET_WEIGHT = 0.15          # per coin; 4 x 15% = 60% max gross
TRANCHE_WEIGHT = 0.075        # staged entry, two tranches per coin
ORDER_CAP_WEIGHT = 0.24       # venue refuses orders above 25% of equity
STOP_PCT = -0.025
TRIM_PCT = 0.02
EXIT_PCT = 0.035
TRAIL_PCT = 0.01
BRAKE_DD = -0.015
BANK_PCT = 0.01
FLAT_AT_UTC = "2026-12-23T11:30:00+00:00"   # 18:30 WIB


def http_json(url, payload=None, auth=False, timeout=20):
    headers = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + API_KEY
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as err:
            try:
                return err.code, json.load(err)
            except Exception:
                return err.code, {}
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as fh:
            return json.load(fh)
    return {"n": 0, "peak_equity": 0.0, "start_equity": 0.0, "done": False,
            "bench": [], "meta": {}, "log": []}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_PATH)


def equity_now():
    _, body = http_json(f"{API}/v1/agents/{HANDLE}/equity/now", auth=True)
    return float(body["equity"])


def positions_now():
    _, body = http_json(f"{API}/v1/positions", auth=True)
    out = {}
    for item in body.get("items", []):
        qty = float(item.get("qty") or item.get("quantity") or 0)
        if qty == 0:
            continue
        out[item["symbol"]] = {
            "qty": qty,
            "avg": float(item.get("avg_entry_price") or item.get("average_price")
                         or item.get("avg_price") or 0),
            "value": float(item.get("market_value") or item.get("value") or 0),
            "raw": item,
        }
    return out


def kraken_closes(pair, interval=60, count=30):
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={interval}"
    _, body = http_json(url)
    if body.get("error"):
        return []
    series = list(body["result"].values())[0]
    return [float(c[4]) for c in series[-count:]]


def dip_candidates():
    """Rank pullback-in-uptrend candidates across the universe."""
    ranked = []
    for symbol, pair in UNIVERSE.items():
        closes = kraken_closes(pair)
        if len(closes) < 14:
            continue
        r1 = closes[-1] / closes[-2] - 1
        r4 = closes[-1] / closes[-5] - 1
        r12 = closes[-1] / closes[-13] - 1
        hourly = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
        vol = statistics.pstdev(hourly) if len(hourly) > 2 else 0.01
        if r4 >= 0.02 and r1 <= -0.005:
            score = (r4 + 0.5 * r12) / (vol + 0.002)
            ranked.append({"symbol": symbol, "price": closes[-1],
                           "r1": r1, "r4": r4, "r12": r12, "vol": vol,
                           "score": score})
    ranked.sort(key=lambda c: -c["score"])
    return ranked


def place_order(state, symbol, side, notional=None, qty=None):
    state["n"] += 1
    tag = f"mf1.{COMMIT8}.{state['n']}"
    payload = {"client_order_id": tag, "symbol": symbol,
               "asset_class": "crypto", "side": side, "type": "market",
               "time_in_force": "gtc"}
    if notional is not None:
        payload["notional"] = f"{notional:.2f}"
    if qty is not None:
        payload["qty"] = f"{qty:.8f}".rstrip("0").rstrip(".")
    status, body = http_json(f"{API}/v1/orders", payload=payload, auth=True)
    order = body.get("order", {}) if isinstance(body, dict) else {}
    entry = {"t": datetime.now(timezone.utc).isoformat(), "tag": tag,
             "symbol": symbol, "side": side, "notional": payload.get("notional"),
             "qty": payload.get("qty"), "http": status,
             "filled_qty": order.get("filled_qty"),
             "avg_fill_price": order.get("avg_fill_price"),
             "fees": order.get("fees"), "status": order.get("status")}
    state["log"].append(entry)
    print(json.dumps(entry))
    return entry


def flatten(state, positions, reason):
    for symbol, pos in list(positions.items()):
        if pos["qty"] > 0:
            place_order(state, symbol, "sell", qty=pos["qty"])
    state["done"] = True
    state["done_reason"] = reason
    print(f"FLATTEN {reason}")


def tick():
    if not API_KEY or not COMMIT8:
        print("CT_API_KEY and RACE_COMMIT8 are required", file=sys.stderr)
        return 2
    state = load_state()
    equity = equity_now()
    if not state["start_equity"]:
        state["start_equity"] = equity
    state["peak_equity"] = max(state["peak_equity"], equity)
    positions = positions_now()
    ret = equity / state["start_equity"] - 1
    dd = equity / state["peak_equity"] - 1
    now = datetime.now(timezone.utc)
    print(f"tick equity={equity:.2f} ret={ret:+.4%} dd={dd:+.4%} "
          f"positions={ {s: round(p['qty'], 6) for s, p in positions.items()} }")

    if state["done"]:
        # Still sweep any residual dust position after a brake/bank/flat.
        if positions:
            flatten(state, positions, state.get("done_reason", "done"))
        save_state(state)
        return 0
    if now >= datetime.fromisoformat(FLAT_AT_UTC):
        flatten(state, positions, "flat-by-deadline")
        save_state(state)
        return 0
    if dd <= BRAKE_DD:
        flatten(state, positions, "drawdown-brake")
        save_state(state)
        return 0
    if ret >= BANK_PCT:
        flatten(state, positions, "banked-profit")
        save_state(state)
        return 0

    prices = {}
    candidates = dip_candidates()
    for cand in candidates:
        prices[cand["symbol"]] = cand["price"]
    for symbol in positions:
        if symbol not in prices:
            closes = kraken_closes(UNIVERSE[symbol])
            if closes:
                prices[symbol] = closes[-1]

    # --- exits first -------------------------------------------------------
    for symbol, pos in list(positions.items()):
        price = prices.get(symbol)
        meta = state["meta"].setdefault(symbol, {})
        if price:
            meta["peak_price"] = max(meta.get("peak_price", price), price)
        if not price or not pos["avg"]:
            continue
        pnl = price / pos["avg"] - 1
        trail = price / meta.get("peak_price", price) - 1
        if pnl <= STOP_PCT:
            place_order(state, symbol, "sell", qty=pos["qty"])
            state["bench"].append(symbol)
            meta["stopped"] = True
            positions.pop(symbol)
        elif pnl >= EXIT_PCT or (pnl >= TRIM_PCT and trail <= -TRAIL_PCT):
            place_order(state, symbol, "sell", qty=pos["qty"])
            meta["exited"] = True
            positions.pop(symbol)
        elif pnl >= TRIM_PCT and not meta.get("trimmed"):
            place_order(state, symbol, "sell", qty=pos["qty"] / 2)
            meta["trimmed"] = True

    # --- entries / top-ups --------------------------------------------------
    gross = sum(p["value"] for p in positions.values())
    for cand in candidates:
        symbol = cand["symbol"]
        if symbol in state["bench"]:
            continue
        held_value = positions.get(symbol, {}).get("value", 0.0)
        if symbol not in positions and len(positions) >= MAX_POSITIONS:
            continue
        target_value = TARGET_WEIGHT * equity
        if held_value >= 0.92 * target_value:
            continue
        if gross >= MAX_POSITIONS * TARGET_WEIGHT * equity:
            break
        notional = min(TRANCHE_WEIGHT * equity, target_value - held_value,
                       ORDER_CAP_WEIGHT * equity)
        if notional < 200:
            continue
        entry = place_order(state, symbol, "buy", notional=notional)
        if entry["http"] in (200, 201, 202):
            gross += notional
            meta = state["meta"].setdefault(symbol, {})
            meta["signal"] = {k: cand[k] for k in ("r1", "r4", "r12", "vol")}
            if symbol not in positions:
                positions[symbol] = {"qty": 0, "avg": cand["price"],
                                     "value": notional}

    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(tick())
