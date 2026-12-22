"""Actual-data daily ladder scan on frozen connector inputs.
Run only against completed historical candles; broad equity universe stays intact.
"""
import argparse,json,sys
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from dataclasses import asdict
import pandas as pd
from ladder import Rules,replay,target_space
from gears import completed_gears,confirmation
from broad_pipeline import inputs,read,atomic
from operate import clock,grid,exact,bars_from_dir
from replay import frame
from history import merge_calendar,merge_daily

ET=ZoneInfo("America/New_York")
EXPLICIT_WATCH=["F","CELH","BABA","ENPH","LULU","XLE","HOOD","XOM"]
EXTRAS=["F","CELH","BABA"]
def date_at(df,i):return str(df.t.iloc[i])[:10]
def daily_close_time(df,i,cal):
    day=date_at(df,i);d=next(c for c in cal if c["date"]==day)
    return datetime.fromisoformat(day+"T"+d["close"]).replace(tzinfo=ET).isoformat()

def describe_zone(z,df,i):
    return asdict(z)|{"stable_id":z.kind+":"+date_at(df,z.start)+":"+date_at(df,z.formed),"start_date":date_at(df,z.start),"formed_date":date_at(df,z.formed),"end_date":date_at(df,z.end),
        "retired_date":date_at(df,z.retired) if z.retired is not None else None,
        "top_touch_dates":[date_at(df,j) for j in z.top_touches],"bottom_touch_dates":[date_at(df,j) for j in z.bottom_touches],
        "current_top":z.top(i),"current_bottom":z.bottom(i),"current_midpoint":z.midpoint(i)}

def discover_one(ticker,df,market,cal,session,cutoff,rs=None,extended=None,r=Rules()):
    z=replay(df,r)
    i=len(df);spot=float(market.Close.iloc[-1])
    gears=completed_gears(market,session,cutoff)
    if extended is not None:
        ex=completed_gears(extended,session,cutoff,30,"extended")
        gears["extended"]=ex
    else:gears["extended"]={"mode":"not_captured","4H":[],"8H":[]}
    # Prefer the most recent completed gear close for midpoint bias, with daily
    # as the fallback. A regular 4H or a complete extended 4H/8H may qualify.
    g=[]
    for name in ("4H","8H"):
        for x in gears[name]+gears["extended"][name]:g.append(x|{"gear":name})
    g.sort(key=lambda v:pd.Timestamp(v["close_time"]))
    mid_ref=g[-1]["Close"] if g else float(df.Close.iloc[-1])
    record={"ticker":ticker,"daily_sessions":len(df),"spot":spot,"asof":str(cutoff),
            "zones":len(z["zones"]),"events":len(z["events"]),"gears":gears,"rs_pp":rs or {},
            "status":"NO_VALIDATED_ACTIVE_BOX","candidate":None}
    active=z["active"];br=z["last_break"]
    if active is None and not (br and br["state"]=="FLIPPED_AWAIT_RETEST"):
        if z["provisional"]:
            record["status"]="PROVISIONAL_CHANNEL_ONLY";record["provisional_channel"]=describe_zone(z["provisional"],df,i)
        return record,z
    if active is not None:
        source=active;mid=source.midpoint(i);side=1 if mid_ref>mid else (-1 if mid_ref<mid else 0)
        if not side:
            return record|{"status":"AT_MIDPOINT","active":describe_zone(source,df,i)},z
        boundary=source.top(i) if side==1 else source.bottom(i)
        buffer=r.break_atr*source.atr
        # A completed current-session gear must close through the appropriate
        # frozen boundary. A price crossing without that completed close stays developing.
        breaks=[x for x in g if side*(x["Close"]-boundary)>buffer and side*(float(df.Close.iloc[-1])-boundary)<=buffer]
        break_time=breaks[0]["close_time"] if breaks else None
        break_gear=breaks[0]["gear"] if breaks else None
    else:
        source=next(x for x in z["zones"] if x.id==br["zone_id"])
        side=br["side"];boundary=br["boundary"];mid=(source.midpoint(br["i"]))
        break_time=daily_close_time(df,br["i"],cal);break_gear="24H"
        buffer=r.break_atr*source.atr
    tol=r.touch_atr*source.atr
    trigger=boundary+side*buffer
    # Pre-breakout invalidation uses the established 50% line, matching the
    # user's midpoint framework. Do not invent a tight post-retest stop before
    # price confirms the old boundary as the new floor or ceiling.
    stop=mid
    # Risk evaluation is prospective at trigger if inside the range, actual
    # latest completed price when extended beyond it.
    entry=max(spot,trigger) if side==1 else min(spot,trigger)
    space=target_space(z["zones"],source,df,side,entry,stop,r,boundary)
    midpoint_ok=side*(mid_ref-mid)>0
    # Same-session 4H break may be negated by newer completed gear or 15m close.
    failed_flip=break_time is not None and side*(spot-boundary)<-tol
    near=side*(spot-boundary)>=-r.approach_atr*source.atr
    if failed_flip:status="INVALIDATED"
    elif not midpoint_ok:status="DEVELOPING_MIDPOINT"
    elif not space["passes"]:status="DEVELOPING_SPACE_BLOCKED"
    elif break_time is not None:status="APPROACHING_LOWER_CONFIRMATION"
    elif near:status="APPROACHING_GEAR_CLOSE"
    else:status="DEVELOPING_NOT_NEAR_BOUNDARY"
    c={"ticker":ticker,"direction":"CALL" if side==1 else "PUT","source":describe_zone(source,df,i),
       "setup":"BOX_FLIP" if source.kind=="HORIZONTAL" else "CHANNEL_FLIP","midpoint":mid,"midpoint_reference":mid_ref,
       "midpoint_pass":midpoint_ok,"boundary":boundary,"structural_stop":stop,"conditional_trigger":trigger,
       "entry_reference":entry,"spot":spot,"break_time":break_time,"break_gear":break_gear,
       "old_boundary_role":("support" if side==1 else "resistance") if break_time else "pending_conversion",
       "space":space,"status":status,"chart_pass":False,"option_status":"not_requested_chart_gate"}
    return record|{"status":status,"candidate":c},z

