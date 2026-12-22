"""Zen Quant Desk website: turns the latest scan/review into docs/index.html.

Data lives in docs/data.json so a scan and a review can each update their own part.
Everything on the page is real market data (Yahoo, ~15 min delayed). Research only.
"""
import datetime as dt
import html
import json
import math
import os
import urllib.request
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from zen_scorecard import legacy_cards

DOCS = "docs"
DATA = os.path.join(DOCS, "data.json")
DESK = [("NQ=F", "NQ", "Nasdaq-100 futures"), ("ES=F", "ES", "S&P 500 futures"),
        ("GC=F", "GC", "Gold futures"), ("^N225", "Nikkei", "Nikkei 225 (Tokyo)"),
        ("^HSI", "Hang Seng", "Hang Seng (Hong Kong)"), ("JPY=X", "USD/JPY", "Dollar / yen"),
        ("EURUSD=X", "EUR/USD", "Euro / dollar"), ("SPY", "SPY", "S&P 500 ETF"),
        ("QQQ", "QQQ", "Nasdaq-100 ETF")]
SECTOR_NAMES = {"XLK": "Tech", "XLC": "Communication", "XLY": "Discretionary",
                "XLP": "Staples", "XLV": "Health care", "XLF": "Financials",
                "XLE": "Energy", "XLI": "Industrials"}


def txt(x):
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else str(x)


def esc(x):
    return html.escape("" if x is None else str(x))


def num(x, default=None):
    try:
        x = float(x)
        return default if math.isnan(x) else x
    except (TypeError, ValueError):
        return default


def load():
    try:
        return json.load(open(DATA))
    except Exception:
        return {}


def save(d):
    os.makedirs(DOCS, exist_ok=True)
    json.dump(d, open(DATA, "w"), indent=1, default=str)


# ---- Desk: the April "Renaissance-style" signals, now on real hourly data ----
def desk_signals(yf):
    out = []
    try:
        data = yf.download([t for t, _, _ in DESK], period="30d", interval="60m",
                           group_by="ticker", auto_adjust=False, progress=False, threads=True)
    except Exception:
        return out
    for sym, name, label in DESK:
        try:
            df = data[sym].dropna()
            c, h, l = df["Close"], df["High"], df["Low"]
            if len(c) < 30:
                continue
            delta = c.diff()
            up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
            dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
            rsi = float(100 - 100 / (1 + up.iloc[-1] / max(dn.iloc[-1], 1e-12)))
            mid, sd = c.rolling(20).mean(), c.rolling(20).std()
            pctb = float((c.iloc[-1] - (mid.iloc[-1] - 2 * sd.iloc[-1])) / (4 * sd.iloc[-1]))
            tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
            atr_ratio = float(tr.iloc[-1] / tr.rolling(14).mean().iloc[-2])
            ema9, ema21 = c.ewm(span=9).mean().iloc[-1], c.ewm(span=21).mean().iloc[-1]
            day = c[c.index.date == c.index[-1].date()]
            prev = c[c.index.date < c.index[-1].date()]
            chg = float(c.iloc[-1] / prev.iloc[-1] - 1) if len(prev) else 0.0
            out.append(dict(name=name, label=label, price=float(c.iloc[-1]), chg=chg,
                            rsi=rsi, pctb=pctb, atr=atr_ratio,
                            trend="up" if ema9 > ema21 else "down",
                            spark=[float(v) for v in c.iloc[-40:]], fx=sym.endswith("=X"),
                            bars=len(day)))
        except Exception:
            continue
    return out


# ---- Economic calendar (ForexFactory's free weekly feed; no key needed) -----------
CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CAL_CCY = {"USD": "US", "JPY": "Japan", "CNY": "China", "EUR": "Europe", "GBP": "UK"}
CT = ZoneInfo("America/Chicago")


def fetch_events(now):
    """Medium/high-impact US, Japan, China, Europe and UK releases still ahead this week."""
    req = urllib.request.Request(CAL_URL, headers={"User-Agent": "Mozilla/5.0 (zen-scanner)"})
    raw = json.load(urllib.request.urlopen(req, timeout=20))
    out = []
    for e in raw:
        imp = str(e.get("impact", "")).lower()
        ccy = str(e.get("country", "")).upper()
        if imp not in ("high", "medium") or ccy not in CAL_CCY:
            continue
        try:
            t = dt.datetime.fromisoformat(str(e["date"])).astimezone(CT)
        except Exception:
            continue
        if t < now - dt.timedelta(hours=1):
            continue
        out.append(dict(time=t.isoformat(), ccy=ccy, where=CAL_CCY[ccy], title=str(e.get("title", "")),
                        impact=imp, forecast=str(e.get("forecast") or ""), previous=str(e.get("previous") or "")))
    return sorted(out, key=lambda x: x["time"])


def update_events(d, now):
    """Refresh d["events"]; on a failed fetch keep the last good list and note the error."""
    try:
        d["events"] = dict(time=now.isoformat(), items=fetch_events(now), error="")
    except Exception as ex:
        old = d.get("events") or {}
        d["events"] = dict(time=old.get("time", ""), items=old.get("items", []), error=type(ex).__name__)


def update_scan(z, now):
    d = load()
    s = z.LAST_SCAN
    picks = []
    if s.get("picks") is not None:
        for _, r in s["picks"].sort_values("score", ascending=False).head(12).iterrows():
            picks.append(dict(
                ticker=r["ticker"], side=r["side"], strike=num(r["strike"]),
                expiry=str(r["expiry"])[:10], cost=num(r["mid"], 0) * 100,
                score=num(r["score"], 0), style=r["style"], tags=z.pick_tags(r),
                group=txt(r.get("group", "")), with_sector=txt(r.get("with_sector", "")),
                price=num(r.get("price"))))
    watches = []
    for w in s.get("watches") or []:
        watches.append(dict(ticker=w["ticker"], status=w["status"], top=w["top"],
                            bot=w["bot"], mid=w["mid"], price=w["price"]))
    d["scan"] = dict(time=now.isoformat(), picks=picks, watches=watches, session=getattr(z, "SESSION", "am"),
                     rs={k: v for k, v in (s.get("rs") or {}).items()})
    try:
        d["desk"] = desk_signals(z.yf)
        d["desk_time"] = now.isoformat()
    except Exception:
        pass
    update_events(d, now)
    save(d)


def update_review(z, now):
    d = load()
    df = z.LAST_REVIEW
    if df is None or df.empty:
        return
    cards, cohorts = legacy_cards(df, z.WIN_AT, z.CUT_AT)
    top = []
    for _, r in df.sort_values("peak_ret", ascending=False).head(6).iterrows():
        if r["peak_ret"] <= 0:
            continue
        top.append(dict(ticker=r["ticker"], side=r["side"], strike=num(r["strike"]),
                        expiry=str(r["expiry"])[:10], peak=num(r["peak_ret"], 0),
                        now=num(r["final_ret"], 0), style=r["style"]))
    sector = []
    if "group" in df.columns:
        t = df[df["grade"].isin(["WIN", "LOSS"]) & (df["group"].fillna("").astype(str) != "")]
        for (grp, side), g in t.groupby(["group", "side"]):
            sector.append(dict(group=grp, side=side, wins=int((g["grade"] == "WIN").sum()), n=len(g)))
    d["review"] = dict(time=now.isoformat(), cards=cards, cohorts=cohorts, model="legacy_estimate", top=top, sector=sector)
    save(d)


def update_futures(zf, now):
    """Store the latest futures scan (and refresh the market desk) in data.json."""
    d = load()
    r = zf.LAST_RUN
    d["futures"] = dict(time=now.isoformat(), slot=r.get("slot", ""),
                        setups=r.get("setups", []), watches=r.get("watches", []),
                        levels=r.get("levels", {}), missing=r.get("missing", []))
    try:
        d["futures_pending"] = pending_setups(zf.read_log())
    except Exception:
        pass
    try:
        desk = desk_signals(zf.z.yf)
        if desk:
            d["desk"], d["desk_time"] = desk, now.isoformat()
    except Exception:
        pass
    update_events(d, now)
    save(d)


