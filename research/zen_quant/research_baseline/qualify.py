"""Confirmed-close, retest and structural risk gate, separate from original v0.1."""
import json,math
from datetime import datetime,timedelta,timezone
from collections import defaultdict
from pathlib import Path
import pandas as pd
from operate import B,OPS,read,clock,grid,exact,bars_from_dir,atomic,ET
from broad_pipeline import inputs
def aggregate(daily,size):
    out=[]
    for x in daily:
        for i in range(0,len(x)-size+1,size):
            q=x.iloc[i:i+size];out.append(dict(t=q.t.iloc[0],Open=q.Open.iloc[0],High=q.High.max(),Low=q.Low.min(),Close=q.Close.iloc[-1],Volume=q.Volume.sum()))
    return pd.DataFrame(out)
def pivots(x,col,side,limit=None):
    vals=x[col].tolist();end=len(vals) if limit is None else min(len(vals),limit)
    return [(i,float(vals[i]),str(x.t.iloc[i])) for i in range(2,end-2) if all(side*vals[i]>side*vals[j] for j in range(i-2,i+3) if j!=i)]
def context(x):
    hi=pivots(x,'High',1);lo=pivots(x,'Low',-1)
    def kind():
        if len(hi)<2 or len(lo)<2:return 'insufficient_confirmed_pivots'
        if hi[-1][1]>hi[-2][1] and lo[-1][1]>lo[-2][1]:return 'higher_highs_higher_lows'
        if hi[-1][1]<hi[-2][1] and lo[-1][1]<lo[-2][1]:return 'lower_highs_lower_lows'
        return 'mixed'
    return {'bars':len(x),'structure':kind(),'last_two_high_pivots':hi[-2:],'last_two_low_pivots':lo[-2:]}
def weekly(d,session):
    q=d.copy();q['week']=pd.to_datetime(q.t.str[:10]).dt.to_period('W-FRI')
    current=pd.Timestamp(session).to_period('W-FRI')
    q=q[q.week<current]
    return pd.DataFrame([dict(t=str(k),Open=g.Open.iloc[0],High=g.High.max(),Low=g.Low.min(),Close=g.Close.iloc[-1],Volume=g.Volume.sum()) for k,g in q.groupby('week')])
def atr(x,i):
    if i<15:return None
    q=x.iloc[i-14:i].copy();prev=x.Close.shift().iloc[i-14:i];v=pd.concat([(q.High-q.Low),(q.High-prev).abs(),(q.Low-prev).abs()],axis=1).max(axis=1).mean()
    return float(v) if math.isfinite(v) and v>0 else None
def confirm(candidate,raw,daily,session,cutoff,older30=None):
    side=1 if candidate['direction']=='CALL' else -1
    f=aggregate(raw,1);m=aggregate(raw,3);h=aggregate(raw,12);v=aggregate(raw,48)
    if older30:v=pd.concat([aggregate(older30,8),v],ignore_index=True)
    info={'weekly':context(weekly(daily,session)),'daily':context(daily),'four_hour':context(v),'bar_counts':{'5m':len(f),'15m':len(m),'1h':len(h),'4h':len(v)}}
    if len(h)<50:return info|{'chart_pass':False,'reason':'insufficient 1h history'}
    em20=float(h.Close.ewm(span=20,adjust=False).mean().iloc[-1]);em50=float(h.Close.ewm(span=50,adjust=False).mean().iloc[-1])
    bias=side*(em20-em50)>0 and side*(float(h.Close.iloc[-1])-em20)>0
    info['hourly_bias']={'pass':bias,'ema20':em20,'ema50':em50,'last':float(h.Close.iloc[-1])}
    # Both weekly and 4h must have sufficient structure; mixed permitted for reversal only if downstream full close/retest/risk passes.
    sufficient=all(info[k]['structure']!='insufficient_confirmed_pivots' for k in ('weekly','four_hour','daily'))
    info['higher_structure_available']=sufficient
    hi='High' if side==1 else 'Low';lo='Low' if side==1 else 'High'
    breaks=[]
    for i in range(5,len(m)):
        t=pd.Timestamp(m.t.iloc[i])+pd.Timedelta(minutes=15)
        if str(m.t.iloc[i])[:10]!=session:continue
        pp=pivots(m,hi,side,limit=i)
        if not pp:continue
        _,level,anchor=pp[-1];c=float(m.Close.iloc[i]);prev=float(m.Close.iloc[i-1])
        if side*(c-level)>0 and side*(prev-level)<=0:breaks.append((i,level,anchor,t))
    info['break_count']=len(breaks)
    completed=[]
    # Evaluate breaks, confirm retest and later close, invalidate if later material violation.
    for _,level,anchor,bt in breaks:
        ix=[i for i,t in enumerate(f.t) if pd.Timestamp(t)>=bt and str(t)[:10]==session]
        for i in ix:
            a=atr(f,i)
            if a is None:continue
            tol=.25*a;c=float(f.Close.iloc[i])
            if side*(c-level)<-tol:break
            ext=float(f[lo].iloc[i])
            if abs(ext-level)>tol or side*(c-level)<=0:continue
            stop=ext-side*tol;trigger=float(f[hi].iloc[i])
            for j in ix:
                if j<=i:continue
                c2=float(f.Close.iloc[j])
                if side*(c2-level)<-tol:break
                if side*(c2-trigger)>0:
                    if any(side*(float(f.Close.iloc[k])-level)<-tol or side*(float(f[lo].iloc[k])-stop)<=0 for k in range(j+1,len(f))):break
                    completed.append(dict(level=level,anchor=anchor,break_close=str(bt),retest=f.t.iloc[i],confirm_close=str(pd.Timestamp(f.t.iloc[j])+pd.Timedelta(minutes=5)),stop=stop,trigger=trigger))
                    break
            break
    info['completed_retests']=completed
    if not completed:return info|{'chart_pass':False,'reason':'no completed 15m break plus 5m retest/confirmation'}
    z=completed[-1];spot=float(f.Close.iloc[-1]);risk=side*(spot-z['stop'])
    levels=[p[1] for p in pivots(daily,hi,side)+pivots(h,hi,side) if side*(p[1]-spot)>0]
    target=(min(levels) if side==1 else max(levels)) if levels else None
    rr=side*(target-spot)/risk if risk>0 and target is not None else None
    info.update(entry=z,spot=spot,stop=z['stop'],target=target,rr=rr,chart_pass=bool(bias and sufficient and rr is not None and rr>=2))
    info['reason']='structural chart diagnostic passed' if info['chart_pass'] else 'hourly bias, higher structure or >=2R not verified'
    return info
