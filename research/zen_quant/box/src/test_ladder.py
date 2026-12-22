import unittest
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
import numpy as np,pandas as pd
from ladder import Rules,Zone,distinct_touches,fit_horizontal,fit_channel,replay,target_space
from gears import completed_gears,confirmation
from history import merge_daily
from finalize import route_contract

def bars(o,c,high=None,low=None,start="2026-01-01",freq="D"):
    o=np.asarray(o,dtype=float);c=np.asarray(c,dtype=float)
    hi=np.maximum(o,c)+.2 if high is None else high;lo=np.minimum(o,c)-.2 if low is None else low
    t=pd.date_range(start,periods=len(o),freq=freq,tz="UTC")
    return pd.DataFrame({"t":[x.strftime("%Y-%m-%dT%H:%M:%SZ") for x in t],"Open":o,"High":hi,"Low":lo,"Close":c,"Volume":[100]*len(o)})
def range_bars(n=65,breakout=False):
    # Adjacent and separate contacts deliberately coexist.
    o=np.array([11.5 if i%4==0 else (10 if i%4==2 else 10.8) for i in range(n)])
    c=np.array([12 if i%4==0 else (10.2 if i%4==2 else 11.1) for i in range(n)])
    if breakout:o[-1]=11.8;c[-1]=13.2
    return bars(o,c)
def zone(id,lo,hi,formed,status="BROKEN_UP"):
    return Zone(id,"HORIZONTAL",0,formed,formed,hi,lo,0,1,[0,4],[2,6],True,status)

class Geometry(unittest.TestCase):
    def test_touch_runs(self):self.assertEqual(distinct_touches([1,2,3,5,9,10]),[1,5,9])
    def test_adjacent_one_boundary_fails(self):
        hi=np.array([12,12,11,11,11,11,11,11,11,11],float);lo=np.array([10,10.8,10.8,10.8,10,10.8,10.8,10.8,10,10.8])
        self.assertIsNone(fit_horizontal(hi,lo,0,9,1,Rules()))
    def test_two_distinct_both(self):
        hi=np.array([12,11,11,12,11,11,12,11,11,11],float);lo=np.array([10.8,10,10.8,10.8,10,10.8,10.8,10,10.8,10.8])
        z=fit_horizontal(hi,lo,0,9,1,Rules())
        self.assertIsNotNone(z);self.assertGreaterEqual(len(z.top_touches),2);self.assertEqual(z.midpoint(10),11)
    def test_body_only_wick_does_not_change_geometry(self):
        f=range_bars(35);q=f.copy();q.loc[15,"High"]=50
        # Wicks affect ATR, but the tested body boundaries themselves do not use wick values.
        z=replay(f)["zones"][0];hi=np.maximum(q.Open,q.Close).to_numpy()[z.start:z.formed+1];lo=np.minimum(q.Open,q.Close).to_numpy()[z.start:z.formed+1]
        x=fit_horizontal(hi,lo,z.start,z.formed,z.atr,Rules());self.assertEqual((z.top0,z.bottom0),(x.top0,x.bottom0))
    def test_persistence_and_prefix(self):
        a=replay(range_bars(24));b=replay(range_bars(65))
        self.assertIsNotNone(a["active"]);self.assertIsNotNone(b["active"])
        self.assertEqual((a["active"].id,a["active"].top0,a["active"].bottom0),(b["active"].id,b["active"].top0,b["active"].bottom0))
        self.assertGreater(b["active"].end-b["active"].start,40)
    def test_close_break_old_boundary(self):
        r=replay(range_bars(30,True));self.assertEqual(r["last_break"]["state"],"FLIPPED_AWAIT_RETEST")
        self.assertEqual(r["last_break"]["side"],1);self.assertEqual(r["last_break"]["boundary"],12)
    def test_wick_only_break_does_not_flip(self):
        f=range_bars(35);f.loc[34,"High"]=30
        r=replay(f);self.assertIsNone(r["last_break"]);self.assertIsNotNone(r["active"])
    def test_bearish_flip(self):
        f=range_bars(35);f.loc[34,["Open","Close","High","Low"]]=[10.2,9,10.4,8.9]
        r=replay(f);self.assertEqual(r["last_break"]["side"],-1);self.assertEqual(r["last_break"]["boundary"],10)
    def test_channel_validated(self):
        x=np.arange(28);osc=3*np.cos((x-3)*2*np.pi/6)
        hi=100+.8*x+osc+.2;lo=100+.8*x+osc-.2
        z=fit_channel(hi,lo,0,27,1,Rules())
        self.assertIsNotNone(z);self.assertTrue(z.validated);self.assertAlmostEqual(z.slope,.8)
        self.assertGreaterEqual(len(z.top_touches),3);self.assertGreaterEqual(len(z.bottom_touches),3)
    def test_channel_two_pivots_provisional(self):
        x=np.arange(16);osc=3*np.cos((x-3)*2*np.pi/6)
        z=fit_channel(100+.8*x+osc+.2,100+.8*x+osc-.2,0,15,1,Rules())
        self.assertIsNotNone(z);self.assertFalse(z.validated)
    def test_parallel_violation_rejected(self):
        x=np.arange(28);osc=3*np.cos((x-3)*2*np.pi/6)
        hi=100+.8*x+osc+.2;lo=100+.8*x+osc-.2;hi[-1]+=10
        self.assertIsNone(fit_channel(hi,lo,0,27,1,Rules()))
    def test_nested_child_and_parent_persistence(self):
        f=range_bars(25)
        x=bars([10.75 if i%4 else 11.3 for i in range(16)],[10.9 if i%4 else 11.4 for i in range(16)],start="2026-01-26")
        r=replay(pd.concat([f,x],ignore_index=True))
        self.assertTrue(any(e.get("parent") for e in r["events"]))
        self.assertGreaterEqual(len(r["zones"]),2)
        self.assertTrue(all(z.status=="ACTIVE" for z in r["zones"]))

