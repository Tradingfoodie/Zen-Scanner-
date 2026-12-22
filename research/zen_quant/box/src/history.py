"""Persistent completed-daily history; no rolling reset of historical zones."""
import math
import pandas as pd
from ladder import validate_frame

def merge_calendar(old,new):
    out={x["date"]:x for x in old}
    for x in new:
        prev=out.get(x["date"])
        if prev and (prev["open"],prev["close"])!=(x["open"],x["close"]):
            raise ValueError("calendar conflict "+x["date"])
        out[x["date"]]=x
    return [out[k] for k in sorted(out)]

def merge_daily(old,new,calendar,session):
    """Append only complete daily history; no overwriting corrected or split-adjusted
    overlap without an explicit reconciliation. Preserve original earliest anchor.
    """
    for x in (old,new):
        if x is not None and len(x):validate_frame(x)
    if new is None or new.empty:raise ValueError("new completed history absent")
    cols=["t","Open","High","Low","Close","Volume"]
    def rows(x):
        if x is None:return {}
        return {str(v["t"])[:10]:v for v in x[cols].to_dict("records")}
    out=rows(old)
    anchor=min(out) if out else None
    for d,v in rows(new).items():
        if anchor and d<anchor:continue  # preserve original formation chronology
        if d>=session:raise ValueError("partial/future daily candle")
        if d in out:
            # same economic candle, permit numerical serialization roundoff only
            if any(not math.isclose(float(v[k]),float(out[d][k]),rel_tol=1e-9,abs_tol=1e-9) for k in cols[1:]):
                raise ValueError("overlap changed; explicit data reconciliation required: "+d)
        else:out[d]=v
    keys=sorted(out)
    if keys[-1]>=session:raise ValueError("history contains future data")
    expected=[x["date"] for x in calendar if keys[0]<=x["date"]<session]
    if keys!=expected:raise ValueError("persistent daily date grid incomplete")
    q=pd.DataFrame([out[d] for d in keys]);validate_frame(q);return q