def pending_setups(log, limit=10):
    if log is None or log.empty:
        return []
    op = log[log["grade"].astype(str) == "open"].tail(limit)
    out = []
    for _, r in op.iloc[::-1].iterrows():
        ft = r.get("failed_time")
        out.append(dict(contract=r["contract"], tf=r["tf"], dir=int(r["dir"]), time=str(r["scan_time"]),
                        entry=num(r["entry"]), state=txt(r.get("state")),
                        failed=txt(ft) if isinstance(ft, str) and ft else ""))
    return out


def update_zenflow(zz, now):
    """Store the latest ZenFlow run (open trades, recent signals, stats) in data.json."""
    d = load()
    log = zz.LAST.get("log")
    if log is None:
        return
    log = log.copy()
    recs = []
    for _, r in log.iloc[::-1].head(25).iterrows():
        recs.append(dict(contract=r["contract"], tf=r["tf"], time=str(r["time"]), dir=int(r["dir"]),
                         entry=num(r["entry"]), stop=num(r["stop"]), tp1=num(r["tp1"]), tp2=num(r["tp2"]),
                         tp3=num(r["tp3"]), risk_usd=num(r["risk_usd"], 0), wide=str(r["wide"]) == "True",
                         adx=num(r["adx"], 0), result=txt(r["result"]), tp=int(num(r["tp"], 0)),
                         r=num(r["r"]), usd=num(r["usd"])))
    stats = []
    closed = log[log["result"].astype(str) != "Open"]
    for (c, tf), g in closed.groupby(["contract", "tf"]):
        usd = g["usd"].astype(float)
        gw, gl = usd[usd > 0].sum(), -usd[usd < 0].sum()
        asia = g[pd.to_datetime(g["time"], utc=True).dt.tz_convert("America/Chicago").dt.hour >= 17]
        stats.append(dict(contract=c, tf=tf, n=len(g), wins=int((usd > 0).sum()), net=float(usd.sum()),
                          pf=float(gw / gl) if gl else None, asia=len(asia),
                          asia_net=float(asia["usd"].astype(float).sum()),
                          since=str(g["time"].min())))
    d["zenflow"] = dict(time=now.isoformat(), recent=recs, stats=stats)
    save(d)


def update_futures_review(zf, now):
    d = load()
    log = zf.LAST_REVIEW
    if log is None or log.empty:
        return
    done = log[log["grade"].isin(["WIN", "LOSS", "TIME", "NO FILL"])].tail(30)
    recent = []
    for _, r in done.iloc[::-1].iterrows():
        recent.append(dict(contract=r["contract"], tf=r["tf"], dir=int(r["dir"]),
                           time=str(r["scan_time"]), entry=num(r["entry"]), grade=r["grade"],
                           result_r=num(r["result_r"], 0)))
    d["futures_review"] = dict(time=now.isoformat(), stats=zf.review_stats(log), recent=recent)
    d["futures_pending"] = pending_setups(log)
    save(d)


# ---- HTML ----------------------------------------------------------------------
def spark_svg(vals, color):
    if not vals or len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pts = " ".join(f"{i * 100 / (len(vals) - 1):.1f},{28 - (v - lo) / rng * 26:.1f}"
                   for i, v in enumerate(vals))
    return (f'<svg class="spark" viewBox="0 0 100 30" preserveAspectRatio="none">'
            f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.6" '
            f'vector-effect="non-scaling-stroke"/></svg>')


def meter(label, value_text, frac, tone):
    frac = max(0.0, min(1.0, frac))
    return (f'<div class="meter"><span class="m-label">{label}</span><span class="m-val">{value_text}</span>'
            f'<span class="m-track"><span class="m-fill {tone}" style="width:{frac * 100:.0f}%"></span></span></div>')


def fmt_time(iso):
    try:
        t = dt.datetime.fromisoformat(iso)
        return t.strftime("%a %b %-d · %-I:%M %p CT")
    except Exception:
        return "—"


def desk_html(desk):
    if not desk:
        return '<p class="empty">Market data will appear after the next scan.</p>'
    cards = []
    for q in desk:
        up = q["chg"] >= 0
        tone = "pos" if up else "neg"
        price = f'{q["price"]:.4f}' if q["fx"] else f'{q["price"]:,.2f}'
        rsi_tone = "pos" if q["rsi"] >= 60 else "neg" if q["rsi"] <= 40 else "neu"
        b_tone = "warn" if q["pctb"] >= 0.9 or q["pctb"] <= 0.1 else "neu"
        a_tone = "warn" if q["atr"] >= 1.5 else "neu"
        cards.append(f'''
      <article class="card desk">
        <header><div><h3>{esc(q["name"])}</h3><p class="sub">{esc(q["label"])}</p></div>
          <div class="px"><b>{price}</b><span class="{tone}">{"▲" if up else "▼"} {abs(q["chg"]):.2%}</span></div></header>
        {spark_svg(q["spark"], "var(--pos)" if up else "var(--neg)")}
        {meter("Momentum", f'RSI {q["rsi"]:.0f}', q["rsi"] / 100, rsi_tone)}
        {meter("Stretch", f'%B {q["pctb"]:.2f}', q["pctb"], b_tone)}
        {meter("Range", f'{q["atr"]:.1f}× ATR', q["atr"] / 3, a_tone)}
        <p class="mini">RSI {q["rsi"]:.0f} · {q["atr"]:.1f}× ATR</p>
        <p class="trend">Trend <b class="{"pos" if q["trend"] == "up" else "neg"}">{q["trend"].upper()}</b><span class="t-ema"> · hourly EMA 9/21</span></p>
      </article>''')
    return '<div class="grid desk-grid">' + "".join(cards) + "</div>"


def sector_html(rs):
    if not rs:
        return '<p class="empty">Sector flow appears after the next scan.</p>'
    rows = sorted(rs.items(), key=lambda kv: kv[1], reverse=True)
    big = max(abs(v) for _, v in rows) or 1
    out = []
    for f, v in rows:
        w = abs(v) / big * 50
        side = "right" if v >= 0 else "left"
        out.append(f'<div class="flow-row"><span class="f-name">{esc(SECTOR_NAMES.get(f, f))}</span>'
                   f'<span class="f-track"><span class="f-bar {"pos" if v >= 0 else "neg"} {side}" '
                   f'style="width:{w:.1f}%"></span></span>'
                   f'<span class="f-val {"pos" if v >= 0 else "neg"}">{v:+.1%}</span></div>')
    return '<div class="card flow">' + "".join(out) + '<p class="note">5-day return vs SPY. Green = money flowing in.</p></div>'


def picks_html(picks):
    if not picks:
        return '<p class="empty">No picks passed the filters in the last scan.</p>'
    rows = []
    for p in picks:
        side = "C" if p["side"] == "call" else "P"
        flow = {"with": '<span class="chip pos">with flow</span>',
                "against": '<span class="chip neg">against</span>'}.get(p.get("with_sector") or "", "")
        tags = "".join(f'<span class="tag t-{t if t != "!" else "warn"}">{esc(t)}</span>' for t in (p["tags"] or ""))
        rows.append(f'''<tr><td><b>{esc(p["ticker"])}</b></td>
          <td class="{"pos" if side == "C" else "neg"}">{side} {p["strike"]:g}</td>
          <td>{esc(p["expiry"][5:].replace("-", "/"))}</td><td>${p["cost"]:,.0f}</td>
          <td><span class="score">{p["score"]:.0f}</span><span class="sty">{ {"short": "short", "lotto": "lottery"}.get(p["style"], "swing") }</span></td>
          <td>{tags}{flow}</td></tr>''')
    return ('<div class="card table-wrap"><table class="picks"><thead><tr><th>Ticker</th><th>Contract</th><th>Exp</th>'
            '<th>Cost</th><th>Score</th><th>Tags</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table>"
            '<p class="note">B box · E earnings · F strong flow · ! warning. Scores have shown no edge yet (11/6 verdict).</p></div>')


