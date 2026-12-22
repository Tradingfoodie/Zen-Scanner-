"""Connect revised box/gear gate to the already-tested read-only Robinhood adapter.
This module intentionally has no broker order endpoints. Historical replay and
unconfirmed setups never reach the options provider.
"""
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from gears import confirmation
from ladder import Rules,replay,target_space
from qualify import confirm as baseline_confirm
from robinhood_adapter import inspect_capture
from operate import clock,exact,grid,bars_from_dir,read,atomic
from replay import frame
import pandas as pd

def chart_gate(candidate,daily,quarter,raw5,older30,session,cutoff):
    if candidate["status"]!="APPROACHING_LOWER_CONFIRMATION" or not candidate["midpoint_pass"] or not candidate["space"]["passes"]:
        return {"chart_pass":False,"reason":"higher_gear_midpoint_space_gate_pending"}
    if not raw5 or not older30:
        return {"chart_pass":False,"reason":"full_frozen_hourly_4h_5m_and_30m_context_required"}
    z=replay(daily);source=next((x for x in z["zones"] if x.id==candidate["source"]["id"]),None)
    if source is None:return {"chart_pass":False,"reason":"source_box_not_reproduced"}
    side=1 if candidate["direction"]=="CALL" else -1
    if not candidate.get("break_time"):return {"chart_pass":False,"reason":"completed_gear_break_missing"}
    actual=confirmation(source,side,candidate["boundary"],source.atr,candidate["break_time"],raw5[-1],quarter,
                        candidate["spot"],lambda entry,stop:target_space(z["zones"],source,daily,side,entry,stop,Rules(),candidate["boundary"]))
    if not actual["chart_pass"]:return actual
    # Preserve frozen hourly bias, higher structure and lower-timeframe structural
    # confirmation as a separate conservative gate, without replacing next-box target.
    baseline=baseline_confirm(candidate,raw5,daily,session,cutoff,older30)
    actual["frozen_confirmation"]=baseline
    actual["chart_pass"]=bool(baseline["chart_pass"])
    if not actual["chart_pass"]:actual["reason"]="frozen_lower_or_higher_structure_gate_failed"
    return actual

def route_contract(candidate,chart,session,cutoff,close,checked_at,provider=None,news_checked=False):
    if not chart.get("chart_pass") or not news_checked:
        return {"status":"chart_or_news_gate_failed","matches":[]}
    if checked_at<cutoff or checked_at>=close or checked_at-cutoff>timedelta(minutes=10):
        return {"status":"retrospective_or_outside_live_window","matches":[]}
    if provider is None:return {"status":"robinhood_capture_required","matches":[]}
    # The existing provider adapter fails closed because individual feed source
    # is unverified. Never manufacture matches or allow a numerical-only pass.
    result=provider(candidate,chart,session)
    return result|{"matches":[],"status":result.get("status","official_feed_unverified")}

def run(report_path,archive_path,market_dir,lower_dir,capture_dir,calendar_path,output,contract_router=route_contract):
    report=read(report_path);archive=read(archive_path);session=report["session"]
    cal=read(calendar_path);sc=clock(session,cal)
    if sc is None:raise RuntimeError("exchange closed")
    market,_=bars_from_dir(market_dir)
    lower_dir=Path(lower_dir);raw5,err=bars_from_dir(lower_dir/"intraday5");older,errs=bars_from_dir(lower_dir/"context30")
    entries=[];audit=[]
    for c in report["approaching"]:
        s=c["ticker"];daily=pd.DataFrame(archive["symbols"][s])
        q=exact(market.get(s,[]),grid(sc["open"],sc["cutoff"],15))
        a=[];b=[]
        for day in cal[-10:]:
            dc=clock(day["date"],cal);end=sc["cutoff"] if day["date"]==session else dc["close"]
            x=exact([v for v in raw5.get(s,[]) if v["t"][:10]==day["date"]],grid(dc["open"],end,5))
            if x is None:a=[];break
            a.append(x)
        for day in cal[:-10][-30:]:
            dc=clock(day["date"],cal)
            x=exact([v for v in older.get(s,[]) if v["t"][:10]==day["date"]],grid(dc["open"],dc["close"],30))
            if x is None:b=[];break
            b.append(x)
        chart=chart_gate(c,daily,q,a,b,session,sc["cutoff"]) if q is not None else {"chart_pass":False,"reason":"missing_current_15m_grid"}
        # A complete news capture as of cutoff is required; don't conflate absent
        # headlines with missing provider data.
        news_files=list((lower_dir/"news").glob("*.json"))
        news_checked=False
        for p in news_files:
            z=read(p);data=z.get("data") or {};rq=z.get("request") or {}
            try:
                covers= (s in str(rq.get("symbols","")).split(",") and
                        pd.Timestamp(rq["end"])==pd.Timestamp(sc["cutoff"]) and
                        pd.Timestamp(rq["start"])<=pd.Timestamp(sc["open"])-pd.Timedelta(days=1) and
                        not z.get("error") and not data.get("next_page_token") and isinstance(data.get("news"),list))
            except Exception:covers=False
            if covers:news_checked=True;break
        def provider(c,chart,session):
            folder=Path(capture_dir)/(c["ticker"]+"_"+c["direction"])
            if not folder.exists():return {"status":"robinhood_capture_required","matches":[]}
            # Chart's current reference matches existing contract strike screen.
            return inspect_capture(folder,c["ticker"],c["direction"],chart["spot"],date.fromisoformat(session))
        contract=contract_router(c,chart,session,sc["cutoff"],sc["close"],datetime.now(timezone.utc),provider,news_checked)
        audit.append({"ticker":s,"direction":c["direction"],"approach_status":c["status"],"chart":chart,"news_checked":news_checked,"contract":contract,"ready":False})
    result={"session":session,"approaching_examined":len(audit),"candidate_audit":audit,"ready":entries,"errors":err+errs,"orders":0}
    atomic(output,result);return result
