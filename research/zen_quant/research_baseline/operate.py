"""Session-aware read-only Zen v0.1 orchestration; no order functions.
Connector capture or REST data files use same schema. This module reads saved snapshots."""
import argparse,json,math,os
from pathlib import Path
from datetime import datetime,date,timedelta,timezone
from zoneinfo import ZoneInfo
from collections import defaultdict
import pandas as pd
from broad_pipeline import B,inputs,snapshot,atomic,read
from replay import structure,frame,price_gate,ret,contract_gate
P=Path(__file__).resolve().parent
OPS=P/'operations'
CT=ZoneInfo('America/Chicago');ET=ZoneInfo('America/New_York')
def clock(session,cal,hhmm='14:30'):
    day=next((d for d in cal if d['date']==session),None)
    if not day:return None
    o=datetime.fromisoformat(session+'T'+day['open']).replace(tzinfo=ET)
    c=datetime.fromisoformat(session+'T'+day['close']).replace(tzinfo=ET)
    scheduled=datetime.fromisoformat(session+'T'+hhmm).replace(tzinfo=CT)
    return {'scheduled':scheduled,'open':o,'close':c,'cutoff':min(c,scheduled),'early_close':c.hour<16,'retrospective':scheduled>=c}
def grid(start,end,minutes):
    return [(start+timedelta(minutes=minutes*i)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') for i in range(int((end-start).total_seconds()//(60*minutes)))]
def bars_from_dir(dir):
    out=defaultdict(list);errors=[]
    for f in sorted(dir.glob('*.json')):
        r=read(f)
        if r.get('error') or r.get('next_page_token'):errors.append(f.name);continue
        for s,v in r.get('bars',{}).items():out[s].extend(v)
    return out,errors
def exact(rows,expected):
    # Explicitly reject any missing/duplicate/extra timestamps, including future bars.
    if sorted(x['t'] for x in rows)!=expected:return None
    try:return frame(rows)
    except Exception:return None
def discover(session,base=B,ops=OPS):
    cal=read(base/'calendar.json');sc=clock(session,cal)
    if sc is None:return {'session':session,'status':'exchange_closed','candidates':[]}
    u,dates,df,errors=inputs(base);prior=max(d for d in dates if d<session)
    prev=snapshot(u,dates,df,prior)
    op=ops/session;raw,err=bars_from_dir(op/'market15')
    expected=grid(sc['open'],sc['cutoff'],15)
    complete={s:exact(raw.get(s,[]),expected) if expected else None for s in u['equities']+u['context']}
    prior_alerts=[a for a in prev['alerts'] if a['price_space_pass']]
    current=[];history={}
    for s in u['equities']:
        if not prev['coverage'][s]['eligible'] or complete[s] is None:continue
        h=df[s][df[s].t.str[:10]<=prior].copy();q=complete[s]
        # The partial daily OHLC uses only completed 15m bars; never considered completed daily close.
        provisional={'t':session+'T00:00:00Z','Open':q.Open.iloc[0],'High':q.High.max(),'Low':q.Low.min(),'Close':q.Close.iloc[-1],'Volume':q.Volume.sum()}
        partial=pd.concat([h,pd.DataFrame([provisional])],ignore_index=True)
        history[s]=(h,partial,provisional)
        for a in structure(partial,20) or []:
            a.update(ticker=s,asof=session,baseline_origin='provisional_daily_intraday_only',original_status=a['status'],status='DEVELOPING')
            a.update(price_gate(a,partial))
            current.append(a)
    # Respect both existing prior-session candidates and developing current-session research.
    by={}
    for a in prior_alerts+current:
        s=a['ticker'];side=a['direction'];sgn=1 if side=='CALL' else -1
        if s not in history:continue
        h,partial,pv=history[s]
        old=a.get('baseline_origin','completed_prior_daily')
        spot=float(pv['Close']);ref={**a,'close':spot}
        gate=price_gate(ref,partial)
        # Require a new conditional entry to be re-evaluated after current quote, not stale prior close.
        if not gate['price_space_pass']:continue
        key=(s,side)
        # Prior baseline preferred; preserve ranking rather than optimize.
        if key in by:continue
        sec=u['sector_proxy'].get(s);rs={}
        q=complete[s];t=float(q.Close.iloc[-1]/q.Open.iloc[0]-1)
        for b in dict.fromkeys(['SPY','QQQ',sec]):
            if b and complete.get(b) is not None:
                z=complete[b];rs[b]=round(100*(t-(z.Close.iloc[-1]/z.Open.iloc[0]-1)),4)
        by[key]={**a,**gate,'ticker':s,'direction':side,'origin':old,'reference_spot':spot,'intraday_rs_pp':rs,'sector_proxy':sec,'execution_ready':False}
    result={'session':session,'scheduled_ct':sc['scheduled'].isoformat(),'cutoff_utc':sc['cutoff'].astimezone(timezone.utc).isoformat(),'early_close':sc['early_close'],'prior_daily_date':prior,'retrospective_run':True,'prior_equities_complete':sum(x['eligible'] and x['role']=='equity' for x in prev['coverage'].values()),'intraday_equities_complete':sum(complete[x] is not None for x in u['equities']),'both_equities_complete':len(history),'intraday_context_complete':sum(complete[x] is not None for x in u['context']),'coverage':{s:{'bar_count':len(raw.get(s,[])),'complete':complete[s] is not None,'prior_daily_complete':prev['coverage'][s]['eligible']} for s in complete},'errors':errors+err,'prior_alert_count':len(prev['alerts']),'prior_price_space_count':len(prior_alerts),'provisional_research_alert_count':len(current),'candidates':list(by.values())}
    op.mkdir(parents=True,exist_ok=True);atomic(op/'discovery.json',result);return result
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--session',required=True);a=p.parse_args();x=discover(a.session);print(json.dumps({k:v for k,v in x.items() if k not in ('coverage','candidates')},indent=2));print([(c['ticker'],c['direction'],c['origin'],c['verified_rr']) for c in x['candidates']])