def boxes_html(watches):
    if not watches:
        return '<p class="empty">No boxes to watch in the last scan.</p>'
    breaking = [w for w in watches if w["status"] in ("up", "down")]
    inside = [w for w in watches if w["status"] == "inside"][:6]
    out = []
    for w in breaking:
        up = w["status"] == "up"
        edge = w["top"] if up else w["bot"]
        out.append(f'''<div class="box-card {"pos" if up else "neg"}"><div class="b-head"><b>{esc(w["ticker"])}</b>
          <span class="chip {"pos" if up else "neg"}">{"Breaking up" if up else "Breaking down"}</span></div>
          <p>Edge <b>{edge:,.2f}</b> · now {w["price"]:,.2f}</p><p class="note">Wait for the punchback to the edge.</p></div>''')
    for w in inside:
        rng = (w["top"] - w["bot"]) or 1
        pos = max(0, min(1, (w["price"] - w["bot"]) / rng))
        out.append(f'''<div class="box-card"><div class="b-head"><b>{esc(w["ticker"])}</b><span class="chip neu">In a box</span></div>
          <div class="range"><span class="r-dot" style="left:{pos * 100:.0f}%"></span><span class="r-mid"></span></div>
          <p class="r-lab"><span>{w["bot"]:,.2f}</span><span>{w["top"]:,.2f}</span></p></div>''')
    return '<div class="grid box-grid">' + "".join(out) + "</div>"


def review_html(rv):
    if not rv:
        return '<p class="empty">The scorecard updates after the Saturday review.</p>'
    cards = []
    def render_card(c, cohort=False):
        lotto=c.get("lotto")
        dollars=c.get("dollars")
        rate=c.get("rate")
        good=dollars is not None and dollars>=0
        tone="pos" if good else "neg" if dollars is not None else "warn"
        label="doubled" if lotto else "target rate"
        rate_text=f"{rate:.0%}" if rate is not None else "—"
        dollars_text=("+" if dollars>=0 else "−")+f"${abs(dollars):,.0f}" if dollars is not None else "—"
        other=c.get("other", c.get("n",0)-c["wins"]-c["losses"])
        # Historical published lottery open was hardcoded; don't repeat it as truth.
        opened=c.get("open") if (not lotto or rv.get("model")=="legacy_estimate") else None
        opened_text=str(opened) if opened is not None else "unknown"
        est=c.get("estimated")
        estimate_text=f" · {est} fallback-estimated exits" if est is not None else ""
        title=esc(c["style"].upper())+" · "+esc(c.get("version","all versions")) if cohort else esc(c["style"].upper())+" list"
        return f'''<div class="card stat"><p class="sub">{title}</p>
          <b class="big {tone}">{rate_text}</b><p>{label} · {c["wins"]}W {c["losses"]}L · {other} other resolved · {opened_text} open</p>
          <p class="{tone}">{dollars_text} modeled at $100/trade</p>
          <p class="note">{c.get("n",0)} resolved{estimate_text} · Legacy estimates, not executed trades.</p></div>'''
    for c in rv.get("cards", []):
        cards.append(render_card(c))
    cohorts="".join(render_card(c,True) for c in rv.get("cohorts",[]))
    cohort_html=(f'<h3>Scanner version cohorts · legacy estimates</h3><div class="grid stat-grid">{cohorts}</div>'
                 if cohorts else '<p class="note">Version cohorts unavailable in this historical snapshot. Rerun the review to populate them.</p>')
    top = "".join(f'<li><b>{esc(t["ticker"])}</b> {"C" if t["side"] == "call" else "P"} {t["strike"]:g} '
                  f'<span class="pos">best {t["peak"]:+.0%}</span> <span class="note">now {t["now"]:+.0%}</span></li>'
                  for t in rv.get("top", []))
    sec = "".join(f'<li>{esc(s["group"]).capitalize()} {esc(s["side"])}s: <b>{s["wins"]} of {s["n"]}</b> '
                  f'({s["wins"] / s["n"]:.0%})</li>' for s in rv.get("sector", []) if s["n"])
    sec = sec or '<li class="note">Sector test results start after the first tagged picks are graded (from 11/9).</li>'
    return ('<p class="note">Legacy research scorecard (reviewed rows only): modeled midpoint entries, daily bars and estimated exit paths. Not actual brokerage returns. Quote-based scorecard unavailable until timestamped, verified bid/ask data is captured.</p>'
            f'<div class="grid stat-grid">{"".join(cards)}</div>{cohort_html}'
            f'<div class="grid two"><div class="card"><h3>Top observed peaks · estimates</h3><ul class="list">{top}</ul></div>'
            f'<div class="card"><h3>Sector test (11/9–11/20)</h3><ul class="list">{sec}</ul>'
            f'<p class="note">To beat: defensive calls 67%, tech calls 18%.</p></div></div>')


def candles_svg(ch, lines=(), box=None, w=320, h=150):
    """Small candlestick chart. ch = {"bars": [[o,h,l,c],...], "span": (start, end)} with span
    counted in bars from the right edge; lines = [(price, label, css color)]; box = (top, bot)."""
    bars = (ch or {}).get("bars") or []
    if len(bars) < 5:
        return ""
    n = len(bars)
    vals = [v for b in bars for v in (b[1], b[2])] + [p for p, _, _ in lines]
    if box:
        vals += list(box)
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.06 or 1
    lo, hi = lo - pad, hi + pad
    right = 74                                    # room for line labels
    cw = (w - right) / n
    y = lambda v: h - 4 - (v - lo) / (hi - lo) * (h - 8)
    out = [f'<svg class="chart" viewBox="0 0 {w} {h}" preserveAspectRatio="none" role="img">']
    if box:
        a, b = ch.get("span") or (n, 0)
        x0 = max(0, n - a) * cw
        x1 = max(0, n - b) * cw
        out.append(f'<rect x="{x0:.1f}" y="{y(box[0]):.1f}" width="{max(x1 - x0, 2):.1f}" '
                   f'height="{max(y(box[1]) - y(box[0]), 1):.1f}" fill="rgba(34,211,238,.10)" '
                   f'stroke="rgba(34,211,238,.45)" stroke-dasharray="3 3"/>')
    for i, (o, hh, ll, c) in enumerate(bars):
        x = i * cw + cw / 2
        col = "var(--pos)" if c >= o else "var(--neg)"
        top, bot = y(max(o, c)), y(min(o, c))
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y(hh):.1f}" y2="{y(ll):.1f}" stroke="{col}" stroke-width="1"/>'
                   f'<rect x="{x - cw * 0.32:.1f}" y="{top:.1f}" width="{cw * 0.64:.1f}" height="{max(bot - top, 0.8):.1f}" fill="{col}"/>')
    for p, label, col in lines:
        yy = y(p)
        out.append(f'<line x1="0" x2="{w - right + 2}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{col}" stroke-width="1" stroke-dasharray="4 3"/>'
                   f'<text x="{w - right + 5}" y="{yy + 3.5:.1f}" fill="{col}" font-size="10" font-family="Share Tech Mono,monospace">{esc(label)}</text>')
    out.append("</svg>")
    return "".join(out)


def adx_html(a):
    if not a:
        return ""
    trend = a.get("trending")
    lead = "buyers" if a.get("plus_di", 0) >= a.get("minus_di", 0) else "sellers"
    return (f'<p class="adx">ADX(14) 15m <b>{a["value"]:.1f}</b> '
            f'<span class="chip {"pos" if trend else "warn"}">{"Trending" if trend else "Choppy"}</span>'
            f'<span class="sty">{lead} lead (+DI {a.get("plus_di", 0):.0f} / −DI {a.get("minus_di", 0):.0f})</span></p>')


