"""Read-only scorecard accounting and quote-sampled simulation; never places orders.

Expected sample times must come from an independently supplied exchange-session
calendar. This module does not fetch or attest market data.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from collections import Counter, defaultdict

@dataclass(frozen=True)
class Quote:
    timestamp: datetime
    contract: str
    source: str
    bid: float
    ask: float
    bid_size: int
    ask_size: int

@dataclass(frozen=True)
class Outcome:
    status: str
    reason: str
    entry: float | None = None
    exit: float | None = None
    timestamp: datetime | None = None
    pnl: float | None = None

def aware(t):
    return isinstance(t, datetime) and t.utcoffset() is not None

def valid(q):
    return (aware(q.timestamp) and bool(q.contract) and bool(q.source)
            and all(isfinite(x) for x in (q.bid,q.ask))
            and 0 <= q.bid <= q.ask and q.ask > 0
            and q.bid_size >= 0 and q.ask_size >= 0)

def simulate(entry, quotes, expected_times, *, cutoff, expiry,
             source_attested=False, entry_signal_time=None, max_entry_delay_seconds=60,
             max_spread=.20, max_premium=1.50, stop=.50, target=2.0):
    """Simulate buying one at observed ask, exiting one at observed bid.

    No midpoint, intrinsic, last-price or OHLC fallback. Missing/invalid sample
    before outcome invalidates chronology. Positive displayed size is required.
    Expected sample times span post-entry through min(cutoff,expiry), including
    the final boundary. Sampling cannot establish actual fills or intraperiod path.
    """
    unknown=lambda reason: Outcome("UNKNOWN",reason)
    if not source_attested: return unknown("quote provenance unverified")
    if not (0 < stop < 1 < target and 0 < max_spread <= 1 and max_premium > 0
            and max_entry_delay_seconds >= 0):
        return unknown("invalid rule parameters")
    if not all(aware(t) for t in (cutoff,expiry,entry_signal_time)):
        return unknown("timezone-aware signal, cutoff and expiry required")
    if not valid(entry) or not entry.bid > 0 or min(entry.bid_size,entry.ask_size)<1:
        return unknown("no two-sided entry liquidity")
    if not entry_signal_time <= entry.timestamp <= min(cutoff,expiry) or (
        entry.timestamp-entry_signal_time).total_seconds()>max_entry_delay_seconds:
        return unknown("entry quote not timely")
    if (entry.ask-entry.bid)/((entry.ask+entry.bid)/2)>max_spread or entry.ask>max_premium:
        return unknown("entry spread or ask budget failed")
    end=min(cutoff,expiry)
    times=list(expected_times)
    if (not times or not all(aware(t) for t in times) or times[-1]!=end
        or any(a>=b for a,b in zip(times,times[1:]))
        or times[0]<=entry.timestamp):
        return unknown("invalid/incomplete expected sample calendar")
    ticks={}
    for q in quotes:
        if not aware(q.timestamp): return unknown("invalid timestamp")
        if q.timestamp<=entry.timestamp or q.timestamp>end: continue
        if q.timestamp in ticks and ticks[q.timestamp]!=q:
            return unknown("conflicting sample timestamp")
        ticks[q.timestamp]=q
    expected=set(times)
    if any(t not in expected for t in ticks):
        return unknown("quote timestamp outside expected grid")
    for t in times:
        q=ticks.get(t)
        if q is None or not valid(q) or q.contract!=entry.contract or q.source!=entry.source:
            return unknown("missing/invalid/mixed quote path")
        # No executable bid, including 0 bid: cannot assume a stop fill.
        if q.bid<=0 or q.bid_size<1: return unknown("no exit-side liquidity")
        if q.bid<=entry.ask*stop or q.bid>=entry.ask*target:
            status="STOP" if q.bid<=entry.ask*stop else "TARGET"
            return Outcome(status,"sampled bid; hypothetical",entry.ask,q.bid,t,100*(q.bid-entry.ask))
        if t==expiry:
            return Outcome("EXPIRY_EXIT","sampled pre-expiry bid; hypothetical",entry.ask,q.bid,t,100*(q.bid-entry.ask))
    return Outcome("OPEN","covered through cutoff; hypothetical",entry.ask)

def episode_key(version, style, contract, signal_id):
    """Stable explicit structure/signal episode; independent of repeated scan time."""
    if not all(isinstance(x,str) and x.strip() for x in (version,style,contract,signal_id)):
        raise ValueError("all identity fields required")
    return (version,style,contract,signal_id)

def unique_episodes(records):
    """Retain first observation; reject conflicting metadata for one episode."""
    unique={}
    for row in records:
        key=episode_key(*(row[k] for k in ("version","style","contract","signal_id")))
        if key in unique:
            if unique[key]!=row: raise ValueError("conflicting repeated episode")
        else: unique[key]=row
    return list(unique.values())

def summarize_outcomes(outcomes):
    outcomes=list(outcomes)
    c=Counter(o.status for o in outcomes)
    resolved=sum(c[k] for k in ("TARGET","STOP","EXPIRY_EXIT"))
    return dict(n=sum(c.values()),targets=c["TARGET"],stops=c["STOP"],
                expiry_exits=c["EXPIRY_EXIT"],open=c["OPEN"],unknown=c["UNKNOWN"],
                target_rate=c["TARGET"]/resolved if resolved else None,
                simulated_pnl=sum(o.pnl for o in outcomes if o.pnl is not None) if resolved else None)

def legacy_cards(df, win_at=2., cut=.5):
    """Preserve old model as estimated only, separately accounting for versions.
    Even non-fallback daily-bar outcomes are not executable quote simulations.
    """
    def card(g,style,version):
        lot=style=="lottery"
        if lot:
            dec=g[g["expired"] | (g["peak_ret"]>=1)]
            win=dec["peak_ret"]>=1
            w=int(win.sum()); l=len(dec)-w
            dollars=float((win*1.0+(~win)*dec["final_ret"].clip(lower=-1)).sum())*100
            other=0
        else:
            dec=g[g["grade"].isin(["WIN","LOSS","EXPIRED"])]
            w=int((dec["grade"]=="WIN").sum()); l=int((dec["grade"]=="LOSS").sum())
            other=int((dec["grade"]=="EXPIRED").sum())
            dollars=w*100*(win_at-1)+l*100*(cut-1)+float(dec.loc[dec["grade"]=="EXPIRED","final_ret"].sum())*100
        estimated=int(dec["gest"].fillna(False).sum()) if "gest" in dec and not lot else None
        if lot and "gest" in dec:
            # gest describes a different stop/target rule and is not lottery provenance.
            estimated=None
        return dict(style=style,version=version,wins=w,losses=l,other=other,n=len(dec),
                    rate=w/len(dec) if len(dec) else None,dollars=dollars if len(dec) else None,
                    open=len(g)-len(dec),estimated=estimated,lotto=lot,model="legacy_estimate")
    df=df.copy()
    if "ver" not in df: df["ver"]="unversioned"
    df["ver"]=df["ver"].fillna("unversioned").replace("","unversioned")
    overall=[]; cohorts=[]
    for key,style in (("short","short"),("swing","swing"),("lotto","lottery")):
        g=df[df["style"]==key]
        if g.empty: continue
        overall.append(card(g,style,"all versions"))
        for v,h in g.groupby("ver"): cohorts.append(card(h,style,str(v)))
    return overall,cohorts