def load_supp(path):
    x=read(path)
    if x.get("error") or x.get("next_page_token"):raise RuntimeError("incomplete supplemental capture")
    return x["bars"]

def scan(base,market_dir,supp,session,out,extended_dir=None,history_path=None):
    cal=read(base/"calendar.json");sc=clock(session,cal)
    if sc is None:raise RuntimeError("exchange closed")
    u,dates,df,errors=inputs(base)
    expected=[d for d in dates if d<session]
    prior=read(history_path) if history_path and history_path.exists() else {"calendar":[],"symbols":{}}
    whole_cal=merge_calendar(prior["calendar"],cal)
    archive={"calendar":whole_cal,"symbols":dict(prior["symbols"])}
    raw,err=bars_from_dir(market_dir)
    ext={}
    if extended_dir and extended_dir.exists():ext,xx=bars_from_dir(extended_dir);err+=xx
    for s,rows in load_supp(supp/"supplement_daily.json").items():df[s]=frame(rows)
    for s,rows in load_supp(supp/"supplement_market15.json").items():raw[s]=rows
    syms=u["equities"]+EXTRAS+["XLE"]
    complete={s:exact(v,grid(sc["open"],sc["cutoff"],15)) for s,v in raw.items()}
    recs=[];ladders={};excluded=[]
    for s in syms:
        f=df.get(s);q=complete.get(s)
        if f is None or list(f.t.str[:10])!=expected or q is None:
            excluded.append({"ticker":s,"daily_complete":f is not None and list(f.t.str[:10])==expected,"intraday_complete":q is not None})
            continue
        earlier=pd.DataFrame(prior["symbols"][s]) if s in prior["symbols"] else None
        try:f=merge_daily(earlier,f,whole_cal,session)
        except ValueError as e:
            excluded.append({"ticker":s,"daily_complete":False,"intraday_complete":True,"history_conflict":str(e)});continue
        archive["symbols"][s]=f.to_dict("records")
        ret=float(q.Close.iloc[-1]/q.Open.iloc[0]-1)
        rs={}
        for bench in dict.fromkeys(["SPY","QQQ",u["sector_proxy"].get(s)]):
            b=complete.get(bench)
            if b is not None:rs[bench]=100*(ret-float(b.Close.iloc[-1]/b.Open.iloc[0]-1))
        extframe=frame(ext[s]) if s in ext and ext[s] else None
        res,z=discover_one(s,f,q,whole_cal,session,sc["cutoff"],rs,extframe)
        recs.append(res)
        ladders[s]={"zones":[describe_zone(x,f,len(f)) for x in z["zones"]],
                    "events":[x|{"date":date_at(f,x["i"])} for x in z["events"]],
                    "last_break":z["last_break"],"provisional":describe_zone(z["provisional"],f,len(f)) if z["provisional"] else None}
    ranks={"APPROACHING_LOWER_CONFIRMATION":0,"APPROACHING_GEAR_CLOSE":1}
    cands=sorted([v["candidate"] for v in recs if v["candidate"] and v["status"] in ranks],
                 key=lambda c:(ranks[c["status"]],-c["space"]["rr"]))
    out.mkdir(parents=True,exist_ok=True)
    report={"session":session,"cutoff":str(sc["cutoff"]),"mode":"historical_replay","rules":asdict(Rules()),
            "requested_equities":len(u["equities"]),"covered_equities":sum(x["ticker"] in u["equities"] for x in recs),
            "supplemental_requested":EXTRAS+["XLE"],"supplemental_covered":sum(x["ticker"] in EXTRAS+["XLE"] for x in recs),
            "context_etfs_complete":sum(complete.get(s) is not None for s in u["context"]),
            "excluded":excluded,"errors":errors+err,"records":recs,"approaching":cands,"qualified_entries":[]}
    atomic(out/"report.json",report);atomic(out/"persistent_ladders.json",ladders);atomic(out/"daily_archive.json",archive)
    print("summary:",{k:v for k,v in report.items() if k not in ("records","approaching","rules","excluded","errors")})
    print("states:",pd.Series([v["status"] for v in recs]).value_counts().to_dict())
    print("approaching:",[(c["ticker"],c["direction"],c["status"],round(c["space"]["rr"],3)) for c in cands])
    for v in recs:
        if v["ticker"] in EXPLICIT_WATCH:
            c=v["candidate"];print("watch",v["ticker"],v["status"],None if not c else (c["direction"],round(c["conditional_trigger"],3),c["space"]))
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--base",type=Path,required=True);p.add_argument("--market",type=Path,required=True);p.add_argument("--supplement",type=Path,required=True);p.add_argument("--session",required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--extended",type=Path);p.add_argument("--history",type=Path);a=p.parse_args()
    scan(a.base,a.market,a.supplement,a.session,a.output,a.extended,a.history)