def sweeps_html(sweeps, f):
    if not sweeps:
        return ""
    merged = []
    for s in sweeps:
        m = next((m for m in merged if f(m["value"]) == f(s["value"]) and m["status"] == s["status"]), None)
        if m:
            m["names"].append(s["name"])
        else:
            merged.append(dict(value=s["value"], status=s["status"], names=[s["name"]]))
    rows = "".join(f'<li><span>{" <i>=</i> ".join(esc(n) for n in s["names"])}</span><b>{f(s["value"])}</b>'
                   f'<span class="chip {"warn" if s["status"] == "SWEPT" else "acc"}">{esc(s["status"])}</span></li>'
                   for s in merged)
    return f'<p class="sub sw-h">THIS SESSION (FROM 5 PM CT)</p><ul class="sw-list">{rows}</ul>'


def events_html(ev):
    """Event strip for the Key levels tab. EV_JS keeps it current in the browser:
    past events drop off, only the next 24h show, and the next high-impact one gets a countdown."""
    if not ev:
        return ""
    items = ev.get("items") or []
    err = (f'<p class="note warn">Calendar didn\'t load this run ({esc(ev["error"])}); showing the last good copy.</p>'
           if ev.get("error") else "")
    if not items:
        return (f'<div class="card ev"><p class="sub">EVENTS · NEXT 24H</p>'
                f'<p class="note">No medium or high-impact US, Japan, China, Europe or UK releases left this week.</p>{err}</div>')
    rows = []
    for e in items:
        t = dt.datetime.fromisoformat(e["time"])
        hi = e["impact"] == "high"
        fp = " · ".join(x for x in (f'fcst {e["forecast"]}' if e["forecast"] else "",
                                    f'prev {e["previous"]}' if e["previous"] else "") if x)
        rows.append(f'<li data-ts="{esc(e["time"])}" data-hi="{1 if hi else 0}" data-title="{esc(e["where"] + " " + e["title"])}">'
                    f'<span class="ev-t">{t.strftime("%a %-I:%M %p")}</span>'
                    f'<span class="ev-w"><b>{esc(e["where"])}</b> {esc(e["title"])}'
                    f'{f" <em>{esc(fp)}</em>" if fp else ""}</span>'
                    f'<span class="chip {"neg" if hi else "warn"}">{"High" if hi else "Med"}</span></li>')
    return (f'<div class="card ev"><div class="ev-next" hidden></div><p class="sub">EVENTS · NEXT 24H (CT)</p>'
            f'<ul class="ev-list">{"".join(rows)}</ul><p class="note ev-none" hidden>No medium or high-impact releases in the next 24 hours.</p>'
            f'{err}<p class="note">Medium and high impact only: US, Japan, China, Europe, UK. Source: ForexFactory calendar, '
            f'fetched {esc(fmt_time(ev.get("time", "")))}.</p></div>')


EV_JS = """<script>(function(){try{var now=Date.now(),day=864e5,shown=0,next=null;
document.querySelectorAll('.ev-list li').forEach(function(li){var t=Date.parse(li.dataset.ts);if(isNaN(t))return;
if(t<now-15*6e4||t>now+day){li.hidden=true;}else{shown++;}
if(li.dataset.hi==='1'&&t>now&&!next)next={t:t,title:li.dataset.title,when:li.querySelector('.ev-t').textContent};});
var none=document.querySelector('.ev-none');if(none&&!shown)none.hidden=false;
var box=document.querySelector('.ev-next');if(box&&next){var m=Math.round((next.t-now)/6e4),h=Math.floor(m/60),d=Math.floor(h/24);
var inTxt=d>=2?d+' days':h?h+'h '+(m%60)+'m':m+'m';
box.innerHTML='<span class="chip neg">NEXT HIGH IMPACT</span> <b></b> <span class="sty"></span>';
box.querySelector('b').textContent=next.title;box.querySelector('.sty').textContent=next.when+' CT · in '+inTxt;box.hidden=false;}
}catch(e){}})();</script>"""


def levels_html(levels):
    if not levels:
        return ""
    cards = []
    for name, lv in levels.items():
        dec = 1 if name == "MGC" else 2
        f = lambda x: f"{x:,.{dec}f}"
        px = lv["price"]
        # Levels at the same price (e.g. prior day high = NY high) share one row.
        rows = []
        for l in sorted(lv["levels"], key=lambda l: -l["value"]):
            if rows and round(rows[-1]["value"], dec) == round(l["value"], dec):
                rows[-1]["names"].append(l["name"])
            else:
                rows.append(dict(value=l["value"], names=[l["name"]]))
        items, placed = [], False
        for l in rows:
            if not placed and l["value"] < px:
                items.append(f'<li class="now"><span>▶ Price now</span><b>{f(px)}</b></li>')
                placed = True
            low = " ".join(l["names"]).lower()
            tone = "pos" if "high" in low else "neg" if "low" in low else ""
            items.append(f'<li><span>{" <i>=</i> ".join(esc(n) for n in l["names"])}</span><b class="{tone}">{f(l["value"])}</b>'
                         f'<em>{round(l["value"] - px, dec) + 0.0:+,.{dec}f}</em></li>')
        if not placed:
            items.append(f'<li class="now"><span>▶ Price now</span><b>{f(px)}</b></li>')
        near = []
        if lv.get("above"):
            near.append(f'{esc(lv["above"]["name"])} {f(lv["above"]["dist"])} pts above')
        if lv.get("below"):
            near.append(f'{esc(lv["below"]["name"])} {f(lv["below"]["dist"])} pts below')
        cards.append(f'''<div class="card lv"><div class="b-head"><b>{esc(name)}</b></div><p class="sty near">Nearest: {" · ".join(near) or "—"}</p>
          {adx_html(lv.get("adx"))}<ul class="lv-list">{"".join(items)}</ul>{sweeps_html(lv.get("sweeps"), f)}</div>''')
    return ('<div class="grid fut-grid">' + "".join(cards) + '</div>'
            '<p class="note">Prior day = last full Globex day (5 PM–4 PM). NY = 8:30 AM–3:00 PM CT session. '
            'Overnight = since the 5:00 PM CT reopen (on weekends, Thursday night into Friday); prior overnight = the session before\'s 5:00 PM–8:30 AM. '
            'Numbers on the right = distance from price. SWEPT = this session (since 5:00 PM CT) has traded at or through the level; '
            'UNTOUCHED = not yet. ADX(14) on 15-min bars: 20 or more = trending, under 20 = choppy.</p>')


