"""Broad, read-only daily replay on the existing v0.1 structure(). Append-only-as-of watchlist.
Run: python broad_pipeline.py --from-date 2026-12-10 --to-date 2026-12-17
No direct trading or network. Input JSON from bounded Alpaca connector calls.
"""
import argparse,csv,json,math,os
from pathlib import Path
from datetime import datetime
import pandas as pd
from replay import structure,frame,ret,price_gate
P=Path(__file__).resolve().parent
B=P/'broad'
def read(p):return json.loads(p.read_text())
def atomic(p,o):
    tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(o,indent=2,allow_nan=False));os.replace(tmp,p)
def inputs(base=B):
    u=read(base/'universe.json');cal=read(base/'calendar.json');data={};errors=[]
    for f in sorted((base/'raw/daily').glob('*.json')):
        d=read(f)
        if d.get('error') or d.get('next_page_token'):errors.append({'file':f.name,'reason':'failed or incomplete page'});continue
        for s,v in d['bars'].items():
            if s in data:raise ValueError('duplicate symbol '+s)
            try:
                z=frame(v);assert z.t.str[:10].nunique()==len(z);data[s]=z
            except Exception as e:errors.append({'symbol':s,'reason':'invalid data: '+str(e)})
    return u,[x['date'] for x in cal],data,errors
def snapshot(u,dates,frames,asof):
    if asof not in dates:raise ValueError('as-of not trading day')
    expected=dates[:dates.index(asof)+1];coverage={};alerts=[]
    def hist(s):
        if s not in frames:return None
        x=frames[s];return x[x.t.str[:10]<=asof]
    def complete(s):
        x=hist(s);return x is not None and len(x)>=61 and list(x.t.str[:10])==expected
    for s in u['equities']+u['context']:
        d=hist(s);actual=[] if d is None else list(d.t.str[:10]);ok=complete(s)
        coverage[s]={'role':'equity' if s in u['equities'] else 'benchmark','bars':len(actual),'missing':len(set(expected)-set(actual)),'last_date':actual[-1] if actual else None,'eligible':ok}
        if not ok or s not in u['equities']:continue
        sec=u['sector_proxy'].get(s)
        for a in structure(d,20) or []:
            a.update(ticker=s,sector_proxy=sec,asof=asof,original_status=a['status'])
            a.update(price_gate(a,d))
            # 2R must also exist at a prospective breakout trigger for a pending near-level setup.
            if a['status']=='WATCH':
                prospective=(a['level']+.05*a['atr']) if a['direction']=='CALL' else (a['level']-.05*a['atr'])
                a['conditional_daily_close_trigger']=round(prospective,4)
                a['entry_reference']=prospective
                gate=price_gate({**a,'close':prospective},d);a.update(gate)
            else:a['conditional_daily_close_trigger']=None
            a['rs_5d_pp']={x:round(100*(ret(d,5)-ret(hist(x),5)),3) if complete(x) else None for x in dict.fromkeys(['SPY','QQQ',sec]) if x}
            a['rs_20d_pp']={x:round(100*(ret(d,20)-ret(hist(x),20)),3) if complete(x) else None for x in dict.fromkeys(['SPY','QQQ',sec]) if x}
            a['lower_tf']='not_verified';a['contract_gate']='not_requested';a['catalyst']='not_checked';a['execution_ready']=False
            a['observation_state']='approaching_entry' if a['price_space_pass'] else 'developing'
            a['reason']='daily diagnostic 2R only; intraday confirmation/structural risk/contract unavailable' if a['price_space_pass'] else 'fails verified prior-pivot price-space screen'
            alerts.append(a)
    alerts.sort(key=lambda x:(x['status']!='STRUCTURE_TRIGGER',-x['score'],-x['rr_estimate']))
    # Rank preserved. Selection order for attention: passing price-space followed by baseline rank.
    for rank,a in enumerate(alerts,1):a['baseline_rank']=rank
    return {'asof':asof,'coverage':coverage,'alerts':alerts,'execution_ready':[]}
