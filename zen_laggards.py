"""Red-day laggard alert (stock options, during market hours).

Backtest (Sep 24 - Dec 18 2026, 30-min bars, Robinhood data, the user's watchlists):
on days QQQ is down 0.5%+ by the check, the names in a list that are still holding up best
(the "laggards" of the down move) fell another ~0.35% on average by the close and kept falling
57% of the time. In Tech, Memory and Leveraged at the 10-11 AM checks: ~0.45%, 60% (19 red days). On green days laggards did NOT catch up (47%), so only red days alert.
Best lists: Leveraged, Memory Chips, Tech. Retail and the mixed list did not work.

Checks once at ~10 AM and once at ~11 AM Central (the first 15-min bot run after :05).
Every check is logged to zen_laggards_log.csv (red and green days) so the record can be graded.
Research tool, not financial advice.
"""
import datetime as dt
import os

import pandas as pd

LOG = "zen_laggards_log.csv"
TREND_MIN = 0.005          # QQQ must be down at least 0.5% since the open
CHECK_HOURS = (10, 11)     # Central
LISTS = {
    "Tech": "ANT SKHY LYTE COHR SPCX STX MSFT AAPL CRWV MRVL NVDA SMCI PLTR RDDT META GOOGL AMZN "
            "AVGO DELL ARM INTC SOUN AMD".split(),
    "Memory": "SNDK MU WDC MRAM GSIT".split(),
    "Leveraged": "LITX METU SOXL AMZU NVDL TSLL".split(),
}


def slot(now):
    """'2026-12-21 10' when a check is due (weekday, 10:05-10:59 or 11:05-11:59 Central)."""
    if now.weekday() > 4 or now.hour not in CHECK_HOURS or now.minute < 5:
        return None
    return f"{now:%Y-%m-%d} {now.hour}"


def moves_since_open(yf, syms):
    """Today's move since the 9:30 ET open for each symbol, from 5-min regular-hours bars."""
    d = yf.download(syms, period="1d", interval="5m", auto_adjust=False, progress=False,
                    group_by="ticker", threads=True)
    out = {}
    for s in syms:
        try:
            x = d[s].dropna(subset=["Open", "Close"]) if len(syms) > 1 else d.dropna(subset=["Open", "Close"])
            if len(x) < 2:
                continue
            out[s] = (float(x["Open"].iloc[0]), float(x["Close"].iloc[-1]))
        except Exception:
            continue
    return out


LAST = {}


def run(yf, now, send):
    """send(title, body) pushes the phone alert. Returns a short text report.
    LAST['trade'] = [(symbol, price, why)] for the paper bot on red days: QQQ plus the top Tech laggard."""
    LAST.clear()
    syms = ["QQQ"] + sorted({s for v in LISTS.values() for s in v})
    px = moves_since_open(yf, syms)
    if "QQQ" not in px:
        return "Laggards: no QQQ data yet."
    q_open, q_now = px["QQQ"]
    q = q_now / q_open - 1
    red = q <= -TREND_MIN
    rows, lines = [], []
    for name, mem in LISTS.items():
        mv = {s: px[s][1] / px[s][0] - 1 for s in mem if s in px}
        if len(mv) < 4:
            continue
        k = max(1, len(mv) // 5)
        # laggards of the day's move: on a red day the names holding up best, on a green day the weakest
        lag = sorted(mv, key=mv.get, reverse=q < 0)[:k]
        med = sorted(mv.values())[len(mv) // 2]
        for s in lag:
            rows.append(dict(date=f"{now:%Y-%m-%d}", time=f"{now:%H:%M}", list=name, symbol=s,
                             price=round(px[s][1], 4), move=round(100 * mv[s], 2),
                             list_median=round(100 * med, 2), qqq_move=round(100 * q, 2),
                             red_day="Yes" if red else "No", alerted="Yes" if red else "No"))
        lines.append(f"{name} (median {100 * med:+.1f}%): " +
                     ", ".join(f"{s} {100 * mv[s]:+.1f}%" for s in lag))
    if rows:
        new = pd.DataFrame(rows)
        old = pd.read_csv(LOG) if os.path.exists(LOG) else None
        (pd.concat([old, new]) if old is not None else new).to_csv(LOG, index=False)
    report = f"Laggards {now:%H:%M} CT: QQQ {100 * q:+.2f}% since open ({'RED day' if red else 'not red'})\n" + "\n".join(lines)
    if red:
        trade = [("QQQ", q_now, f"red day, QQQ {100 * q:+.2f}% since open")]
        tech = [r for r in rows if r["list"] == "Tech"]
        if tech:
            t = tech[0]
            trade.append((t["symbol"], t["price"], f"Tech laggard {t['move']:+.1f}% vs QQQ {100 * q:+.1f}%"))
        LAST["trade"] = trade
    if red and lines:
        body = (f"QQQ {100 * q:+.1f}% since the open. Still holding up (put candidates):\n"
                + "\n".join(lines)
                + "\nBacktest (19 red days): these fell ~0.45% more by the close, 60% of the time "
                "(11 AM check 66%). Small edge; size small, be out by 2:15 PM CT.")
        try:
            send(f"Red-day laggards {now:%I:%M %p} CT", body)
        except Exception as e:
            report += f"\nalert failed: {e}"
    return report
