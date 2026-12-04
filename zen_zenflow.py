"""ZenFlow Scanner v2.7.5, A+ continuation signals, ported from the Pine script so the bot
can find the same setups on Yahoo bars. Default inputs only (A+ Only on, chop filter on,
no session filter, no HTF filter, exits all at TP3, $500 daily loss limit, 1 contract).

Pine reference: ZenFlow Scanner v2.7.5 (USER;529ee7bd6aee4e5baf48e84eb33a12c0).
A+ long  = close > EMA21 and EMA9 > EMA21, close > session VWAP, volume > SMA20 x mult,
           close > highest high of the last `brk` bars, and (close > high of the last 2 bars
           or a bullish rejection candle), ADX(14) >= 20. Short is the mirror.
New signal = rising edge, bar closed, not within 10 bars of the last signal.
Taken only when flat and the day's loss limit isn't hit. Entry = signal bar close,
stop = 5-bar swing low/high -/+ 0.2 ATR, TP1/2/3 = 1/2/3 R. A trade ends at TP3, the stop
(checked first; a bar touching both = stop) or at the open of the next trading day's first bar.
"""
import datetime as dt
import math

import numpy as np
import pandas as pd

EMA_FAST, EMA_SLOW, VOL_LEN, ATR_LEN, ADX_LEN, ADX_MIN = 9, 21, 20, 14, 14, 20.0
TRIGGER_LB, WICK_RATIO, SWING_LB, STOP_BUF = 2, 1.2, 5, 0.20
COOLDOWN, RR = 10, (1.0, 2.0, 3.0)
DAY_LOSS = 500.0
# ZenFlow "Auto" instrument mode: NQ/MNQ -> NQ, ES/MES -> ES/MES, anything else -> Manual.
MODE = {"MNQ": (1.20, 1), "MES": (1.10, 3), "MGC": (1.20, 1)}   # volume multiplier, break lookback


def rma(s, n):
    """Pine's ta.rma (Wilder): SMA seed, then alpha = 1/n."""
    s = s.astype(float)
    out = np.full(len(s), np.nan)
    v = s.to_numpy()
    first = np.flatnonzero(~np.isnan(v))
    if len(first) == 0 or len(v) - first[0] < n:
        return pd.Series(out, index=s.index)
    i0 = first[0] + n - 1
    out[i0] = np.nanmean(v[first[0]:i0 + 1])
    for i in range(i0 + 1, len(v)):
        out[i] = out[i - 1] + (v[i] - out[i - 1]) / n if not np.isnan(v[i]) else out[i - 1]
    return pd.Series(out, index=s.index)


def ema(s, n):
    """Pine's ta.ema: SMA seed for the first value, then alpha = 2/(n+1)."""
    v = s.astype(float).to_numpy()
    out = np.full(len(v), np.nan)
    if len(v) < n:
        return pd.Series(out, index=s.index)
    out[n - 1] = v[:n].mean()
    a = 2 / (n + 1)
    for i in range(n, len(v)):
        out[i] = a * v[i] + (1 - a) * out[i - 1]
    return pd.Series(out, index=s.index)


def trading_day(idx):
    """CME trading day: starts 5:00 PM Central (ZenFlow's newDay and VWAP anchor)."""
    return pd.Index((idx + pd.Timedelta(hours=7)).date)


def indicators(df, vol_mult, brk):
    o, h, l, c, v = (df[k].astype(float) for k in ("Open", "High", "Low", "Close", "Volume"))
    day = trading_day(df.index)
    x = pd.DataFrame(index=df.index)
    x["ema_f"], x["ema_s"] = ema(c, EMA_FAST), ema(c, EMA_SLOW)
    pv = (c * v).groupby(day).cumsum()
    vv = v.groupby(day).cumsum()
    x["vwap"] = (pv / vv.replace(0, np.nan)).to_numpy()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    x["atr"] = rma(tr, ATR_LEN)
    up, dn = h.diff(), -l.diff()
    plus = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    trr = rma(tr, ADX_LEN)
    pdi, mdi = 100 * rma(plus, ADX_LEN) / trr, 100 * rma(minus, ADX_LEN) / trr
    dx = (100 * (pdi - mdi).abs() / (pdi + mdi)).fillna(0)
    x["adx"] = rma(dx, ADX_LEN)
    high_vol = v > v.rolling(VOL_LEN).mean() * vol_mult
    bull = (c > x["ema_s"]) & (x["ema_f"] > x["ema_s"])
    bear = (c < x["ema_s"]) & (x["ema_f"] < x["ema_s"])
    if brk <= 1:
        bh, bl = c > h.shift(1), c < l.shift(1)
    else:
        bh, bl = c > h.rolling(brk).max().shift(1), c < l.rolling(brk).min().shift(1)
    th, tl = c > h.rolling(TRIGGER_LB).max().shift(1), c < l.rolling(TRIGGER_LB).min().shift(1)
    rng = (h - l).clip(lower=1e-9)
    body = (c - o).abs()
    upper, lower = h - np.maximum(o, c), np.minimum(o, c) - l
    loc = (c - l) / rng
    bull_rej = (lower >= body * WICK_RATIO) & (loc >= 0.60) & (c > o)
    bear_rej = (upper >= body * WICK_RATIO) & (loc <= 0.40) & (c < o)
    chop_ok = x["adx"] >= ADX_MIN
    x["long"] = (bull & (c > x["vwap"]) & high_vol & bh & (th | bull_rej) & chop_ok).fillna(False)
    x["short"] = (bear & (c < x["vwap"]) & high_vol & bl & (tl | bear_rej) & chop_ok).fillna(False)
    x["swing_lo"], x["swing_hi"] = l.rolling(SWING_LB).min(), h.rolling(SWING_LB).max()
    x["day"] = day
    return x