class PriceSpace(unittest.TestCase):
    def setUp(self):
        self.src=zone("new",9,10,20,"ACTIVE")
        self.old=zone("old",14,16,10)
        self.df=bars(np.linspace(7,10,25),np.linspace(7.1,10.1,25))
    def test_next_front_edge_not_measured_move(self):
        r=target_space([self.src,self.old],self.src,self.df,1,10.5,9.5)
        self.assertTrue(r["passes"]);self.assertEqual(r["target"],14);self.assertEqual(r["rr"],3.5)
    def test_two_r_hard_minimum(self):
        r=target_space([self.src,self.old],self.src,self.df,1,10.5,8.5)
        self.assertFalse(r["passes"]);self.assertEqual(r["reason"],"below_2R")
    def test_no_target_fails(self):self.assertEqual(target_space([self.src],self.src,self.df,1,10.5,9.5)["reason"],"next_verified_box_missing")
    def test_intervening_pivot_blocks(self):
        f=self.df.copy();f.loc[10,"High"]=12
        r=target_space([self.src,self.old],self.src,f,1,10.5,9.5)
        self.assertFalse(r["passes"]);self.assertEqual(r["obstruction"],12)
    def test_put_targets_upper_front_edge(self):
        old=zone("below",4,6,10);f=bars(np.linspace(9,10,25),np.linspace(9,10,25))
        r=target_space([old,self.src],self.src,f,-1,8.8,9.3)
        self.assertTrue(r["passes"]);self.assertEqual(r["target"],6)
    def test_active_parent_not_false_prior_box(self):
        par=zone("parent",8,18,5,"ACTIVE")
        self.assertTrue(target_space([par,self.old,self.src],self.src,self.df,1,10.5,9.5)["passes"])
    def test_parent_boundary_before_target_blocks(self):
        par=zone("parent",8,12,5,"ACTIVE")
        self.assertEqual(target_space([par,self.old,self.src],self.src,self.df,1,10.5,9.5)["reason"],"intervening_parent_boundary")

