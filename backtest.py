"""
Backtest of the bot's own stage-1 rules (trend, momentum, levels, flow, patterns, SMC) on Binance history.
Walk-forward: at each candle only the previous 300 candles are used. Stop / target exactly as the live bot.
Reports win rate, average R, profit factor by score band and by side to Telegram.
Limits: past data, no fees or slippage, stage-1 only (no multi-timeframe / order book / derivatives / macro).
"""
import os
import time
from concurrent.futures import ThreadPoolExecutor

import signal_once as S

COINS = max(3, min(60, int(os.getenv("BT_COINS") or 25)))
CANDLES = max(600, min(4000, int(os.getenv("BT_CANDLES") or 2000)))
STEP, HORIZON, WINDOW = 2, 72, 300


def fetch(sym):
    rows, end = [], None
    while len(rows) < CANDLES + 1:
        r = S.binance(f"/api/v3/klines?symbol={sym}&interval=1h&limit=1000" + (f"&endTime={end}" if end else ""))
        if not r:
            break
        rows = r + rows
        end = r[0][0] - 1
        if len(r) < 1000:
            break
    rows = rows[:-1][-CANDLES:]                      # drop the unfinished candle
    return {"t": [int(x[0]) for x in rows], "o": [float(x[1]) for x in rows], "h": [float(x[2]) for x in rows],
            "l": [float(x[3]) for x in rows], "c": [float(x[4]) for x in rows], "v": [float(x[5]) for x in rows],
            "tb": [float(x[9]) if len(x) > 9 else float(x[5]) / 2 for x in rows]}


def simulate(sym, D):
    n, i, out = len(D["c"]), WINDOW, []
    while i < n - 2:
        d = {k: v[i - WINDOW + 1:i + 1] for k, v in D.items()}
        d["now"] = d["c"][-1]
        r = S.analyze_full(d)
        sc = r["score"]
        if abs(sc) < S.PRE_SCORE:
            i += STEP
            continue
        side, entry = ("BUY" if sc > 0 else "SELL"), d["now"]
        sl, tp, dist = S.trade_levels(d, side, entry, r["atr"])
        if dist / entry * 100 > S.MAX_SL_PCT:
            i += STEP
            continue
        res, j = None, i
        for j in range(i + 1, min(i + 1 + HORIZON, n)):
            hi, lo = D["h"][j], D["l"][j]
            if (lo <= sl) if side == "BUY" else (hi >= sl):
                res = -1.0
                break
            if (hi >= tp) if side == "BUY" else (lo <= tp):
                res = S.RR
                break
        if res is None:
            j = min(i + HORIZON, n - 1)
            last = D["c"][j]
            res = ((last - entry) if side == "BUY" else (entry - last)) / dist
        out.append({"sym": sym, "side": side, "score": abs(sc), "R": res})
        i = j + 1
    return out


def row(label, tr):
    if not tr:
        return f"{label}: no trades"
    w = [t["R"] for t in tr if t["R"] > 0]
    lo = [t["R"] for t in tr if t["R"] <= 0]
    wr = len(w) / len(tr) * 100
    pf = sum(w) / abs(sum(lo)) if lo and sum(lo) else float("inf")
    return (f"{label}: {len(tr)} trades · win {wr:.0f}% · avg {sum(t['R'] for t in tr) / len(tr):+.2f}R · "
            f"PF {'∞' if pf == float('inf') else f'{pf:.2f}'}")


def main():
    t0 = time.time()
    syms = S.get_top_symbols(COINS)
    with ThreadPoolExecutor(max_workers=4) as ex:
        data = list(ex.map(fetch, syms))
    trades = []
    for sym, D in zip(syms, data):
        if len(D["c"]) > WINDOW + 50:
            trades += simulate(sym, D)
            print(f"{sym}: {len(trades)} trades so far ({time.time() - t0:.0f}s)", flush=True)
    days = CANDLES / 24
    lines = [f"🧪 <b>Backtest</b> · {len(syms)} coins · about {days:.0f} days of 1h candles",
             row("All", trades), ""]
    for lo_, hi_, name in ((S.PRE_SCORE, 34, f"Score {S.PRE_SCORE}-34"), (35, 44, "Score 35-44"), (45, 999, "Score 45+")):
        lines.append(row(name, [t for t in trades if lo_ <= t["score"] <= hi_]))
    lines += ["", row("BUY", [t for t in trades if t["side"] == "BUY"]), row("SELL", [t for t in trades if t["side"] == "SELL"])]
    allr = sum(t["R"] for t in trades) / len(trades) if trades else 0
    lines += ["", ("⚠️ These rules lost money on this history. Do not trade them with real money." if allr <= 0
                   else "These rules were profitable on this history, which is no promise for the future."),
              f"Break-even win rate at 1:{S.RR:g} is {100 / (1 + S.RR):.0f}%. Past data, no fees or slippage. "
              f"Rows under 30 trades are not reliable."]
    msg = "\n".join(lines)
    print(msg)
    S.send_telegram(msg, status=True)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(msg.replace("<b>", "**").replace("</b>", "**") + "\n")


if __name__ == "__main__":
    main()
