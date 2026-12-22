"""Read-only Alpaca JSON adapter for existing v0.1 scanner. No trading/API calls.
Use saved tool-retrieved inputs. yfinance optional since baseline structure is pure."""
import json,math,sys,types
from datetime import datetime, date, timezone
from pathlib import Path
import pandas as pd
sys.modules.setdefault('yfinance',types.SimpleNamespace())
from zen_scanner import structure
P=Path(__file__).resolve().parent
M=json.loads((P/'universe.json').read_text())
def load_bars(dir):
    bars={}
    for f in sorted(dir.glob('*.json')):
        x=json.loads(f.read_text())
        for s,v in x['bars'].items():
            assert s not in bars
            bars[s]=v
    return bars
def frame(rows):
    df=pd.DataFrame(rows).rename(columns={'o':'Open','h':'High','l':'Low','c':'Close','v':'Volume'})
    assert not df.t.duplicated().any()
    df=df.sort_values('t')
    assert (df.Low<=df[['Open','Close']].min(axis=1)).all() and (df.High>=df[['Open','Close']].max(axis=1)).all()
    return df
def ret(d,n):return float(d.Close.iloc[-1]/d.Close.iloc[-n-1]-1)
def price_gate(row,df):
    """Audit existing suggested levels; never count an unverified projection as space."""
    side=row['direction'];sgn=1 if side=='CALL' else -1;entry=row['close'];stop=row['stop_idea'];risk=sgn*(entry-stop)
    out={'entry_reference':entry,'stop_idea':stop,'risk':risk,'verified_target':None,'verified_rr':None,'price_space_pass':False}
    if risk<=0:return out|{'price_space_reason':'stop wrong side or zero'}
    # Confirmed prior swing pivots with two completed bars on each side. Exclude last daily candle.
    k='High' if sgn==1 else 'Low'; vals=df[k].tolist()
    levels=[v for i,v in enumerate(vals[:-1]) if i>=2 and i+2<len(vals)-1 and all(sgn*v>sgn*vals[j] for j in range(i-2,i+3) if j!=i) and sgn*(v-entry)>0]
    if not levels:return out|{'price_space_reason':'no verified prior swing barrier beyond reference; projection excluded'}
    target=min(levels) if sgn==1 else max(levels);rr=sgn*(target-entry)/risk
    return out|{'verified_target':target,'verified_rr':round(rr,4),'price_space_pass':rr>=2,'price_space_reason':'nearest confirmed daily swing barrier; daily reference only'}
def contract_gate(row,spot,session_date,volume=None):
    """Separate swing gate, no assumptions when quotes/volume/standard multiplier missing."""
    from datetime import date
    sym=row['symbol'];exp=date(int('20'+sym[-15:-13]),int(sym[-13:-11]),int(sym[-11:-9]));strike=int(sym[-8:])/1000;dte=(exp-session_date).days
    q=row.get('latestQuote',{}); bid=q.get('bp');ask=q.get('ap');sp=None
    if isinstance(bid,(int,float)) and isinstance(ask,(int,float)) and 0<bid<=ask:sp=(ask-bid)/((ask+bid)/2)
    out={'symbol':sym,'expiration':str(exp),'dte':dte,'strike':strike,'side':'CALL' if sym[-9]=='C' else 'PUT','quote_time':q.get('t'),'bid':bid,'ask':ask,'spread_pct':None if sp is None else round(100*sp,4),'volume':volume,'delta':row.get('greeks',{}).get('delta'),'iv':row.get('impliedVolatility'),'cost_standard_contract':None if ask is None else round(100*ask,2)}
    checks={'dte':14<=dte<=45,'ask':isinstance(ask,(int,float)) and 0<ask<=1.50,'volume':isinstance(volume,(int,float)) and volume>=20,'spread':sp is not None and sp<=.35,'strike':abs(strike/spot-1)<=.12,'quote_timestamp':bool(q.get('t')),'delta_iv':out['delta'] is not None and out['iv'] is not None}
    return out|{'checks':checks,'passes_numeric_snapshot_gates':all(checks.values()),'live_entry':False}