class GearsAndOptions(unittest.TestCase):
    def test_regular_4h_not_fake_8h(self):
        f=bars([10]*24,[11]*24,start="2026-12-21 14:30",freq="15min")
        g=completed_gears(f,"2026-12-21","2026-12-21T20:30:00Z")
        self.assertEqual(len(g["4H"]),1);self.assertEqual(g["8H"],[])
    def test_extended_exact_8h_and_gap(self):
        f=bars([10]*23,[11]*23,start="2026-12-21 09:00",freq="30min")
        g=completed_gears(f,"2026-12-21","2026-12-21T20:30:00Z",30,"extended")
        self.assertEqual(len(g["8H"]),1);self.assertEqual(len(g["4H"]),2)
        g=completed_gears(f.drop(index=3),"2026-12-21","2026-12-21T20:30:00Z",30,"extended")
        self.assertEqual(len(g["8H"]),0);self.assertEqual(len(g["4H"]),1)
    def test_uncompleted_gear_excluded(self):
        f=bars([10]*24,[11]*24,start="2026-12-21 14:30",freq="15min")
        self.assertEqual(completed_gears(f,"2026-12-21","2026-12-21T18:29:59Z")["4H"],[])
    def test_completed_retest_confirm(self):
        q=bars([10],[10.3],start="2026-12-21 18:15",freq="15min")
        f=bars([10.2,10.3],[10.2,10.7],high=[10.4,10.8],low=[9.95,10.25],start="2026-12-21 18:30",freq="5min")
        x=confirmation(None,1,10,1,"2026-12-21T18:30:00Z",f,q,10.7,lambda a,b:{"passes":True,"reason":"fixture"})
        self.assertTrue(x["chart_pass"]);self.assertEqual(x["trigger"],10.4)
        self.assertFalse(confirmation(None,1,10,1,"2026-12-21T18:30:00Z",f.iloc[:1],q,10.2,lambda a,b:{"passes":True,"reason":"fixture"})["chart_pass"])
    def test_after_confirmation_invalidation(self):
        q=bars([10],[10.3],start="2026-12-21 18:15",freq="15min")
        f=bars([10.2,10.3,10.1],[10.2,10.7,9.5],high=[10.4,10.8,10.2],low=[9.95,10.25,9.4],start="2026-12-21 18:30",freq="5min")
        self.assertFalse(confirmation(None,1,10,1,"2026-12-21T18:30:00Z",f,q,10.7,lambda a,b:{"passes":True,"reason":"fixture"})["chart_pass"])
    def test_no_options_before_chart_or_after_window(self):
        cut=datetime(2026,12,21,20,30,tzinfo=timezone.utc);close=cut+timedelta(minutes=30);called=[]
        def provider(*args):called.append(1);return {"status":"official_feed_unverified","matches":[{"fake":True}]}
        for chart,now,news in [({"chart_pass":False},cut,True),({"chart_pass":True},cut+timedelta(minutes=11),True),({"chart_pass":True},cut,False)]:
            self.assertFalse(route_contract({},chart,"2026-12-21",cut,close,now,provider,news)["matches"])
        self.assertEqual(called,[])
        x=route_contract({},{"chart_pass":True},"2026-12-21",cut,close,cut,provider,True)
        self.assertEqual(called,[1]);self.assertEqual(x["matches"],[])

class Persistence(unittest.TestCase):
    def test_append_and_overlapping_idempotence(self):
        old=range_bars(20);new=range_bars(25).iloc[10:];cal=[{"date":x[:10]} for x in range_bars(25).t]
        x=merge_daily(old,new,cal,"2026-01-26");self.assertEqual(len(x),25)
        y=merge_daily(x,new,cal,"2026-01-26");pd.testing.assert_frame_equal(x,y)
    def test_conflict_and_future_fail_closed(self):
        old=range_bars(20);new=range_bars(25).iloc[10:].copy();cal=[{"date":x[:10]} for x in range_bars(25).t]
        new.loc[10,"Volume"]=200
        with self.assertRaises(ValueError):merge_daily(old,new,cal,"2026-01-26")
        with self.assertRaises(ValueError):merge_daily(None,range_bars(25),cal,"2026-01-25")
if __name__=="__main__":unittest.main()
