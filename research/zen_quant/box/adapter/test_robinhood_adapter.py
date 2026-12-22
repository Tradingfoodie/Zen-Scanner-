import unittest,copy,json
from datetime import date,timedelta
from pathlib import Path
from robinhood_adapter import evaluate,inspect_capture,timestamp
CAP=Path(__file__).resolve().parents[1]/'robinhood_smoke'
class TestAdapter(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.session=date(2026,12,21)
  cls.spot=12.49
  cls.c=json.loads((CAP/'chains.json').read_text())['chains'][0]
  cls.insts={i['id']:i for p in CAP.glob('instruments_*.json') for i in json.loads(p.read_text())['response']['instruments']}
  cls.batches=[json.loads(p.read_text()) for p in CAP.glob('quotes_*.json')]
  r=inspect_capture(CAP,'F','CALL',cls.spot,cls.session)
  good=next(x for x in r['results'] if x['passes_numeric_fresh_metadata'])
  cls.i=cls.insts[good['instrument_id']]
  cls.q=next(y['quote'] for b in cls.batches for y in b['response']['results'] if y['quote']['instrument_id']==cls.i['id'])
  cls.now=timestamp(good['checked_at'])
 def run_gate(self,q=None,i=None,now=None,c=None):
  return evaluate(i or self.i,q or self.q,self.spot,self.session,now or self.now,c or self.c)
 def change(self,k,v):
  return self.run_gate(q={**self.q,k:v})
 def test_complete_actual_capture(self):
  r=inspect_capture(CAP,'F','CALL',self.spot,self.session)
  self.assertEqual((r['listed_contracts'],r['quotes_returned'],r['numeric_fresh_metadata_passes']),(132,25,20))
  self.assertTrue(r['chain_complete']);self.assertEqual(r['all_contract_gates_passes'],0)
 def test_baseline_numeric_pass_but_no_official_attestation(self):
  r=self.run_gate()
  self.assertTrue(r['passes_numeric_fresh_metadata']);self.assertFalse(r['passes_all_contract_gates']);self.assertFalse(r['live_entry'])
 def test_stale_and_future_rejected(self):
  for now in (timestamp(self.q['updated_at'])+timedelta(minutes=2,seconds=1),timestamp(self.q['updated_at'])-timedelta(seconds=1)):
   self.assertFalse(self.run_gate(now=now)['checks']['fresh_at_capture'])
 def test_price_volume_spread_missing(self):
  for k,v,check in [('ask_price','1.51','ask'),('volume',19,'volume'),('bid_price','0.01','spread'),('delta',None,'delta_iv'),('implied_volatility',None,'delta_iv')]:
   self.assertFalse(self.change(k,v)['checks'][check],k)
 def test_invalid_contract_metadata(self):
  for k,v in [('state','inactive'),('tradability','untradable'),('trade_value_multiplier','10')]:
   self.assertFalse(self.run_gate(i={**self.i,k:v})['checks']['standard_active_tradable'])
 def test_uuid_mismatch(self):
  with self.assertRaises(ValueError):self.change('instrument_id','fake')
 def test_bad_timestamp(self):
  self.assertFalse(self.change('updated_at','bad')['checks']['fresh_at_capture'])
 def test_strike_dte(self):
  self.assertFalse(self.run_gate(i={**self.i,'strike_price':'100.0000'})['checks']['strike'])
  self.assertFalse(self.run_gate(i={**self.i,'expiration_date':'2026-12-24'})['checks']['dte'])
if __name__=='__main__':unittest.main()