def main():
    data=load_bars(P/'data/daily');frames={s:frame(v) for s,v in data.items()}
    alerts=[]; coverage={}
    for s,sector in M.items():
        if s not in frames:coverage[s]='missing';continue
        df=frames[s];coverage[s]={'bars':len(df),'last':df.t.iloc[-1]}
        if not df.t.iloc[-1].startswith('2026-12-17'):continue
        for a in structure(df,20) or []:
            a.update(ticker=s,sector=sector,original_status=a['status'],source='unchanged v0.1 structure()')
            a['rs_5d_pp']={b:round(100*(ret(df,5)-ret(frames[b],5)),3) for b in ('SPY','QQQ',sector)}
            a['rs_20d_pp']={b:round(100*(ret(df,20)-ret(frames[b],20)),3) for b in ('SPY','QQQ',sector)}
            a.update(price_gate(a,df))
            a['execution_state']='research_only';a['missing_gates']=['lower_timeframe_confirmation','verified_entry_risk','company_catalyst','current_option_chain','live_session']
            alerts.append(a)
    alerts.sort(key=lambda r:(r['status']!='STRUCTURE_TRIGGER',-r['score'],-r['rr_estimate']))
    calendar=json.loads((P/'data/calendar.json').read_text())
    expected={x['date'] for x in calendar}
    daily_quality={s:{'bars':len(d),'missing':sorted(expected-set(d.t.str.slice(0,10))),'extra':sorted(set(d.t.str.slice(0,10))-expected)} for s,d in frames.items()}
    diagnostic=diagnose(alerts)
    out={'session':'2026-12-17','retrospective':True,'coverage':coverage,'daily_quality':daily_quality,'data_symbols':len(frames),'baseline_alerts':alerts,'diagnostic':diagnostic,'qualified_entries':[]}
    (P/'replay_results.json').write_text(json.dumps(out,indent=2))
    for a in alerts:print(a['ticker'],a['direction'],a['setup'],a['score'],'close',a['close'],'verifiedR',a['verified_rr'],'RS',a['rs_5d_pp'])
def diagnose(alerts):
    # Only a forced smoke test, because daily price-space gate rejects all alerts.
    a=next(x for x in alerts if x['ticker']=='HD' and x['direction']=='CALL')
    intraday=[]; counts={}
    for f in sorted((P/'data/intraday').glob('*.json')):
        bars=json.loads(f.read_text())['bars']['HD'];counts[f.stem]=len(bars)
        assert [b['t'] for b in bars]==[f.stem+'T'+(pd.Timestamp('2026-12-17 14:30')+pd.Timedelta(minutes=i*5)).strftime('%H:%M:00Z') for i in range(78)]
        intraday.append(frame(bars))
    def aggregate(size):
        grouped=[]
        for d in intraday:
            for i in range(0,len(d)-size+1,size):
                g=d.iloc[i:i+size]
                grouped.append(dict(t=g.t.iloc[0],Open=g.Open.iloc[0],High=g.High.max(),Low=g.Low.min(),Close=g.Close.iloc[-1],Volume=g.Volume.sum()))
        return pd.DataFrame(grouped)
    lower={}
    for name,size in [('5m',1),('15m',3),('1h',12),('4h',48)]:
        df=aggregate(size);lookback=15
        lower[name]={'bars':len(df),'last_completed_bar_start':df.t.iloc[-1],'original_structure_alerts':structure(df,lookback),'note':'supplementary original logic, not a confirmed entry'}
    c=json.loads((P/'data/chain/HD_2027-01-15_calls.json').read_text())
    meta={x['data']['symbol']:x['data'] for x in json.loads((P/'data/chain/contracts.json').read_text())}
    ct=[]
    for sym,snap in c['data']['snapshots'].items():
        vol=snap.get('dailyBar',{});volume=vol.get('v') if vol.get('t','').startswith('2026-12-17') else None
        x=contract_gate({'symbol':sym,**snap},a['close'],date(2026,12,17),volume)
        m=meta.get(sym,{})
        x.update(multiplier=m.get('multiplier'),metadata_verified=m.get('multiplier')=='100' and m.get('status')=='active',feed=c['feed'],stale_for_live_entry=True)
        x['passes_numeric_snapshot_gates']=x['passes_numeric_snapshot_gates'] and x['metadata_verified'] and x['quote_time'].startswith('2026-12-17')
        if not x['metadata_verified']:x['cost_standard_contract']=None
        ct.append(x)
    ct.sort(key=lambda x:abs(x['strike']/a['close']-1))
    return {'reason':'forced diagnostic only; underlying fails 2R','ticker':'HD','direction':'CALL','price_space_rr':a['verified_rr'],'intraday_counts':counts,'lower_timeframes':lower,'contract_snapshots':ct,'quote_feed':'indicative; OPRA agreement unsigned','qualified_entries':[]}
if __name__=='__main__':main()
