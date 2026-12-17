#!/usr/bin/env python3
"""Solana hourly bars: 12h cross-sectional momentum, gated probe, trailing stop.

Protocol agent-fun/bars-replay/v1 spoken directly (stdlib only, deterministic):
hello/batch lines in, one reply line per batch out. Orders decided on a bar
fill at the next bar's open; the harness flattens everything at the end.
"""
import json
import sys

# Strategy constants (fractions, not percent).
WAIT = 12            # bars of history before the first decision
STEP = 12            # rebalance every 12 bars
LOOKBACK = 12        # 12h return ranking window
TOP_N = 4            # momentum sleeve size
MIN_RET = 0.01       # qualifier: 12h return above +1%
TARGET_W = 0.248     # per-name target weight (under the 25% cap)
PROBE_N = 2          # probe sleeve size when nothing qualifies
PROBE_W = 0.12       # probe per-name weight
PROBE_MEDIAN = -0.01  # probe only if median 12h return above -1% (dev: -3% gate bled)
PROBE_LEADER = 0.005  # ...and the leader itself is up more than +0.5% over 12h
TRAIL = 0.05         # trailing stop: -5% from peak close since entry
COOLDOWN = 12        # bars a stopped-out name stays benched
SKIP_ADJ = 0.02      # skip adjustments under 2% of equity
MAX_SLIP_BPS = 300


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0) or 0)
        self.closes = {sym: [] for sym in self.symbols}
        self.latest = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}          # symbol -> qty (int, qty_scale units)
        self.peaks = {}              # symbol -> peak close since entry
        self.cooldown_until = {}     # symbol -> effective seq when bench ends
        self.pending = []            # [(symbol, target_weight)] to buy next bar
        self.counter = 0

    def value(self, symbol, qty):
        price = self.latest.get(symbol)
        if price is None or qty <= 0:
            return 0
        s = self.symbols[symbol]
        return qty * price * 10 ** self.quote_scale // 10 ** (s["qty_scale"] + s["price_scale"])

    def order(self, side, symbol, amount):
        self.counter += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": "o%d" % self.counter, "symbol": symbol,
                key: str(int(amount)), "max_slippage_bps": MAX_SLIP_BPS}

    def returns12(self):
        out = {}
        for sym in sorted(self.closes):
            hist = self.closes[sym]
            if len(hist) > LOOKBACK and hist[-1 - LOOKBACK] > 0:
                out[sym] = hist[-1] / hist[-1 - LOOKBACK] - 1.0
        return out

    def on_batch(self, batch):
        seq = int(batch["seq"])
        eff = seq - self.warmup
        for bar in batch.get("bars", []):
            sym = bar["symbol"]
            close = int(bar["c"])
            self.latest[sym] = close
            self.closes.setdefault(sym, []).append(close)
        acct = batch["account"]
        self.cash = int(acct["cash_quote_units"])
        self.equity = int(acct["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"]) for p in acct.get("positions", [])}
        # Peak tracking: seed on first sight of a holding, ratchet up after.
        for sym in list(self.peaks):
            if sym not in self.positions:
                del self.peaks[sym]
        for sym in self.positions:
            close = self.latest.get(sym)
            if close is not None:
                self.peaks[sym] = max(self.peaks.get(sym, close), close)
        if eff < 0:
            return []

        orders = []
        stopped = set()
        # Trailing stop first, any bar: -5% from peak close sells all + bench.
        for sym in sorted(self.positions):
            close = self.latest.get(sym)
            peak = self.peaks.get(sym)
            if close is not None and peak and close <= peak * (1.0 - TRAIL):
                orders.append(self.order("sell", sym, self.positions[sym]))
                self.cooldown_until[sym] = eff + COOLDOWN
                stopped.add(sym)
        if stopped:
            self.pending = [(s, w) for s, w in self.pending if s not in stopped]

        # Buys scheduled by the previous bar's rebalance (sells filled first,
        # so their proceeds are in cash now).
        if self.pending:
            cash_left = self.cash
            for sym, weight in self.pending:
                if sym in stopped or eff < self.cooldown_until.get(sym, -1):
                    continue
                held_val = self.value(sym, self.positions.get(sym, 0))
                want = int(weight * self.equity) - held_val
                if want < SKIP_ADJ * self.equity:
                    continue
                room = int(0.249 * self.equity) - held_val
                amount = min(want, room, cash_left)
                if amount > 0:
                    orders.append(self.order("buy", sym, amount))
                    cash_left -= amount
            self.pending = []
            return orders

        # Rebalance bars: after the 12-bar wait, every 12 bars.
        if eff < WAIT or (eff - WAIT) % STEP != 0:
            return orders
        rets = self.returns12()
        if not rets:
            return orders
        ranked = sorted(rets.items(), key=lambda kv: (-kv[1], kv[0]))
        benched = {s for s, until in self.cooldown_until.items() if eff < until} | stopped
        ranked_live = [(s, r) for s, r in ranked if s not in benched]

        targets = {}
        qualifiers = [(s, r) for s, r in ranked_live if r > MIN_RET][:TOP_N]
        if qualifiers:
            for sym, _ in qualifiers:
                targets[sym] = TARGET_W
        else:
            # Gated probe: only a near-flat tape (median > -1%) with a leader
            # up > +0.5% earns a small top-2 sleeve; a falling tape stays
            # cash. The looser -3%/positive-leader gate cost dev PnL, so the
            # probe now needs the tape to be genuinely stabilising, while
            # still firing often enough to keep trade count up forward.
            vals = sorted(rets.values())
            median = vals[len(vals) // 2] if len(vals) % 2 else 0.5 * (vals[len(vals) // 2 - 1] + vals[len(vals) // 2])
            if ranked_live and median > PROBE_MEDIAN and ranked_live[0][1] > PROBE_LEADER:
                for sym, _ in ranked_live[:PROBE_N]:
                    targets[sym] = PROBE_W

        # Sells now (fill next open), buys scheduled for the bar after.
        for sym in sorted(self.positions):
            if sym in stopped:
                continue
            qty = self.positions[sym]
            held_val = self.value(sym, qty)
            if sym not in targets:
                orders.append(self.order("sell", sym, qty))
            else:
                excess = held_val - int(targets[sym] * self.equity)
                if excess >= SKIP_ADJ * self.equity and held_val > 0:
                    sell_qty = qty * excess // held_val
                    if sell_qty > 0:
                        orders.append(self.order("sell", sym, sell_qty))
        self.pending = [(sym, targets[sym]) for sym, _ in ranked if sym in targets]
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