def futures_html(fu):
    if not fu:
        return '<p class="empty">Futures setups appear after the first Asia-session scan (Sun–Thu, about 5:30 PM and 9:00 PM CT).</p>'
    cards = []
    for c in fu.get("setups", []):
        long_ = c["dir"] == 1
        tone = "pos" if long_ else "neg"
        retest = c["state"] == "retest"
        dec = 1 if c["contract"] == "MGC" else 2
        f = lambda x: f"{x:,.{dec}f}"
        low_r = '<span class="tag t-warn">R under 1</span>' if c["r"] < 1 else ""
        risk = abs(c["entry"] - c["stop"])
        past = (c["price"] - c["entry"]) * c["dir"]
        chase = risk > 0 and past > 0.5 * risk
        chase_html = (f'<p class="chase">⚠ CHASING: price is {f(past)} past the entry, more than half the '
                      f'{f(risk)}-pt stop. Entering here makes the stop {(past + risk) / risk:.1f}× wider. '
                      f'Wait for {f(c["entry"])} or skip.</p>') if chase else ""
        cards.append(f'''<div class="box-card {tone}"><div class="b-head"><b>{esc(c["contract"])} <span class="sty">{esc(c["tf"])}</span></b>
          <span class="chip {tone}">{"READY" if retest else "WATCH"} · {"LONG" if long_ else "SHORT"}</span></div>
          {chase_html}<table class="ft"><tr><td>Entry</td><td><b>{f(c["entry"])}</b></td></tr>
          <tr><td>Stop</td><td class="neg">{f(c["stop"])}</td></tr>
          <tr><td>Target</td><td class="pos">{f(c["target"])}</td></tr></table>
          {candles_svg(c.get("chart"), [(c["target"], "TARGET", "var(--pos)"), (c["entry"], "ENTRY", "var(--accent)"), (c["stop"], "STOP", "var(--neg)")], (c["top"], c["bot"]))}
          <p><b class="score">{c["r"]:.1f}R</b> <span class="sty">target: {esc(c["kind"])}</span> {low_r}</p>
          <p class="note">Risk {c["risk_ticks"]} ticks · ${c["risk_micro"]:,.0f} per {esc(c["contract"])} · ${c["risk_full"]:,.0f} per {esc(c["full"])}</p>
          <p class="note">{"Price is at the entry now." if retest else f"Price ran {f(abs(c['price'] - c['entry']))} past the edge: wait for a pullback to {f(c['entry'])}."} Now {f(c["price"])}.</p></div>''')
    if not cards:
        cards.append('<p class="empty">No box breakouts retesting in MES, MNQ or MGC right now.</p>')
    watch = []
    for w in fu.get("watches", []):
        if w["status"] == "skip":
            watch.append(f'<div class="box-card"><div class="b-head"><b>{esc(w["contract"])} <span class="sty">{esc(w["tf"])}</span></b>'
                         f'<span class="chip neu">skipped</span></div><p class="note">{esc(w["note"])}</p></div>')
            continue
        dec = 1 if w["contract"] == "MGC" else 2
        up, dn = w["status"] == "up", w["status"] == "down"
        tone = "pos" if up else "neg" if dn else ""
        label = "Breaking up" if up else "Breaking down" if dn else "In a box"
        chart = candles_svg(w.get("chart"), [(w["top"], f'{w["top"]:,.{dec}f}', "var(--pos)"),
                                             (w["bot"], f'{w["bot"]:,.{dec}f}', "var(--neg)")], (w["top"], w["bot"]))
        watch.append(f'''<div class="box-card {tone}"><div class="b-head"><b>{esc(w["contract"])} <span class="sty">{esc(w["tf"])}</span></b>
          <span class="chip {tone or "neu"}">{label}</span></div>{chart}
          <p class="note">Box {w["bot"]:,.{dec}f}–{w["top"]:,.{dec}f} · {w["bars"]} bars · now {w["price"]:,.{dec}f}</p></div>''')
    watch_html = ('<h3 class="subh">Box watch</h3><div class="grid fut-grid">' + ("".join(watch) or
                  '<p class="empty">No tight boxes in MES, MNQ or MGC right now.</p>') + '</div>')
    miss = fu.get("missing") or []
    miss_html = (f'<p class="warn">No data from Yahoo this run for {esc(", ".join(miss))}. '
                 'It will be retried at the next scan.</p>') if miss else ""
    return (f'{miss_html}<div class="grid fut-grid">{"".join(cards)}</div>{watch_html}'
            f'<p class="note">Scan {esc(fmt_time(fu.get("time", "")))} ({esc(fu.get("slot", ""))}) · Entry = broken box edge, '
            f'stop = box 50%, target = next box. 15-min and hourly bars, ~10–15 min delayed.</p>')


# ZenFlow backtests from TradingView's strategy tester (static, entered by hand).
# Market, timeframe, variant, profit factor, win rate, net $, max drawdown $ (None = not given).
BACKTESTS_MAIN = [("MGC", "15m", 1.41, 0.40, 10049, 3714), ("MNQ", "15m", 1.12, 0.40, 3650, 4779)]
BACKTESTS_VARIANTS = [
    ("Skip signals 5–6 PM CT", [("MGC 15m", 1.46), ("MNQ 15m", 1.13)], "a small lift on both"),
    ("Exit at TP1 instead of TP3", [("MGC 15m", 1.23)], "about half the profit"),
    ("5-min chart", [("MGC 5m", 1.26), ("MNQ 5m", 1.15)], "gold does better on 15-min; MNQ about the same"),
    ("Euro (6E)", [("6E 15m", 0.81)], "loses money: don't use on currencies"),
]


def pf_tone(pf):
    return "pos" if pf >= 1.3 else "warn" if pf >= 1.0 else "neg"


def backtests_html():
    cards = []
    for m, tf, pf, win, net, dd in BACKTESTS_MAIN:
        cards.append(f'''<div class="card stat bt"><p class="sub">{m} · {tf} · HELD TO TP3</p>
          <b class="big {pf_tone(pf)}">{pf:.2f}</b><p>profit factor · {win:.0%} win</p>
          <p class="pos">+${net:,.0f} net</p><p class="note">max drawdown ${dd:,.0f}</p></div>''')
    rows = []
    for name, vals, why in BACKTESTS_VARIANTS:
        pfs = " ".join(f'<span class="bt-pf"><span class="sty">{esc(k)}</span> <b class="{pf_tone(v)}">{v:.2f}</b></span>'
                       for k, v in vals)
        rows.append(f'<li><span class="bt-name">{esc(name)}</span><span class="bt-vals">{pfs}</span>'
                    f'<span class="note">{esc(why)}</span></li>')
    return (f'<div class="card bt-banner"><span class="chip warn">BACKTEST · NOT A PROMISE</span> '
            f'<span class="note">ZenFlow v2.7.5 on TradingView\'s strategy tester, Jun–Nov 2026, 1 contract held to TP3. '
            f'Past simulated results on six months of data. Live fills, slippage and future markets will differ.</span></div>'
            f'<div class="grid stat-grid">{"".join(cards)}'
            f'<div class="card"><h3>Variants (profit factor)</h3><ul class="list bt-list">{"".join(rows)}</ul>'
            f'<p class="note">Profit factor = gross wins ÷ gross losses. Above 1 made money in the test; under 1 lost.</p></div></div>')


def pending_html(pending):
    if not pending:
        return ""
    rows = []
    for r in pending:
        if r["failed"]:
            chip = '<span class="chip neg">failed · not graded</span>'
        elif r["state"] == "extended":
            chip = '<span class="chip neu">waiting for retest</span>'
        else:
            chip = '<span class="chip acc">pending</span>'
        rows.append(f'<li><b>{esc(r["contract"])}</b> {esc(r["tf"])} {"long" if r["dir"] == 1 else "short"} '
                    f'at {r["entry"]:,.{1 if r["contract"] == "MGC" else 2}f} {chip} <span class="note">{esc(fmt_time(r["time"]))}</span></li>')
    return (f'<div class="card"><h3>Since the last review</h3><ul class="list">{"".join(rows)}</ul>'
            f'<p class="note">Logged but not graded yet. The Saturday review scores them (fill, win, loss).</p></div>')


