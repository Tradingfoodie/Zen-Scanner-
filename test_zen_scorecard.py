import unittest, json
from datetime import datetime,timedelta,timezone
from pathlib import Path
import pandas as pd
from zen_scorecard import Quote, simulate, episode_key, unique_episodes, summarize_outcomes, legacy_cards
from zen_site import review_html

T=datetime(2026,12,22,15,0,tzinfo=timezone.utc)
C="XYZ261224C00100000"
def q(t,bid,ask=None,source="fixture",contract=C,size=5):
    return Quote(t,contract,source,bid,bid+.01 if ask is None else ask,size,size)
def replay(bids,**kw):
    times=[T+timedelta(minutes=i+1) for i in range(len(bids))]
    opts=dict(cutoff=times[-1],expiry=T+timedelta(days=1),source_attested=True,entry_signal_time=T)
    opts.update(kw)
    return simulate(q(T,.95,1),[q(t,b) for t,b in zip(times,bids) if b is not None],times,**opts)
class TestScorecard(unittest.TestCase):
    def test_target_then_stop(self):
        v=replay([2.1,.3]); self.assertEqual(v.status,"TARGET");self.assertAlmostEqual(v.pnl,110)
    def test_gap_stop_first(self):
        v=replay([.3,3]);self.assertEqual(v.status,"STOP");self.assertAlmostEqual(v.pnl,-70)
    def test_same_day(self): self.assertEqual(replay([.49]).status,"STOP")
    def test_missing_before_target(self): self.assertEqual(replay([None,2.5]).status,"UNKNOWN")
    def test_missing_after_exit(self): self.assertEqual(replay([2.1,None]).status,"TARGET")
    def test_unattested(self): self.assertEqual(replay([2.1],source_attested=False).status,"UNKNOWN")
    def test_old_signal(self): self.assertEqual(replay([2.1],entry_signal_time=T-timedelta(minutes=2)).status,"UNKNOWN")
    def test_no_bid(self): self.assertEqual(replay([0]).status,"UNKNOWN")
    def test_open(self): self.assertEqual(replay([1.2]).status,"OPEN")
    def test_expiry_exit(self):
        v=replay([.8],expiry=T+timedelta(minutes=1));self.assertEqual(v.status,"EXPIRY_EXIT");self.assertAlmostEqual(v.pnl,-20)
    def test_expiry_missing(self): self.assertEqual(replay([None],expiry=T+timedelta(minutes=1)).status,"UNKNOWN")
    def test_ask_budget(self): self.assertEqual(replay([2.1],max_premium=.99).status,"UNKNOWN")
    def test_spread(self): self.assertEqual(replay([2.1],max_spread=.01).status,"UNKNOWN")
    def test_cross_source(self):
        t=T+timedelta(minutes=1);v=simulate(q(T,.95,1),[q(t,2.2,source="other")],[t],cutoff=t,expiry=t,source_attested=True,entry_signal_time=T);self.assertEqual(v.status,"UNKNOWN")
    def test_conflicting_quote(self):
        t=T+timedelta(minutes=1);v=simulate(q(T,.95,1),[q(t,2.2),q(t,.3)],[t],cutoff=t,expiry=t,source_attested=True,entry_signal_time=T);self.assertEqual(v.status,"UNKNOWN")
    def test_missing_boundary(self):
        t=T+timedelta(minutes=1);v=simulate(q(T,.95,1),[q(t,2.2)],[t],cutoff=t+timedelta(minutes=1),expiry=t+timedelta(days=1),source_attested=True,entry_signal_time=T);self.assertEqual(v.status,"UNKNOWN")
    def test_exit_size(self):
        t=T+timedelta(minutes=1);v=simulate(q(T,.95,1),[q(t,2.2,size=0)],[t],cutoff=t,expiry=t,source_attested=True,entry_signal_time=T);self.assertEqual(v.status,"UNKNOWN")
    def test_episode(self):
        r=dict(version="v33",style="swing",contract=C,signal_id="box-1")
        self.assertEqual(len(unique_episodes([r,r.copy()])),1)
        with self.assertRaises(ValueError): unique_episodes([r,dict(r,price=100)])
        self.assertNotEqual(episode_key("v33","swing",C,"box-1"),episode_key("v33","swing",C,"box-2"))
    def test_unknown_not_loss(self):
        x=summarize_outcomes(iter([replay([None]),replay([2.1]),replay([1.2])]))
        self.assertEqual((x["unknown"],x["targets"],x["open"],x["target_rate"]),(1,1,1,1.0))
    def test_legacy(self):
        df=pd.DataFrame([
          dict(style="swing",ver="v33",grade="WIN",gest=True,final_ret=2,peak_ret=2,expired=True),
          dict(style="swing",ver="v32",grade="EXPIRED",gest=False,final_ret=.1,peak_ret=.2,expired=True),
          dict(style="swing",ver="v33",grade="open",gest=False,final_ret=.2,peak_ret=.2,expired=False),
          dict(style="lotto",ver="v33",grade="open",gest=False,final_ret=.2,peak_ret=.2,expired=False)])
        cards,cohorts=legacy_cards(df)
        a,b=cards;self.assertEqual((a["wins"],a["other"],a["open"],a["estimated"]),(1,1,1,1))
        self.assertAlmostEqual(a["dollars"],110)
        self.assertEqual((b["n"],b["open"],b["rate"],b["dollars"]),(0,1,None,None))
        self.assertEqual(len(cohorts),3)
        html=review_html(dict(cards=cards,cohorts=cohorts,model="legacy_estimate"))
        self.assertIn("1 other resolved",html);self.assertIn("1 open",html);self.assertIn("v33",html)
        self.assertIn("Not actual brokerage returns",html)
    def test_legacy_snapshot(self):
        rv=dict(cards=[dict(style="lottery",wins=66,losses=118,n=184,rate=.36,dollars=-4484,open=0,lotto=True)])
        self.assertIn("unknown open",review_html(rv))
    def test_scanner_quote_provenance_fixture(self):
        import sys,types,importlib
        from unittest.mock import patch
        row=dict(strike=100,bid=.95,ask=1.0,volume=100,openInterest=100,impliedVolatility=.3,contractSymbol="XYZ")
        class Fake:
            def option_chain(self,exp):
                return types.SimpleNamespace(calls=pd.DataFrame([row]),puts=pd.DataFrame([row]))
        with patch.dict(sys.modules,{"yfinance":types.ModuleType("yfinance")}):
            z=importlib.import_module("zen_scanner")
            opts=z.option_rows(Fake(),100,T.date(),["2027-01-15"],.12)
            signals=dict(price=100,atr=1,trend_swing=1,trend_short=1,rel_vol=1,ret20=.05,ret5=.01,squeeze_pct=.2,hv20=.3,beta=1)
            p=z.score_side("call",opts[opts.side=="call"],signals,None,"swing",today=T.date())
        self.assertEqual((p["bid"],p["ask"],p["quote_source"],p["score"]),(.95,1.0,"yahoo_unattested",56.9))
        self.assertTrue(p["quote_observed_at"].endswith("+00:00"))
if __name__=="__main__": unittest.main()
