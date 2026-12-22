"""Read-only Robinhood connector capture adapter; frozen replay.contract_gate is unchanged.
The connector reports quote refresh time but does not identify an OPRA/NBBO
feed per quote. Do not certify an executable quote based on inferred provenance.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import math, json
from replay import contract_gate

def number(v):
    if isinstance(v,bool) or v is None: return None
    try:
        n=float(v)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError): return None

def timestamp(v):
    try:
        t=datetime.fromisoformat(v.replace("Z","+00:00"))
        return t if t.tzinfo is not None else None
    except (AttributeError, ValueError, TypeError): return None

def option_symbol(i):
    exp=date.fromisoformat(i['expiration_date'])
    strike=Decimal(i['strike_price'])*1000
    if not strike.is_finite() or strike!=strike.to_integral_value() or not 0<strike<=99999999:
        raise ValueError("non-standard strike encoding")
    if i['type'] not in ('call','put'):raise ValueError("unknown side")
    return i['chain_symbol']+exp.strftime('%y%m%d')+i['type'][0].upper()+f'{int(strike):08d}'

def evaluate(i,q,spot,session,checked_at,chain=None):
    """Return diagnostics, never a trade. Quote source remains unverified.
    checked_at is the actual capture receipt time for forensic replay; an
    operational run must additionally check current clock and cutoff.
    """
    if i.get('id')!=q.get('instrument_id'):raise ValueError('UUID mismatch')
    if not math.isfinite(spot) or spot<=0:raise ValueError('invalid underlying price')
    o=contract_gate({'symbol':option_symbol(i),'latestQuote':{'bp':number(q.get('bid_price')),'ap':number(q.get('ask_price')),'t':q.get('updated_at')},'greeks':{'delta':number(q.get('delta'))},'impliedVolatility':number(q.get('implied_volatility'))},spot,session,number(q.get('volume')))
    qt=timestamp(o['quote_time'])
    fresh=qt is not None and timedelta(0)<=checked_at-qt<=timedelta(minutes=2)
    metadata=(i.get('state')=='active' and i.get('tradability')=='tradable' and i.get('underlying_type')=='equity' and number(i.get('trade_value_multiplier'))==100 and chain is not None and chain.get('id')==i.get('chain_id') and chain.get('symbol')==i.get('chain_symbol') and chain.get('can_open_position') is True and number(chain.get('trade_value_multiplier'))==100 and chain.get('cash_component') is None and i['expiration_date'] in (chain.get('expiration_dates') or []))
    # The connector contract documents real-time quotes. No per-quote venue,
    # exchange timestamp, feed, or explicit NBBO provenance is returned.
    # This baseline demands verified official executable feed; fail closed.
    checks=dict(o['checks'],fresh_at_capture=fresh,standard_active_tradable=metadata,official_executable_feed=False)
    passed=all(checks.values())
    return o|{'provider':'Robinhood','instrument_id':i['id'],'checked_at':checked_at.isoformat(),'checks':checks,'passes_numeric_snapshot_gates':o['passes_numeric_snapshot_gates'],'passes_numeric_fresh_metadata':o['passes_numeric_snapshot_gates'] and fresh and metadata,'official_feed_status':'connector_real_time_quote_refresh_no_feed_attestation','full_premium_risk':o['cost_standard_contract'] if metadata else None,'passes_all_contract_gates':passed,'live_entry':False}

def inspect_capture(folder,ticker,direction,spot,session):
    """Inspect every in-range instrument and validate complete quote batches.
    Files: chains.json, instruments_*.json, quotes_*.json. Quotes are raw
    dedicated quote responses, never last/mark or contract-list approximations.
    """
    folder=Path(folder)
    load=lambda p:json.loads(p.read_text())
    chains={c['id']:c for c in load(folder/'chains.json')['chains'] if c['symbol']==ticker}
    expected={(cid,e) for cid,c in chains.items() for e in c['expiration_dates'] if 14<=(date.fromisoformat(e)-session).days<=45}
    actual=set(); instruments={}; page_trails={}
    for p in sorted(folder.glob('instruments_*.json'),key=lambda p:int(p.stem.split('_')[-1])):
        z=load(p); a=z['request']; r=z['response']; ex=a['expiration_dates']
        if a['type']!=direction.lower():raise ValueError('wrong side in instrument listing')
        key=(a['chain_id'],ex); actual.add(key)
        if a.get('cursor')!=page_trails.get(key):raise ValueError('pagination discontinuity')
        page_trails[key]=r.get('next') or None
        for i in r['instruments']:
            if i['chain_id']!=a['chain_id'] or i['expiration_date']!=ex or i['chain_symbol']!=ticker or i['type']!=direction.lower():raise ValueError('wrong contract metadata')
            if i['id'] in instruments:raise ValueError('duplicate instrument')
            instruments[i['id']]=i
    complete=actual==expected and all(v is None for v in page_trails.values()) and bool(chains)
    near={k:i for k,i in instruments.items() if abs(float(i['strike_price'])/spot-1)<=.12}
    seen=set(); results=[]; requested=set()
    for p in sorted(folder.glob('quotes_*.json')):
        b=load(p); check=timestamp(b['received_utc']); ids=set(b['requested'])
        if check is None or requested&ids or not ids<=near.keys():raise ValueError('invalid quote batch')
        requested |=ids
        for item in b['response']['results']:
            q=item.get('quote')
            if not q:continue
            k=q['instrument_id']
            if k not in ids or k in seen:raise ValueError('unexpected quote UUID')
            seen.add(k);results.append(evaluate(near[k],q,spot,session,check,chains[near[k]['chain_id']]))
    complete=bool(complete and requested==near.keys() and seen==near.keys())
    results.sort(key=lambda x:(abs(x['strike']/spot-1),x['spread_pct'] if x['spread_pct'] is not None else float('inf'),-(x['volume'] or 0)))
    return {'ticker':ticker,'direction':direction,'spot':spot,'session':str(session),'chain_complete':complete,'expirations':sorted({e for _,e in expected}),'listed_contracts':len(instruments),'near_money_contracts':len(near),'quotes_returned':len(seen),'numeric_fresh_metadata_passes':sum(r['passes_numeric_fresh_metadata'] for r in results),'all_contract_gates_passes':sum(r['passes_all_contract_gates'] for r in results),'results':results,'matches':[],'status':'official_feed_unverified' if complete else 'incomplete_connector_capture'}