def tick_round(p, tick):
    return round(round(p / tick) * tick, 10)


def signals(df, contract, tick, pv):
    """Every ZenFlow A+ signal in df (closed bars only), with what happened to each."""
    vol_mult, brk = MODE.get(contract, (1.20, 1))
    x = indicators(df, vol_mult, brk)
    o, h, l, c = (df[k].astype(float).to_numpy() for k in ("Open", "High", "Low", "Close"))
    L, S = x["long"].to_numpy(), x["short"].to_numpy()
    raw = L | S
    day = x["day"].to_numpy()
    atr, adx = x["atr"].to_numpy(), x["adx"].to_numpy()
    out, trade = [], None
    last_sig = None
    day_pl, cur_day = 0.0, None
    for i in range(1, len(df)):
        new_day = day[i] != day[i - 1]
        # 1) manage the open trade (bars after the signal bar)
        if trade and i > trade["i"]:
            d = trade["dir"]
            end = None
            if new_day:
                end, px = "Session end", o[i]
            elif (l[i] <= trade["stop"]) if d == 1 else (h[i] >= trade["stop"]):
                end, px = ("Stopped after TP%d" % trade["tp"]) if trade["tp"] else "Stopped", trade["stop"]
            else:
                hits = 0
                for k, t in enumerate(trade["tps"], 1):
                    if (h[i] >= t) if d == 1 else (l[i] <= t):
                        hits = k
                trade["tp"] = max(trade["tp"], hits)
                if trade["tp"] == 3:
                    end, px = "TP3", trade["tps"][2]
            if end:
                pts = d * (px - trade["entry"])
                trade.update(result=end, exit_time=df.index[i].isoformat(), pts=pts,
                             r=pts / trade["risk"] if trade["risk"] else 0.0, usd=pts * pv)
                day_pl += pts * pv
                trade = None
        if new_day:
            day_pl = 0.0
        # 2) new signal: rising edge, outside the cooldown
        if not raw[i] or raw[i - 1]:
            continue
        if last_sig is not None and i - last_sig <= COOLDOWN:
            continue
        last_sig = i
        d = 1 if L[i] else -1
        if trade or day_pl <= -DAY_LOSS or math.isnan(atr[i]):
            continue                        # not taken: a trade is open or the day's limit hit
        entry = c[i]
        stop = tick_round((x["swing_lo"].iat[i] - STOP_BUF * atr[i]) if d == 1
                          else (x["swing_hi"].iat[i] + STOP_BUF * atr[i]), tick)
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        trade = dict(i=i, time=df.index[i].isoformat(), contract=contract, dir=d, entry=entry, stop=stop,
                     tps=[tick_round(entry + d * risk * r, tick) for r in RR], risk=risk,
                     risk_usd=risk * pv, wide=risk > 2.0 * atr[i], adx=round(float(adx[i]), 1),
                     tp=0, result="Open", exit_time="", pts=None, r=None, usd=None)
        out.append(trade)
    if trade:   # still open on the last bar: mark to market
        pts = trade["dir"] * (c[-1] - trade["entry"])
        trade.update(pts=pts, r=pts / trade["risk"], usd=pts * pv)
    for t in out:
        t.pop("i", None)
    return out


def stats(trades):
    done = [t for t in trades if t["result"] != "Open"]
    wins = [t for t in done if t["usd"] > 0]
    gross_w = sum(t["usd"] for t in done if t["usd"] > 0)
    gross_l = -sum(t["usd"] for t in done if t["usd"] < 0)
    return dict(n=len(done), wins=len(wins), net=sum(t["usd"] for t in done),
                pf=(gross_w / gross_l) if gross_l else None,
                win=len(wins) / len(done) if done else None,
                avg_r=(sum(t["r"] for t in done) / len(done)) if done else None)
