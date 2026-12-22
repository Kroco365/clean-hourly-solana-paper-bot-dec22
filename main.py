"""Clean hourly Solana paper bot: deep-dip mean reversion with a scale-in.

Idea, in plain terms: hourly crypto bars overreact. When a symbol has fallen
at least 5.5% below its highest close of the previous 24 hours, the selling
is usually exhausted enough that a bounce of a few percent is more likely
than another leg of the same size. The bot buys that dip with a fifth of its
equity, adds a smaller second tranche if the position is still 1.5% under
water (averaging the entry down instead of panic-selling), and leaves on a
+4% take-profit, a -5% stop, or after 48 hours, whichever comes first. At
most two symbols are held at once, ranked by how deep their dip is.

A quiet market may never offer a 5.5% dip, and the guardrails ask for at
least eight trades, so after 22 bars without any buy the bot takes one small
(8% of equity) shallow-dip trade instead: the deepest 3%-below-24h-high
symbol, with a tighter +2% / -2.5% exit and a 14-hour limit.

Everything is deterministic: fixed thresholds, sorted candidate lists, no
clock, no randomness, no network. Orders decided on a bar fill at the next
bar's open under the harness's fee, slippage and pool-impact model, so the
take-profit is sized well clear of the roughly 0.4% round-trip cost.
"""

import json
import sys

# Primary deep-dip sleeve.
LOOKBACK = 24          # hours of closes the dip is measured against
DIP = 0.055            # enter at >=5.5% below the lookback's highest close
SIZE = 0.20            # first tranche, fraction of equity
SCALE_IN = 0.04        # second tranche, fraction of equity
SCALE_AT = -0.015      # add when the open position is this far under water
TAKE_PROFIT = 0.04
STOP_LOSS = -0.05
MAX_HOLD = 48          # bars
MAX_POSITIONS = 2
COOLDOWN = 2           # bars before re-entering a symbol just exited

# Activity sleeve: only when nothing has been bought for a while.
ACT_GAP = 22
ACT_DIP = 0.03
ACT_SIZE = 0.08
ACT_TP = 0.02
ACT_SL = -0.025
ACT_HOLD = 14

# Generous versus the modelled 5 bps slippage plus pool impact, so a normal
# fill is never refused, tight enough to skip a dislocated open.
MAX_SLIPPAGE_BPS = 300


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.price_scale = {s["symbol"]: s["price_scale"] for s in hello["symbols"]}
        self.qty_scale = {s["symbol"]: s["qty_scale"] for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.max_weight = hello["caps"]["max_weight_bps"] / 10000.0
        self.closes = {s: [] for s in self.symbols}
        self.kind = {}        # symbol -> "dip" or "act"
        self.entry_bar = {}   # symbol -> seq the position was opened on
        self.added = set()    # symbols that already took their scale-in
        self.last_exit = {}
        self.last_buy = 0
        self.order_no = 0

    def value_units(self, symbol, qty):
        """Position value in quote units at the latest close."""
        if not self.closes[symbol]:
            return 0
        price = self.closes[symbol][-1]  # float price in quote currency
        return qty / (10 ** self.qty_scale[symbol]) * price * (10 ** self.quote_scale)

    def dip_depth(self, symbol):
        """Close relative to the highest of the previous LOOKBACK closes."""
        hist = self.closes[symbol]
        if len(hist) <= LOOKBACK:
            return None
        ref = max(hist[-LOOKBACK - 1:-1])
        return hist[-1] / ref - 1.0

    def buy_order(self, symbol, units):
        self.order_no += 1
        return {
            "side": "buy",
            "client_id": "b%d" % self.order_no,
            "symbol": symbol,
            "notional_quote_units": str(int(units)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def sell_order(self, symbol, qty):
        self.order_no += 1
        return {
            "side": "sell",
            "client_id": "s%d" % self.order_no,
            "symbol": symbol,
            "qty": str(int(qty)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.closes:
                self.closes[sym].append(int(bar["c"]) / (10 ** self.price_scale[sym]))
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        positions = {
            p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
            for p in account["positions"]
        }
        orders = []
        selling = set()

        # Exits first, so a freed slot can be reused next bar.
        for sym in sorted(positions):
            qty, cost = positions[sym]
            if cost <= 0:
                continue
            pnl = (self.value_units(sym, qty) - cost) / cost
            held = seq - self.entry_bar.get(sym, seq)
            if self.kind.get(sym) == "act":
                done = pnl >= ACT_TP or pnl <= ACT_SL or held >= ACT_HOLD
            else:
                done = pnl >= TAKE_PROFIT or pnl <= STOP_LOSS or held >= MAX_HOLD
            if done:
                orders.append(self.sell_order(sym, qty))
                selling.add(sym)
                self.last_exit[sym] = seq
                self.kind.pop(sym, None)
                self.entry_bar.pop(sym, None)
                self.added.discard(sym)

        spent = 0

        # Scale-in: one smaller tranche into a dip position still under water,
        # never past the per-symbol weight cap.
        for sym in sorted(positions):
            if sym in selling or sym in self.added or self.kind.get(sym) == "act":
                continue
            qty, cost = positions[sym]
            if cost <= 0:
                continue
            pnl = (self.value_units(sym, qty) - cost) / cost
            if pnl > SCALE_AT:
                continue
            room = (self.max_weight - 0.001) * equity - self.value_units(sym, qty)
            amount = min(SCALE_IN * equity, cash - spent, room)
            if amount > 50 * (10 ** self.quote_scale):
                orders.append(self.buy_order(sym, amount))
                spent += amount
                self.added.add(sym)
                self.last_buy = seq

        held = {s for s in positions if s not in selling}

        # Primary entries: deepest dips first.
        candidates = []
        for sym in self.symbols:
            if sym in positions or seq - self.last_exit.get(sym, -99) < COOLDOWN:
                continue
            depth = self.dip_depth(sym)
            if depth is not None and depth <= -DIP:
                candidates.append((depth, sym))
        candidates.sort()
        for depth, sym in candidates[:max(0, MAX_POSITIONS - len(held))]:
            amount = min(SIZE * equity, cash - spent)
            if amount > 50 * (10 ** self.quote_scale):
                orders.append(self.buy_order(sym, amount))
                spent += amount
                held.add(sym)
                self.kind[sym] = "dip"
                self.entry_bar[sym] = seq + 1
                self.last_buy = seq

        # Activity entry: a small shallow dip after a long quiet stretch.
        if seq - self.last_buy >= ACT_GAP and len(held) < MAX_POSITIONS:
            shallow = []
            for sym in self.symbols:
                if sym in positions or sym in held:
                    continue
                depth = self.dip_depth(sym)
                if depth is not None and depth <= -ACT_DIP:
                    shallow.append((depth, sym))
            shallow.sort()
            if shallow:
                sym = shallow[0][1]
                amount = min(ACT_SIZE * equity, cash - spent)
                if amount > 50 * (10 ** self.quote_scale):
                    orders.append(self.buy_order(sym, amount))
                    self.kind[sym] = "act"
                    self.entry_bar[sym] = seq + 1
                    self.last_buy = seq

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
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