def zenflow_html(zfd):
    if not zfd or not zfd.get("recent"):
        return ('<p class="empty">ZenFlow signals appear after the bot\'s first ZenFlow run '
                '(every 15 minutes while futures trade).</p>')
    rows = []
    for r in zfd["recent"]:
        dec = 1 if r["contract"] == "MGC" else 2
        f = lambda x: "—" if x is None else f"{x:,.{dec}f}"
        long_ = r["dir"] == 1
        res = r["result"]
        if res == "Open":
            chip = f'<span class="chip acc">open{" · TP" + str(r["tp"]) if r["tp"] else ""}</span>'
        else:
            tone = "pos" if (r["usd"] or 0) > 0 else "neg" if (r["usd"] or 0) < 0 else "neu"
            chip = (f'<span class="chip {tone}">{esc(res)}</span> <b class="{tone}">{(r["r"] or 0):+.1f}R</b> '
                    f'<span class="{tone}">{"+" if (r["usd"] or 0) >= 0 else "−"}${abs(r["usd"] or 0):,.0f}</span>')
        flags = ('<span class="tag t-warn">wide</span>' if r["wide"] else "") + \
                ('<span class="tag t-F">over $250</span>' if r["risk_usd"] > 250 else "")
        rows.append(f'<tr><td><b>{esc(r["contract"])}</b> <span class="sty">{esc(r["tf"])}</span></td>'
                    f'<td class="{"pos" if long_ else "neg"}">{"Long" if long_ else "Short"}</td>'
                    f'<td>{esc(fmt_time(r["time"]))}</td><td>{f(r["entry"])}</td><td class="neg">{f(r["stop"])}</td>'
                    f'<td class="pos">{f(r["tp3"])}</td><td>${r["risk_usd"]:,.0f}{flags}</td><td>{chip}</td></tr>')
    stat_rows = []
    for st in sorted(zfd.get("stats", []), key=lambda x: (x["contract"], x["tf"])):
        pf = st["pf"]
        tone = "neu" if pf is None else pf_tone(pf)
        stat_rows.append(f'<tr><td><b>{esc(st["contract"])}</b> <span class="sty">{esc(st["tf"])}</span></td>'
                         f'<td>{st["n"]}</td><td>{st["wins"] / st["n"]:.0%}</td>'
                         f'<td><b class="{tone}">{"—" if pf is None else f"{pf:.2f}"}</b></td>'
                         f'<td class="{"pos" if st["net"] >= 0 else "neg"}">{"+" if st["net"] >= 0 else "−"}${abs(st["net"]):,.0f}</td>'
                         f'<td>{st["asia"]} · <span class="{"pos" if st["asia_net"] >= 0 else "neg"}">'
                         f'{"+" if st["asia_net"] >= 0 else "−"}${abs(st["asia_net"]):,.0f}</span></td></tr>')
    since = min((x["since"] for x in zfd.get("stats", [])), default="")
    return (f'<div class="card table-wrap"><table class="zf"><thead><tr><th>Market</th><th>Side</th><th>Signal bar (CT)</th>'
            f'<th>Entry</th><th>Stop</th><th>TP3</th><th>Risk / micro</th><th>Result</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
            f'<p class="note">Latest 25 ZenFlow v2.7.5 A+ signals, rebuilt in the bot on Yahoo bars (closed bars only). '
            f'Entry = signal bar close, stop = 5-bar swing ± 0.2 ATR, held to TP3, stop or the 5 PM CT session end, '
            f'taken only when flat, $500 day limit, 1 micro. Phone alerts go out for new signals at any hour.</p></div>'
            f'<h3 class="subh">Results by market (1 micro, since {esc(fmt_time(since))})</h3>'
            f'<div class="card table-wrap"><table class="zf"><thead><tr><th>Market</th><th>Trades</th><th>Win</th>'
            f'<th>Profit factor</th><th>Net</th><th>Asia (5 PM–midnight)</th></tr></thead><tbody>{"".join(stat_rows)}</tbody></table>'
            f'<p class="note">Yahoo\'s prices and volume differ a little from TradingView\'s CME feed, so a few signals '
            f'won\'t match your chart exactly. Bot alerts can arrive 10–25 min after the bar closes; '
            f'TradingView\'s own alerts are faster for entries.</p></div>')


def futures_review_html(fr, pending=None):
    if not fr or not fr.get("stats"):
        return '<p class="empty">The futures scorecard fills in once logged setups have played out (graded at each Saturday review).</p>'
    cards = []
    for s in fr["stats"]:
        dec = s["wins"] + s["losses"] + s["timed"]
        tone = "pos" if s["total_r"] >= 0 else "neg"
        cards.append(f'''<div class="card stat"><p class="sub">{esc(s["name"])}</p>
          <b class="big {tone}">{s["total_r"]:+.1f}R</b>
          <p>{s["wins"]}W {s["losses"]}L {s["timed"]} timed out · {s["filled"]} of {s["logged"]} filled</p>
          <p class="{tone}">{"+" if s["dollars_micro"] >= 0 else "−"}${abs(s["dollars_micro"]):,.0f} at 1 micro each</p>
          <p class="note">avg {s["avg_r"]:+.2f}R per filled trade · {s["open"]} still open</p></div>''')
    recent = fr.get("recent", [])
    filled = [r for r in recent if r["grade"] != "NO FILL"][:10]
    nofill = sum(r["grade"] == "NO FILL" for r in recent)
    rec = "".join(f'<li><b>{esc(r["contract"])}</b> {esc(r["tf"])} {"long" if r["dir"] == 1 else "short"} '
                  f'<span class="{"pos" if r["result_r"] > 0 else "neg" if r["result_r"] < 0 else "note"}">{esc(r["grade"])} {r["result_r"]:+.1f}R</span> '
                  f'<span class="note">{esc(fmt_time(r["time"]))}</span></li>' for r in filled)
    rec = rec or '<li class="note">None of the recent setups filled.</li>'
    nf = (f'<p class="note">+ {nofill} more setup{"s" if nofill != 1 else ""} never reached the entry (no fill).</p>'
          if nofill else "")
    return (f'<div class="grid stat-grid">{"".join(cards)}</div>'
            f'<div class="grid two">{pending_html(pending)}<div class="card"><h3>Recent setups (graded)</h3><ul class="list">{rec}</ul>{nf}</div></div>'
            f'<p class="note">Futures review {esc(fmt_time(fr.get("time", "")))} · stop or target first; '
            f'open at 2:00 AM CT = closed there; a bar touching both counts as the stop.</p>')


