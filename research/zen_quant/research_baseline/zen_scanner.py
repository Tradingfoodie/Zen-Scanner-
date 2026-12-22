#!/usr/bin/env python3
"""Zen Quant equity-options scanner. Research only; public Yahoo data may be delayed."""
from __future__ import annotations
import argparse, csv, json, math, time
from datetime import datetime, timezone, date
from pathlib import Path
import pandas as pd
import yfinance as yf

DEFAULT_TICKERS = '''AAPL MSFT NVDA AMZN META GOOGL GOOG TSLA AMD AVGO INTC MU QCOM ARM PLTR SMCI DELL HPE ORCL CRM NOW SNOW NET DDOG CRWD PANW ZS MDB SHOP COIN HOOD SOFI PYPL SQ AFRM V MA JPM BAC C GS MS WFC SCHW AXP UNH LLY JNJ ABBV MRK PFE BMY TMO DHR ISRG HUM CVS CI ELV XLV WMT COST TGT HD LOW MCD SBUX CMG YUM KO PEP PG CL NKE LULU DIS NFLX ROKU UBER ABNB BKNG CAT DE BA GE RTX LMT NOC XOM CVX OXY SLB COP ENPH FSLR NEE FCX AA GOLD NEM GLD SPY QQQ XLF XLP XLY XLE XLK SMH IWM CRWV NBIS IREN CORZ WULF HIMS APP RBLX DUOL FIG AAOI'''.split()


def flatten_history(df, ticker):
    if df is None or df.empty: return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        if ticker in df.columns.get_level_values(-1): df = df.xs(ticker, axis=1, level=-1)
        elif ticker in df.columns.get_level_values(0): df = df.xs(ticker, axis=1, level=0)
        else: df.columns = df.columns.get_level_values(0)
    if 'Close' not in df: return pd.DataFrame()
    return df.dropna(subset=['Close']).copy()


def structure(df, lookback=20):
    """All levels exclude current candle to prevent look-ahead."""
    if len(df) < max(lookback+5, 35): return None
    prev = df.iloc[:-1]; recent = prev.iloc[-lookback:]
    close=float(df.Close.iloc[-1]); prior=float(prev.Close.iloc[-1])
    sup=float(recent.Low.min()); res=float(recent.High.max())
    atr_series = (df.High-df.Low).combine((df.High-df.Close.shift()).abs(), max).combine((df.Low-df.Close.shift()).abs(), max)
    atr=float(atr_series.iloc[-15:-1].mean())
    if not math.isfinite(atr) or atr<=0: return None
    volavg=float(prev.Volume.tail(20).mean()); volume=float(df.Volume.iloc[-1]); rv=volume/volavg if volavg>0 else 0
    ema20=float(df.Close.ewm(span=20,adjust=False).mean().iloc[-1]); ema50=float(df.Close.ewm(span=50,adjust=False).mean().iloc[-1])
    # Developing setup: within 0.75 ATR of a prior major level (not yet a breakout)
    bullish_break=close>res+0.05*atr and prior<=res and close>ema20
    bearish_break=close<sup-0.05*atr and prior>=sup and close<ema20
    near_up=abs(close-res)<=0.75*atr and close<=res and close>ema20
    near_down=abs(close-sup)<=0.75*atr and close>=sup and close<ema20
    # reject at a level with wick, close directional
    rejection_up=float(df.High.iloc[-1])>=res-0.1*atr and close<res-0.35*atr and close<prior
    rejection_down=float(df.Low.iloc[-1])<=sup+0.1*atr and close>sup+0.35*atr and close>prior
    candidates=[]
    for side,kind,confirmed,level in [('CALL','BREAKOUT',bullish_break,res),('PUT','BREAKDOWN',bearish_break,sup),('CALL','NEAR_RESISTANCE',near_up,res),('PUT','NEAR_SUPPORT',near_down,sup),('PUT','RESISTANCE_REJECTION',rejection_up,res),('CALL','SUPPORT_BOUNCE',rejection_down,sup)]:
        if not confirmed: continue
        status='STRUCTURE_TRIGGER' if kind in ('BREAKOUT','BREAKDOWN','RESISTANCE_REJECTION','SUPPORT_BOUNCE') else 'WATCH'
        trend=(ema20>ema50 if side=='CALL' else ema20<ema50)
        score=round(40+min(rv,3)*10+(15 if trend else 0)+(15 if status=='STRUCTURE_TRIGGER' else 0)+min(abs(close-level)/atr,1)*5)
        stop=(level-0.4*atr if side=='CALL' else level+0.4*atr) if kind in ('BREAKOUT','BREAKDOWN') else (sup-0.25*atr if side=='CALL' else res+0.25*atr)
        # Target is previous 60-day high/low; if already passed fallback 2ATR projection.
        past60=prev.iloc[-60:]
        target=float(past60.High.max()) if side=='CALL' else float(past60.Low.min())
        if (side=='CALL' and target<=close) or (side=='PUT' and target>=close): target=close+(2*atr if side=='CALL' else -2*atr)
        risk=abs(close-stop); reward=abs(target-close); rr=reward/risk if risk>0 else 0
        candidates.append({'direction':side,'setup':kind,'status':status,'score':min(100,score),'close':round(close,2),'level':round(level,2),'stop_idea':round(stop,2),'target_idea':round(target,2),'rr_estimate':round(rr,2),'atr':round(atr,2),'relative_volume':round(rv,2),'ema20':round(ema20,2),'ema50':round(ema50,2)})
    return candidates


