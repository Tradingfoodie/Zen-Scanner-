import copy,unittest
from datetime import datetime,timedelta,timezone
from target_first import route_target_first
T=datetime(2026,12,21,20,30,tzinfo=timezone.utc)
def ts(minutes):return (T+timedelta(minutes=minutes)).isoformat()

def fixture(side=1):
    stop=98 if side==1 else 102; target=110 if side==1 else 90
    space=dict(passes=True,reason="clean_next_box",target=target,target_zone="H:10:20",rr=5.)
    c=dict(direction="CALL" if side==1 else "PUT",source=dict(kind="HORIZONTAL",validated=True,top_touches=[1,4],bottom_touches=[2,6]),midpoint_pass=True,status="APPROACHING_LOWER_CONFIRMATION",break_time=ts(-30),entry_reference=100.,structural_stop=stop,space=space)
    h=dict(chart_pass=True,spot=100.,stop=stop,space=copy.deepcopy(space),break_gear_close=ts(-30),confirm_15m_close=ts(-15),retest_5m_start=ts(-10),confirmation_5m_close=ts(-5),frozen_confirmation={"chart_pass":True})
    return c,h
class Guard(unittest.TestCase):
    def invoke(self,c,h,news=True,now=T):
        self.calls=0
        def provider(*args):
            self.calls+=1
            return {"status":"unattested_fixture","matches":[{"fake":"test only"}]}
        return route_target_first(c,h,"2026-12-21",T,T+timedelta(minutes=30),now,provider,news)
    def blocked(self,c,h,**kwargs):
        result=self.invoke(c,h,**kwargs)
        self.assertFalse(result["provider_called"]);self.assertEqual(self.calls,0);self.assertEqual(result["matches"],[])
        return result
    def test_valid_call(self):
        c,h=fixture();r=self.invoke(c,h);self.assertEqual(self.calls,1);self.assertTrue(r["target_gate_pass"]);self.assertEqual(r["matches"],[])
    def test_valid_put(self):
        c,h=fixture(-1);r=self.invoke(c,h);self.assertEqual(self.calls,1);self.assertEqual(r["matches"],[])
    def test_missing_target(self):
        c,h=fixture();c["space"]["target"]=None;self.blocked(c,h)
    def test_missing_zone(self):
        c,h=fixture(); del c["space"]["target_zone"];self.blocked(c,h)
    def test_obstruction(self):
        c,h=fixture();c["space"]["obstruction"]=105;self.blocked(c,h)
    def test_low_initial_rr(self):
        c,h=fixture();c["space"]["target"]=102; c["space"]["rr"]=1.;self.blocked(c,h)
    def test_wrong_side(self):
        c,h=fixture();h["stop"]=101;self.blocked(c,h)
    def test_late_price(self):
        c,h=fixture();h["spot"]=108.;h["space"]["rr"]=.2;self.blocked(c,h)
    def test_forged_rr(self):
        c,h=fixture();h["space"]["rr"]=99;self.blocked(c,h)
    def test_adjacent_contacts(self):
        c,h=fixture();c["source"]["top_touches"]=[1,2];self.blocked(c,h)
    def test_channel_needs_three(self):
        c,h=fixture();c["source"]["kind"]="PARALLEL_CHANNEL";self.blocked(c,h)
    def test_valid_channel(self):
        c,h=fixture();c["source"].update(kind="PARALLEL_CHANNEL",top_touches=[1,4,7],bottom_touches=[2,5,8]);self.assertTrue(self.invoke(c,h)["provider_called"])
    def test_no_break(self):
        c,h=fixture();c["break_time"]=None;self.blocked(c,h)
    def test_no_midpoint(self):
        c,h=fixture();c["midpoint_pass"]=False;self.blocked(c,h)
    def test_no_retest(self):
        c,h=fixture();h["chart_pass"]=False;self.blocked(c,h)
    def test_future_confirmation(self):
        c,h=fixture();h["confirmation_5m_close"]=ts(1);self.blocked(c,h)
    def test_earlier_retest(self):
        c,h=fixture();h["retest_5m_start"]=ts(-20);self.blocked(c,h)
    def test_missing_context(self):
        c,h=fixture();h["frozen_confirmation"]={};self.blocked(c,h)
    def test_changed_target(self):
        c,h=fixture();h["space"].update(target=112.,rr=6.);self.blocked(c,h)
    def test_news_missing(self):
        c,h=fixture();self.blocked(c,h,news=False)
    def test_stale(self):
        c,h=fixture();self.blocked(c,h,now=T+timedelta(minutes=11))
    def test_nan(self):
        c,h=fixture();h["spot"]=float("nan");self.blocked(c,h)
    def test_exact_2r(self):
        c,h=fixture();c["space"].update(target=104.,rr=2.);h["space"]=copy.deepcopy(c["space"]);self.assertTrue(self.invoke(c,h)["provider_called"])
if __name__=="__main__":unittest.main()