def transition(state,snap,dates,frames):
    asof=snap['asof'];last=state.get('last_session')
    # Idempotent re-run: no duplicate events; reject accidental out-of-order appends.
    if last and asof<=last:
        if asof==last:return state
        raise ValueError('refuse out-of-order update')
    active=state.setdefault('watchlist',{});events=state.setdefault('events',[])
    current={f"{a['ticker']}|{a['direction']}|{a['setup']}":a for a in snap['alerts']}
    for key,r in list(active.items()):
        if r['state'] in ('invalidated','expired'):continue
        s=r['ticker'];d=frames.get(s)
        # Missing/late data cannot be an invalidation.
        if not snap['coverage'].get(s,{}).get('eligible'):
            r['data_status']='missing_or_incomplete';continue
        row=d[d.t.str[:10]==asof].iloc[-1];r['data_status']='observed'
        signed=1 if r['direction']=='CALL' else -1
        if signed*(float(row.Close)-r['initial_stop'])<=0:
            r['state']='invalidated';r['closed_on']=asof
            events.append({'session':asof,'key':key,'event':'invalidated','reason':'completed daily close crossed frozen discovery stop'})
        elif key not in current:
            age=dates.index(asof)-dates.index(r['last_seen'])
            if age>=5:
                r['state']='expired';r['closed_on']=asof
                events.append({'session':asof,'key':key,'event':'expired','reason':'not refreshed for five trading sessions; not a stop'})
            else:r['state']='developing';r['status_reason']='not refreshed on latest session'
    # Never immediately reopen an invalidated idea on the same bar.
    for key,a in current.items():
        prev=active.get(key)
        if prev and prev.get('closed_on')==asof:continue
        if prev is None or prev['state'] in ('invalidated','expired'):
            episode=1 if prev is None else prev['episode']+1
            r={'key':key,'episode':episode,'ticker':a['ticker'],'direction':a['direction'],'setup':a['setup'],'first_seen':asof,'last_seen':asof,'initial_reference':a['close'],'initial_stop':a['stop_idea'],'state':'discovery','data_status':'observed','latest':a}
            active[key]=r
            events.append({'session':asof,'key':key,'episode':episode,'event':'discovery','reference':a['close'],'stop':a['stop_idea']})
        else:r=prev;r['last_seen']=asof;r['latest']=a;r['data_status']='observed'
        target=a['observation_state']
        if target!=r['state']:events.append({'session':asof,'key':key,'episode':r['episode'],'event':target,'reason':a['reason']})
        r['state']=target;r['status_reason']=a['reason']
    state['last_session']=asof
    # Separate cohort outcomes at fixed discovery CLOSE; not entry or fills.
    outcomes=[]
    for e in events:
        if e['event']!='discovery':continue
        sym,side,_=e['key'].split('|');d=frames.get(sym)
        if d is None:continue
        idx=dates.index(e['session']);end=dates.index(asof);sign=1 if side=='CALL' else -1;ref=e['reference']
        row={'key':e['key'],'episode':e['episode'],'discovery':e['session'],'reference':ref,'basis':'discovery close; hypothetical underlying only'}
        for h in (1,3,5):
            if idx+h>end:continue
            want=dates[idx+1:idx+h+1];x=d[d.t.str[:10].isin(want)]
            if list(x.t.str[:10])!=want:continue
            row[f'{h}d_signed_pct']=100*sign*(float(x.Close.iloc[-1])/ref-1)
            row[f'{h}d_mfe_pct']=max(0,100*max(sign*(float(v)/ref-1) for v in (x.High if sign==1 else x.Low)))
            row[f'{h}d_mae_pct']=min(0,100*min(sign*(float(v)/ref-1) for v in (x.Low if sign==1 else x.High)))
        outcomes.append(row)
    state['outcomes']=outcomes
    return state
def run(start,end,base=B,output=None):
    u,dates,frames,errors=inputs(base);output=output or base/'state';output.mkdir(parents=True,exist_ok=True)
    file=output/'watchlist.json';old=read(file) if file.exists() else {'watchlist':{},'events':[],'outcomes':[]}
    for day in dates:
        if not start<=day<=end:continue
        snap=snapshot(u,dates,frames,day);snap['request_errors']=errors
        if old.get('last_session') and day<old['last_session']:continue
        if old.get('last_session')==day:
            # Replays with existing state only read existing snapshot; never rewrite history.
            if not (output/f'{day}.json').exists():raise ValueError('state/snapshot mismatch')
            continue
        old=transition(old,snap,dates,frames);atomic(output/f'{day}.json',snap);atomic(file,old)
        print(day,'equities eligible',sum(x['eligible'] and x['role']=='equity' for x in snap['coverage'].values()),'alerts',len(snap['alerts']),'2R',sum(x['price_space_pass'] for x in snap['alerts']),'active',sum(r['state'] not in ('expired','invalidated') for r in old['watchlist'].values()))
    return old
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--from-date',required=True);p.add_argument('--to-date',required=True);p.add_argument('--reset-output',help='new output directory for an independent replay');a=p.parse_args()
    run(a.from_date,a.to_date,output=Path(a.reset_output) if a.reset_output else None)