def options_for(ticker, side, spot, min_dte, max_dte, min_oi, min_volume, max_spread):
    """Filtered, indicative snapshots. If bid/ask absent, return no tradable contract."""
    out=[]; t=yf.Ticker(ticker)
    try: expirations=t.options
    except Exception: return []
    for exp in expirations:
        dte=(date.fromisoformat(exp)-datetime.now(timezone.utc).date()).days
        if dte<min_dte or dte>max_dte: continue
        try: chain=t.option_chain(exp); data=chain.calls if side=='CALL' else chain.puts
        except Exception: continue
        for _, r in data.iterrows():
            try:
                strike=float(r.strike); bid=float(r.bid); ask=float(r.ask)
                oi=int(r.openInterest) if pd.notna(r.openInterest) else 0
                volume=int(r.volume) if pd.notna(r.volume) else 0
                if not (bid>0 and ask>=bid and oi>=min_oi and volume>=min_volume): continue
                spread=(ask-bid)/((ask+bid)/2)
                if spread>max_spread: continue
                # near money or slightly OTM, ≤8% away
                if abs(strike/spot-1)>0.08: continue
                out.append({'expiry':exp,'dte':dte,'strike':strike,'bid':round(bid,2),'ask':round(ask,2),'spread_pct':round(spread*100,1),'open_interest':oi,'option_volume':volume})
            except (TypeError,ValueError,ZeroDivisionError): continue
    return sorted(out,key=lambda r:(abs(r['strike']/spot-1),r['spread_pct'],-r['open_interest']))[:3]


def fetch(ticker):
    t=yf.Ticker(ticker)
    daily=flatten_history(t.history(period='6mo',interval='1d',auto_adjust=True),ticker)
    # Hourly is supplemental only: does not independently confirm intraday 15m/5m setups
    hourly=flatten_history(t.history(period='1mo',interval='1h',auto_adjust=True),ticker)
    return daily,hourly


def run(args):
    tickers=list(dict.fromkeys((Path(args.tickers).read_text().replace(',',' ').split() if args.tickers else DEFAULT_TICKERS)))
    if args.limit: tickers=tickers[:args.limit]
    results=[]; errors=[]; now=datetime.now(timezone.utc).isoformat()
    for i,ticker in enumerate(tickers,1):
        try:
            daily,hourly=fetch(ticker)
            d=structure(daily, args.lookback)
            if not d: continue
            # Hourly trend confirmation is a supplemental signal, not requirement.
            h=structure(hourly, min(args.lookback,15)) if len(hourly)>=35 else None
            for c in d:
                c.update({'ticker':ticker,'scan_utc':now,'timeframe':'DAILY','hourly_same_side':bool(h and any(x['direction']==c['direction'] for x in h)),'catalyst':'NOT_CHECKED','notes':'Research alert, not verified entry or recommendation'})
                results.append(c)
        except Exception as e: errors.append({'ticker':ticker,'error':str(e)[:200]})
        if args.delay: time.sleep(args.delay)
    results.sort(key=lambda r:(r['status']!='STRUCTURE_TRIGGER',-r['score'],-r['rr_estimate']))
    if args.options:
        for c in results[:args.max_option_lookups]:
            try:c['option_candidates']=options_for(c['ticker'],c['direction'],c['close'],args.min_dte,args.max_dte,args.min_oi,args.min_option_volume,args.max_spread)
            except Exception as e: c['option_candidates']=[];errors.append({'ticker':c['ticker'],'error':f'options: {e}'})
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S')
    (output/f'scan_{stamp}.json').write_text(json.dumps({'run_utc':now,'market_data':'Yahoo Finance; may be delayed; daily close confirmation only','results':results,'errors':errors},indent=2))
    with (output/f'scan_{stamp}.csv').open('w',newline='') as f:
        fields=['ticker','direction','setup','status','score','close','level','stop_idea','target_idea','rr_estimate','relative_volume','hourly_same_side','catalyst','option_candidates','scan_utc']
        w=csv.DictWriter(f,fields);w.writeheader()
        for r in results:w.writerow({k:json.dumps(r[k]) if k=='option_candidates' and k in r else r.get(k,'') for k in fields})
    print(f'Scanned {len(tickers)} tickers, {len(results)} alerts, {len(errors)} errors. Output: {output}/scan_{stamp}.csv')
    for x in results[:20]:print(f"{x['ticker']:6} {x['direction']:4} {x['setup']:22} {x['status']:16} score={x['score']:3} close={x['close']:>8} level={x['level']:>8} RR~{x['rr_estimate']}")
    if errors:print('Data failures are listed in the JSON; no results does not imply no opportunities.')


def parse():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tickers',help='Text file with tickers, whitespace or comma separated; default broad ~100 ticker universe')
    p.add_argument('--limit',type=int,default=0,help='For quick tests, e.g. 10')
    p.add_argument('--lookback',type=int,default=20)
    p.add_argument('--output',default='results')
    p.add_argument('--options',action='store_true',help='Request indicative option chain for top alerts; slower and often missing')
    p.add_argument('--max-option-lookups',type=int,default=15)
    p.add_argument('--min-dte',type=int,default=7)
    p.add_argument('--max-dte',type=int,default=45)
    p.add_argument('--min-oi',type=int,default=100)
    p.add_argument('--min-option-volume',type=int,default=10)
    p.add_argument('--max-spread',type=float,default=0.20)
    p.add_argument('--delay',type=float,default=0.0)
    return p.parse_args()
if __name__=='__main__':run(parse())