CSS = """
:root{--bg:#070b10;--panel:#0d131b;--panel2:#111a24;--line:#1c2836;--text:#d3e0ec;--dim:#6f8396;
--accent:#22d3ee;--pos:#2ee59d;--neg:#ff4d6d;--warn:#ffcc33;--violet:#a78bfa}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font:15px/1.5 "DM Sans",system-ui,sans-serif;min-height:100vh}
body:before{content:"";position:fixed;inset:0;pointer-events:none;
background-image:linear-gradient(rgba(34,211,238,.035) 1px,transparent 1px),linear-gradient(90deg,rgba(34,211,238,.035) 1px,transparent 1px);background-size:44px 44px}
main{position:relative;max-width:1180px;margin:0 auto;padding:22px 16px 60px}
.top{display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;align-items:flex-end;padding-bottom:18px;border-bottom:1px solid var(--line);margin-bottom:22px}
h1{font:900 clamp(20px,5vw,28px)/1.1 Orbitron,monospace;letter-spacing:.14em;color:var(--accent);text-shadow:0 0 22px rgba(34,211,238,.35)}
.top p{font:12px "Share Tech Mono",monospace;color:var(--dim);letter-spacing:.08em;margin-top:6px}
.live{display:flex;align-items:center;gap:8px;font:12px "Share Tech Mono",monospace;color:var(--dim)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--pos);box-shadow:0 0 10px var(--pos);animation:p 2s infinite}
@keyframes p{50%{opacity:.35}}
section{margin-top:30px}
h2{font:700 12px Orbitron,monospace;letter-spacing:.22em;color:var(--dim);margin-bottom:12px;display:flex;gap:10px;align-items:center}
h2:after{content:"";flex:1;height:1px;background:var(--line)}
h3{font:700 15px Orbitron,monospace;letter-spacing:.1em}
.grid{display:grid;gap:12px}
.desk-grid{grid-template-columns:repeat(auto-fit,minmax(210px,1fr))}
.box-grid{grid-template-columns:repeat(auto-fit,minmax(170px,1fr))}
.stat-grid{grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}
.two{grid-template-columns:repeat(auto-fit,minmax(260px,1fr));margin-top:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;position:relative;overflow:hidden}
.desk:before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,var(--accent),transparent)}
.desk header{display:flex;justify-content:space-between;gap:8px}
.sub{font:11px "Share Tech Mono",monospace;color:var(--dim);letter-spacing:.06em}
.px{text-align:right;font-family:"Share Tech Mono",monospace}.px b{display:block;font-size:17px}.px span{font-size:12px}
.spark{width:100%;height:40px;margin:10px 0 8px}
.meter{display:grid;grid-template-columns:1fr auto;gap:3px 8px;font:11px "Share Tech Mono",monospace;margin-top:8px}.meter .m-track{grid-column:1/-1}
.m-label{color:var(--dim)}.m-val{text-align:right}
.m-track{height:6px;background:var(--panel2);border-radius:3px;overflow:hidden}
.m-fill{display:block;height:100%;border-radius:3px;background:var(--dim)}
.m-fill.pos{background:var(--pos)}.m-fill.neg{background:var(--neg)}.m-fill.warn{background:var(--warn)}.m-fill.neu{background:#3b5168}
.trend{font:11px "Share Tech Mono",monospace;color:var(--dim);margin-top:10px}
.pos{color:var(--pos)}.neg{color:var(--neg)}.warn{color:var(--warn)}
.flow-row{display:grid;grid-template-columns:110px 1fr 60px;gap:10px;align-items:center;margin:7px 0;font-size:13px}
.f-track{position:relative;height:10px;background:var(--panel2);border-radius:5px}
.f-track:before{content:"";position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:var(--line)}
.f-bar{position:absolute;top:0;bottom:0;border-radius:5px}.f-bar.right{left:50%}.f-bar.left{right:50%}
.f-bar.pos{background:linear-gradient(90deg,rgba(46,229,157,.4),var(--pos))}.f-bar.neg{background:linear-gradient(270deg,rgba(255,77,109,.4),var(--neg))}
.f-val{text-align:right;font-family:"Share Tech Mono",monospace;font-size:12px}
.table-wrap{padding:0;overflow-x:auto}
table{width:100%;border-collapse:collapse;font:13px "Share Tech Mono",monospace;min-width:560px}
th{text-align:left;font-weight:400;color:var(--dim);font-size:11px;letter-spacing:.08em;padding:12px 14px;border-bottom:1px solid var(--line)}
td{padding:11px 14px;border-bottom:1px solid rgba(28,40,54,.6);white-space:nowrap}
tr:hover td{background:var(--panel2)}
.score{display:inline-block;min-width:30px;font-weight:700;color:var(--accent)}.sty{color:var(--dim);font-size:11px;margin-left:4px}
.tag,.chip{display:inline-block;font:11px "Share Tech Mono",monospace;padding:1px 7px;border-radius:999px;border:1px solid var(--line);margin-right:4px}
.t-B{color:var(--accent);border-color:rgba(34,211,238,.4)}.t-E{color:var(--violet);border-color:rgba(167,139,250,.4)}
.t-F{color:var(--warn);border-color:rgba(255,204,51,.4)}.t-warn{color:var(--neg);border-color:rgba(255,77,109,.4)}
.chip.pos{border-color:rgba(46,229,157,.45)}.chip.neg{border-color:rgba(255,77,109,.45)}.chip.neu{color:var(--dim)}
.table-wrap .note{padding:10px 14px}
.box-card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px;font-size:13px}
.box-card.pos{border-color:rgba(46,229,157,.35)}.box-card.neg{border-color:rgba(255,77,109,.35)}
.b-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.range{position:relative;height:8px;margin:14px 2px 6px;border-radius:4px;background:linear-gradient(90deg,rgba(255,77,109,.35),#24384b,rgba(46,229,157,.35))}
.r-mid{position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:var(--dim)}
.r-dot{position:absolute;top:50%;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;background:var(--accent);box-shadow:0 0 10px var(--accent)}
.r-lab{display:flex;justify-content:space-between;font:11px "Share Tech Mono",monospace;color:var(--dim)}
.stat .big{display:block;font:900 34px Orbitron,monospace;margin:6px 0}
.list{list-style:none;margin-top:10px;font-size:13px}.list li{padding:6px 0;border-bottom:1px solid rgba(28,40,54,.6)}
.note{font-size:12px;color:var(--dim);margin-top:6px}
.empty{color:var(--dim);font-size:13px;padding:14px;border:1px dashed var(--line);border-radius:10px}
footer{margin-top:40px;padding-top:16px;border-top:1px solid var(--line);font:11px "Share Tech Mono",monospace;color:var(--dim);letter-spacing:.06em;line-height:1.8}
.fut-grid{grid-template-columns:repeat(auto-fit,minmax(240px,1fr))}#setups .fut-grid{grid-template-columns:repeat(auto-fill,minmax(320px,1fr))}.fut-grid>.empty{grid-column:1/-1}.subh{font-size:12px;color:var(--dim);margin:18px 0 10px}.chart{width:100%;height:150px;margin:6px 0;display:block}.lv-list{list-style:none;margin-top:6px;font:13px "Share Tech Mono",monospace}.lv-list li{display:grid;grid-template-columns:1fr auto 64px;gap:8px;padding:5px 0;border-bottom:1px solid rgba(28,40,54,.6)}.lv-list em{font-style:normal;color:var(--dim);text-align:right;font-size:11px}.lv-list li.now{color:var(--accent);grid-template-columns:1fr auto;border-bottom:1px solid var(--accent)}.ft{min-width:0;width:100%;margin:8px 0;font-size:14px}.ft td{padding:3px 0;border:0}.ft td:last-child{text-align:right}
.chip.warn{border-color:rgba(255,204,51,.45)}.chip.acc{color:var(--accent);border-color:rgba(34,211,238,.45)}
.adx{font:12px "Share Tech Mono",monospace;margin:2px 0 4px;display:flex;flex-wrap:wrap;gap:6px;align-items:center}.adx .sty{margin-left:0}
.sw-h{margin-top:12px}.sw-list{list-style:none;margin-top:4px;font:12px "Share Tech Mono",monospace}
.sw-list li{display:grid;grid-template-columns:1fr auto auto;gap:8px;align-items:center;padding:4px 0;border-bottom:1px solid rgba(28,40,54,.6)}.sw-list .chip{margin:0;min-width:84px;text-align:center}
.chase{margin:6px 0;padding:7px 9px;border:1px solid rgba(255,204,51,.45);border-radius:8px;background:rgba(255,204,51,.07);color:var(--warn);font-size:12px}
.bt-banner{padding:11px 14px;margin-bottom:12px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}.bt-banner .note{margin:0}
.bt-list li{display:grid;grid-template-columns:1fr;gap:2px}.bt-name{font-weight:600}.bt-vals{font-family:"Share Tech Mono",monospace}.bt-pf{margin-right:12px;white-space:nowrap}.bt-list .note{margin:0}
.tabs{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:4px;margin:-6px -16px 0;padding:10px 16px;background:rgba(7,11,16,.94);backdrop-filter:blur(8px);border-bottom:1px solid var(--line);overflow-x:auto;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tabs a{flex:0 0 auto;font:600 13px "DM Sans",sans-serif;color:var(--dim);text-decoration:none;padding:7px 12px;border:1px solid transparent;border-radius:8px;white-space:nowrap}
.tabs a:hover{color:var(--text)}.tabs a.on{color:var(--accent);border-color:rgba(34,211,238,.45);background:rgba(34,211,238,.08)}
.tg{flex:0 0 auto;font:700 10px Orbitron,monospace;letter-spacing:.16em;text-transform:uppercase;color:#3f5568;padding:0 4px 0 12px;border-left:1px solid var(--line);margin-left:6px}.tg:first-child{border:0;margin:0;padding-left:0}
.ev{margin-bottom:12px;padding:14px 16px}.ev-next{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px;padding-bottom:10px;border-bottom:1px solid var(--line);font-size:14px}.ev-next[hidden],.ev-list li[hidden],.ev-none[hidden]{display:none}
.ev-list{list-style:none;margin-top:6px;font-size:13px}.ev-list li{display:grid;grid-template-columns:118px 1fr auto;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid rgba(28,40,54,.6)}
.ev-t{font:12px "Share Tech Mono",monospace;color:var(--accent)}.ev-w em{font-style:normal;color:var(--dim);font-size:12px;margin-left:4px}
@media(max-width:520px){.ev-list li{grid-template-columns:1fr auto}.ev-t{grid-column:1/-1}}
.js .tab-panel{display:none}.js .tab-panel.on{display:block}html:not(.js) .tabs{display:none}
@media(max-width:520px){.flow-row{grid-template-columns:92px 1fr 52px}}
.age{font:11px "Share Tech Mono",monospace;letter-spacing:.04em;padding:1px 8px;border-radius:999px;border:1px solid var(--line);color:var(--dim);white-space:nowrap}
.age.stale{color:var(--warn);border-color:rgba(255,204,51,.5);background:rgba(255,204,51,.07)}.age:empty{display:none}
.near{margin:-4px 0 6px;margin-left:0}.lv-list i,.sw-list i{font-style:normal;color:var(--dim)}.mini{display:none}
@media(max-width:520px){
.desk-grid{grid-template-columns:1fr 1fr;gap:8px}.desk{padding:11px}.desk header{flex-direction:column;gap:2px}
.desk h3{font-size:13px}.desk .sub{display:none}.desk .px{text-align:left}.desk .px b{font-size:15px;display:inline;margin-right:6px}
.desk .spark{height:26px;margin:6px 0 4px}.desk .meter{display:none}.mini{display:block;font:10px "Share Tech Mono",monospace;color:var(--dim)}
.desk .trend{margin-top:4px}.t-ema{display:none}
.zf td{font-size:12px}.picks{min-width:0}.picks thead{display:none}.picks tbody,.picks tr{display:block}
.picks tr{display:grid;grid-template-columns:auto 1fr auto;gap:2px 12px;padding:10px 14px;border-bottom:1px solid rgba(28,40,54,.6)}
.picks td{padding:0;border:0;white-space:normal}.picks td:nth-child(3):before{content:"exp ";color:var(--dim)}
.picks td:nth-child(3),.picks td:nth-child(6){text-align:right}.picks td:nth-child(4){color:var(--dim)}
.picks tr:hover td{background:none}}
"""


