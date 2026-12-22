"""Shadow contract boundary; no brokerage calls, no orders, no production writes."""
import math
from datetime import datetime
from finalize import route_contract as existing_route

MIN_R = 2.0

def number(x):
    return isinstance(x, (int,float)) and not isinstance(x,bool) and math.isfinite(x)

def space_gate(space, side, entry, stop):
    if not isinstance(space,dict) or space.get("passes") is not True:
        return "space_not_verified"
    target=space.get("target")
    if not space.get("target_zone") or space.get("obstruction") is not None:
        return "target_missing_or_obstructed"
    if not all(number(v) for v in (entry,stop,target)):
        return "invalid_price_geometry"
    risk=side*(entry-stop); reward=side*(target-entry)
    if risk<=0 or reward<=0:
        return "target_or_stop_wrong_side"
    rr=reward/risk
    if rr<MIN_R:
        return "below_2R_recomputed"
    if not number(space.get("rr")) or not math.isclose(rr,space["rr"],rel_tol=1e-8,abs_tol=1e-8):
        return "inconsistent_reward_risk"
    return None

def contacts(xs, minimum):
    return (isinstance(xs,list) and all(type(x) is int and x>=0 for x in xs)
            and len(xs)>=minimum and all(b-a>1 for a,b in zip(xs,xs[1:])))

def target_gate(candidate, chart, cutoff):
    side={"CALL":1,"PUT":-1}.get(candidate.get("direction"))
    if side is None: return "invalid_direction"
    source=candidate.get("source")
    if not isinstance(source,dict): return "source_missing"
    kind=source.get("kind")
    if kind not in ("HORIZONTAL","PARALLEL_CHANNEL"): return "unknown_geometry"
    minimum=2 if kind=="HORIZONTAL" else 3
    if source.get("validated") is not True or not all(contacts(source.get(k),minimum) for k in ("top_touches","bottom_touches")):
        return "unvalidated_box_or_channel"
    failure=space_gate(candidate.get("space"),side,candidate.get("entry_reference"),candidate.get("structural_stop"))
    if failure: return "pre_entry_"+failure
    if candidate.get("midpoint_pass") is not True: return "midpoint_unconfirmed"
    if candidate.get("status")!="APPROACHING_LOWER_CONFIRMATION" or not candidate.get("break_time"):
        return "completed_breakout_pending"
    if chart.get("chart_pass") is not True: return "retest_or_context_unconfirmed"
    # Independently reject incomplete or future confirmation evidence.
    try:
        b,q,r,c=(datetime.fromisoformat(chart[k]) for k in ("break_gear_close","confirm_15m_close","retest_5m_start","confirmation_5m_close"))
        candidate_break=datetime.fromisoformat(candidate["break_time"])
        if not candidate_break==b<=q<=r<c<=cutoff: return "confirmation_time_invalid"
    except (KeyError,TypeError,ValueError): return "confirmation_time_missing"
    if not isinstance(chart.get("frozen_confirmation"),dict) or chart["frozen_confirmation"].get("chart_pass") is not True:
        return "frozen_context_unconfirmed"
    failure=space_gate(chart.get("space"),side,chart.get("spot"),chart.get("stop"))
    if failure: return "post_retest_"+failure
    # Both target evaluations must still point to the same historical box.
    if candidate["space"]["target_zone"]!=chart["space"]["target_zone"] or not math.isclose(candidate["space"]["target"],chart["space"]["target"],rel_tol=1e-9):
        return "target_changed_recheck_required"
    return None

def route_target_first(candidate, chart, session, cutoff, close, checked_at, provider=None, news_checked=False):
    failure=target_gate(candidate,chart,cutoff)
    if failure:
        return {"status":"target_first_blocked","reason":failure,"matches":[],"target_gate_pass":False,"provider_called":False}
    called=False
    def counted(*args):
        nonlocal called
        called=True
        return provider(*args)
    result=existing_route(candidate,chart,session,cutoff,close,checked_at,counted if provider is not None else None,news_checked)
    return result|{"target_gate_pass":True,"provider_called":called}
