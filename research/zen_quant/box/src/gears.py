"""Completed candle aggregation and box-specific lower-timeframe confirmation."""
from __future__ import annotations
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
import pandas as pd
import math
from ladder import Rules,validate_frame
ET=ZoneInfo("America/New_York")

def ts(x):return pd.Timestamp(x)
def aggregate_window(df,start,end,minutes):
    """Require every exact constituent timestamp; no interpolation or overnight bridging."""
    start=pd.Timestamp(start);end=pd.Timestamp(end)
    expected=pd.date_range(start,end,freq=f"{minutes}min",inclusive="left").tz_convert("UTC")
    q=df[(pd.to_datetime(df.t,utc=True)>=start)&(pd.to_datetime(df.t,utc=True)<end)]
    actual=pd.DatetimeIndex(pd.to_datetime(q.t,utc=True))
    if not actual.equals(expected):return None
    return {"start":start.isoformat(),"close_time":end.isoformat(),"Open":float(q.Open.iloc[0]),"High":float(q.High.max()),
            "Low":float(q.Low.min()),"Close":float(q.Close.iloc[-1]),"bars":len(q)}

def completed_gears(df,session,cutoff,minutes=15,mode="regular"):
    """Regular: one full 4h gear starts at exchange open; no 8h from 6.5h RTH.
    Extended: explicit ET 04–12 / 12–20 eight-hour and 04/08/12/16 four-hour
    anchors, only exact fully populated source bars. This is a disclosed
    engineering convention, not a claim about TradingView's chart settings.
    """
    validate_frame(df);day=datetime.fromisoformat(session).date()
    cutoff=pd.Timestamp(cutoff)
    def at(h,m=0):return datetime(day.year,day.month,day.day,h,m,tzinfo=ET)
    opens={4:[at(9,30)],8:[]} if mode=="regular" else {4:[at(h) for h in (4,8,12,16)],8:[at(h) for h in (4,12)]}
    out={"4H":[],"8H":[],"missing_completed_windows":[],"mode":mode}
    for h,starts in opens.items():
        for start in starts:
            end=start+timedelta(hours=h)
            if pd.Timestamp(end)>cutoff:continue
            z=aggregate_window(df,start,end,minutes)
            if z is None:out["missing_completed_windows"].append({"gear":f"{h}H","start":start.isoformat(),"end":end.isoformat()})
            else:out[f"{h}H"].append(z)
    return out

def confirmation(source,side,boundary,atr,break_time,five,quarter,spot,space_fn,r=Rules()):
    """Require a completed 15m close through the actual box edge and a
    later 5m rejection/retest + subsequent close beyond retest high/low.
    No success on an intrabar touch or a wick-only break. Confirmations must
    occur after the higher-timeframe break; no trigger from a later bar.
    Stop is tied to old boundary and retest extreme, with ATR tolerance.
    """
    if side not in (1,-1) or break_time is None:return {"chart_pass":False,"reason":"completed_gear_break_required"}
    if five is None or quarter is None:return {"chart_pass":False,"reason":"completed_lower_timeframe_data_missing"}
    validate_frame(five);validate_frame(quarter)
    # Verify every 5m candle after the requested first/last timestamps, not
    # just that a handful appear; caller validates regular-session cutoff grid.
    b=pd.Timestamp(break_time);tol=r.touch_atr*atr;buffer=r.break_atr*atr
    q=quarter.copy();q["end"]=pd.to_datetime(q.t,utc=True)+pd.Timedelta(minutes=15)
    # The qualifying 15m close can be the same instant as gear close, or later.
    q=q[(q.end>=b)&(side*(q.Close-boundary)>buffer)]
    if q.empty:return {"chart_pass":False,"reason":"15m_close_beyond_box_missing"}
    confirm15=q.iloc[0]["end"]
    f=five.copy();f["start"]=pd.to_datetime(f.t,utc=True);f["end"]=f.start+pd.Timedelta(minutes=5)
    f=f[f.start>=confirm15].reset_index(drop=True)
    if f.empty:return {"chart_pass":False,"reason":"no_completed_5m_after_15m_close"}
    # A close decisively back through the flipped level invalidates the setup.
    for j,row in f.iterrows():
        if side*(row.Close-boundary)<-tol:return {"chart_pass":False,"reason":"flipped_boundary_failed"}
        extreme=float(row.Low if side==1 else row.High)
        if abs(extreme-boundary)>tol or side*(row.Close-boundary)<=0:continue
        retest_trigger=float(row.High if side==1 else row.Low)
        stop=min(boundary,extreme)-tol if side==1 else max(boundary,extreme)+tol
        for k in range(j+1,len(f)):
            c=f.iloc[k]
            if side*(c.Close-boundary)<-tol or side*(float(c.Low if side==1 else c.High)-stop)<=0:
                return {"chart_pass":False,"reason":"stop_or_flip_failed_before_confirmation"}
            if side*(c.Close-retest_trigger)>0:
                later=f.iloc[k+1:]
                if len(later) and ((side*(later.Close-boundary)<-tol).any() or
                                  (side*((later.Low if side==1 else later.High)-stop)<=0).any()):
                    return {"chart_pass":False,"reason":"stop_or_flip_failed_after_confirmation"}
                space=space_fn(spot,stop)
                return {"chart_pass":bool(space["passes"]),"reason":space["reason"],
                        "break_gear_close":str(b),"confirm_15m_close":str(confirm15),"retest_5m_start":str(row.start),
                        "confirmation_5m_close":str(c.end),"trigger":retest_trigger,"spot":spot,"stop":stop,"space":space}
    return {"chart_pass":False,"reason":"no_completed_box_boundary_retest_and_followthrough"}