def run(session,base=B,ops=OPS):
    cal=read(base/'calendar.json');sc=clock(session,cal);op=ops/session;disc=read(op/'discovery.json')
    if not sc:return {'session':session,'qualified_entries':[]}
    u,dates,frames,_=inputs(base)
    required=[x for x in cal if x['date']<=session][-10:]
    dailyraw,err=bars_from_dir(op/'intraday5');ctxraw,_=bars_from_dir(op/'context30');older_required=[x for x in cal if x['date']<required[0]['date']][-30:];news=[];news_error=[]
    for f in (op/'news').glob('*.json'):
        a=read(f)
        if a.get('error') or (a.get('data') or {}).get('next_page_token'):news_error.append(f.name)
        news.extend((a.get('data') or {}).get('news',[]))
    output=[]
    for c in disc['candidates']:
        s=c['ticker'];raw=[];gaps=[]
        for d in required:
            dc=clock(d['date'],cal);end=sc['cutoff'] if d['date']==session else dc['close'];exp=grid(dc['open'],end,5)
            rows=[r for r in dailyraw.get(s,[]) if r['t'][:10]==d['date']]
            f=exact(rows,exp)
            if f is None:gaps.append(d['date'])
            else:raw.append(f)
        d=frames[s];d=d[d.t.str[:10]<session]
        older=[];context_gaps=[]
        if s in ctxraw:
            for old in older_required:
                oc=clock(old['date'],cal);ex=grid(oc['open'],oc['close'],30)
                x=exact([r for r in ctxraw[s] if r['t'][:10]==old['date']],ex)
                if x is None:context_gaps.append(old['date'])
                else:older.append(x)
        res={'chart_pass':False,'reason':'missing 5m data','missing_sessions':gaps} if gaps else confirm(c,raw,d,session,sc['cutoff'],older if not context_gaps else None)
        res['extended_4h_sessions']=len(older);res['extended_context_missing']=context_gaps
        matches=[]
        for n in news:
            try:
                created=pd.Timestamp(n['created_at']);updated=pd.Timestamp(n.get('updated_at',n['created_at']))
                if s in n.get('symbols',[]) and created<=pd.Timestamp(sc['cutoff']) and updated<=pd.Timestamp(sc['cutoff']):
                    matches.append({k:n.get(k) for k in ['headline','created_at','updated_at','url','symbols']})
            except Exception:continue
        output.append({'ticker':s,'direction':c['direction'],'origin':c['origin'],'daily_diagnostic_R':c['verified_rr'],'rs':c['intraday_rs_pp'],'chart':res,'news_status':'partial_or_unavailable' if news_error or not list((op/'news').glob('*.json')) else 'headlines_checked_no_causal_claim','headlines':matches,'option_status':'not_checked_historical_cutoff_no_contemporaneous_chain','ready':False})
    result={'session':session,'scheduled_ct':disc['scheduled_ct'],'retrospective':True,'candidates':output,'qualified_entries':[]}
    atomic(op/'qualification.json',result);return result
if __name__=='__main__':
    import sys
    r=run(sys.argv[1]);print([(x['ticker'],x['direction'],x['chart']['chart_pass'],x['chart']['reason'],x['chart'].get('break_count'),len(x['chart'].get('completed_retests',[])),len(x['headlines'])) for x in r['candidates']])