def age_chip(iso, warn_hours):
    """Filled in by AGE_JS in the viewer's browser: how old the data is, flagged STALE past warn_hours."""
    if not iso:
        return ""
    return f'<span class="age" data-ts="{esc(iso)}" data-warn="{warn_hours}"></span>'


AGE_JS = """<script>(function(){try{var now=Date.now();
document.querySelectorAll('.age[data-ts]').forEach(function(el){var t=Date.parse(el.dataset.ts);if(isNaN(t))return;
var m=Math.max(0,Math.round((now-t)/60000)),h=Math.floor(m/60),txt=h>=48?Math.floor(h/24)+'d':h?h+'h '+(m%60)+'m':m+'m';
var stale=m>=60*parseFloat(el.dataset.warn||'4');el.textContent=(stale?'STALE · ':'')+'updated '+txt+' ago';
el.classList.add(stale?'stale':'fresh');});}catch(e){}})();</script>"""


TAB_JS = """<script>(function(){var tabs=["levels","zenflow","setups","backtests","futscore","markets","picks","sectors","boxes","scorecard"];
function get(){try{return localStorage.getItem("zenTab")}catch(e){return null}}
function show(t,save){if(tabs.indexOf(t)<0)t="levels";
document.querySelectorAll(".tab-panel").forEach(function(p){p.classList.toggle("on",p.id===t)});
document.querySelectorAll(".tabs a").forEach(function(a){var on=a.dataset.tab===t;a.classList.toggle("on",on);a.setAttribute("aria-selected",on);if(on&&a.scrollIntoView)a.scrollIntoView({block:"nearest",inline:"center"})});
if(save){try{localStorage.setItem("zenTab",t)}catch(e){}try{history.replaceState(null,"","#"+t)}catch(e){}}}
document.querySelectorAll(".tabs a").forEach(function(a){a.addEventListener("click",function(e){e.preventDefault();show(a.dataset.tab,true);
var n=document.querySelector(".tabs");if(n.getBoundingClientRect().top<0)n.scrollIntoView()})});
window.addEventListener("hashchange",function(){show(location.hash.slice(1),true)});
show(location.hash.slice(1)||get()||"levels",false);})();</script>"""


def render():
    d = load()
    scan, rv = d.get("scan") or {}, d.get("review")
    built = dt.datetime.now(ZoneInfo("America/Chicago"))
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Zen Quant Desk</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@700;900&family=Share+Tech+Mono&family=DM+Sans:wght@400;600&display=swap" rel="stylesheet">
<style>{CSS}</style><script>document.documentElement.classList.add("js")</script></head><body><main>
<div class="top"><div><h1>ZEN QUANT DESK</h1>
<p>REAL DATA · BOX SCANNER · SECTOR FLOW · FUTURES DESK</p></div>
<div class="live"><span class="dot"></span>Last scan {esc(fmt_time(scan.get("time", "")))}{" (evening)" if scan.get("session") == "pm" else ""} · futures {esc(fmt_time((d.get("futures") or {}).get("time", "")))}</div></div>

<nav class="tabs" role="tablist" aria-label="Sections">
<span class="tg">Futures</span><a href="#levels" data-tab="levels">Key levels</a><a href="#zenflow" data-tab="zenflow">ZenFlow</a><a href="#setups" data-tab="setups">Box setups</a><a href="#backtests" data-tab="backtests">Backtests</a><a href="#futscore" data-tab="futscore">Futures score</a>
<span class="tg">Markets</span><a href="#markets" data-tab="markets">Market desk</a>
<span class="tg">Stocks</span><a href="#picks" data-tab="picks">Picks</a><a href="#sectors" data-tab="sectors">Sector flow</a><a href="#boxes" data-tab="boxes">Box watch</a><a href="#scorecard" data-tab="scorecard">Scorecard</a>
</nav>

<section class="tab-panel" id="levels"><h2>KEY LEVELS · ASIA SESSION {age_chip((d.get("futures") or {}).get("time"), 4)}</h2>{events_html(d.get("events"))}{levels_html((d.get("futures") or {}).get("levels")) or '<p class="empty">Key levels appear after the first Asia-session scan (Sun–Thu, about 5:30 PM and 9:00 PM CT).</p>'}</section>

<section class="tab-panel" id="zenflow"><h2>ZENFLOW SIGNALS</h2>{zenflow_html(d.get("zenflow"))}</section>

<section class="tab-panel" id="setups"><h2>FUTURES SETUPS {age_chip((d.get("futures") or {}).get("time"), 4)}</h2>{futures_html(d.get("futures"))}</section>

<section class="tab-panel" id="backtests"><h2>ZENFLOW BACKTESTS</h2>{backtests_html()}</section>

<section class="tab-panel" id="futscore"><h2>FUTURES SCORECARD</h2>{futures_review_html(d.get("futures_review"), d.get("futures_pending"))}</section>

<section class="tab-panel" id="markets"><h2>MARKET DESK {age_chip(d.get("desk_time"), 4)}</h2>{desk_html(d.get("desk"))}
<p class="note">Hourly bars, ~15 min delayed. The April dashboard's three signals, now on real prices. Untested: context, not trade calls.</p></section>

<section class="tab-panel" id="picks"><h2>TODAY'S PICKS {age_chip(scan.get("time"), 26)}</h2>{picks_html(scan.get("picks"))}</section>

<section class="tab-panel" id="sectors"><h2>SECTOR FLOW {age_chip(scan.get("time"), 26)}</h2>{sector_html(scan.get("rs"))}</section>

<section class="tab-panel" id="boxes"><h2>BOX WATCH {age_chip(scan.get("time"), 26)}</h2>{boxes_html(scan.get("watches"))}</section>

<section class="tab-panel" id="scorecard"><h2>SCORECARD</h2>{review_html(rv)}
<p class="note">Latest review: {esc(fmt_time((rv or {}).get("time", "")))} · legacy short/swing rules: +100% target, −50% modeled stop; lottery: +100% or expiry.</p></section>

<footer>RESEARCH TOOL · NOT FINANCIAL ADVICE · DATA: YAHOO FINANCE<br>
Page built {esc(built.strftime("%a %b %-d, %-I:%M %p CT"))}</footer>
</main>{AGE_JS}{EV_JS}{TAB_JS}</body></html>"""
    os.makedirs(DOCS, exist_ok=True)
    open(os.path.join(DOCS, "index.html"), "w").write(page)
    open(os.path.join(DOCS, ".nojekyll"), "w").write("")
