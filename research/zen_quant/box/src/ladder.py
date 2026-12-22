"""Zen Quant persistent daily box ladder and channel research engine.
Geometry is based only on completed candle bodies; wicks may block forward space.
No quote or order functions. All geometry, states and decisions are timestamped.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Optional
import math
import numpy as np
import pandas as pd

@dataclass(frozen=True)
class Rules:
    min_bars:int=10
    max_bars:int=40
    atr_period:int=14
    touch_atr:float=.25
    break_atr:float=.05
    approach_atr:float=.75
    minimum_r:float=2.
    preferred_r:float=3.
    pivot_wing:int=2
    channel_min_touches:int=3  # per line; 2 per line stays provisional

@dataclass
class Zone:
    id:str
    kind:str
    start:int
    formed:int
    end:int
    top0:float
    bottom0:float
    slope:float
    atr:float
    top_touches:list[int]
    bottom_touches:list[int]
    validated:bool
    status:str="ACTIVE"
    retired:Optional[int]=None
    def top(self,i):return self.top0+self.slope*(i-self.start)
    def bottom(self,i):return self.bottom0+self.slope*(i-self.start)
    def midpoint(self,i):return (self.top(i)+self.bottom(i))/2
    def bounds(self,i):return (self.bottom(i),self.top(i))

def validate_frame(df):
    required={"t","Open","High","Low","Close"}
    if not required<=set(df.columns):raise ValueError("missing OHLC columns")
    if len(df)==0 or df.t.duplicated().any() or not df.t.is_monotonic_increasing:
        raise ValueError("empty, duplicate or out-of-order bars")
    arr=df[["Open","High","Low","Close"]].to_numpy(float)
    if not np.isfinite(arr).all() or (arr<=0).any():raise ValueError("invalid OHLC values")
    if (arr[:,1]<np.maximum(arr[:,0],arr[:,3])).any() or (arr[:,2]>np.minimum(arr[:,0],arr[:,3])).any():raise ValueError("inconsistent candle")

def distinct_touches(indices):
    """A run of adjacent qualifying candles is one touch, not many."""
    out=[]
    for i in indices:
        if not out or i>previous+1:out.append(int(i))
        previous=i
    return out

def pivots(a,side,wing=2):
    return [i for i in range(wing,len(a)-wing) if all(side*a[i]>side*a[j] for j in range(i-wing,i+wing+1) if j!=i)]

def atr_at(df,r):
    p=df.Close.shift(1)
    tr=pd.concat([df.High-df.Low,(df.High-p).abs(),(df.Low-p).abs()],axis=1).max(axis=1)
    return tr.rolling(r.atr_period,min_periods=r.atr_period).mean().to_numpy()

def fit_horizontal(hi,lo,start,end,atr,r):
    top=float(hi.max());bottom=float(lo.min());tol=r.touch_atr*atr
    if top-bottom<=2*tol:return None
    u=distinct_touches(np.flatnonzero(top-hi<=tol)+start)
    d=distinct_touches(np.flatnonzero(lo-bottom<=tol)+start)
    if len(u)<2 or len(d)<2:return None
    return Zone(f"H:{start}:{end}","HORIZONTAL",start,end,end,top,bottom,0.,atr,u,d,True)

def fit_channel(hi,lo,start,end,atr,r):
    """Confirmed body pivots determine parallel slope; residual envelope anchors both lines.
    Distinct 2+ touches each side required; 3+ each side required to validate.
    A post-fit touch must be a confirmed pivot, not merely a nearby candle.
    """
    up=pivots(hi,1,r.pivot_wing);dn=pivots(lo,-1,r.pivot_wing)
    if len(up)<2 or len(dn)<2:return None
    x=np.arange(len(hi));tol=r.touch_atr*atr
    s1=(hi[up[-1]]-hi[up[0]])/(up[-1]-up[0])
    s2=(lo[dn[-1]]-lo[dn[0]])/(dn[-1]-dn[0])
    # Require the two anchor slopes to be compatible within boundary tolerance
    # over the actual window (not independently sloping support/resistance).
    if abs(s1-s2)*(len(x)-1)>2*tol:return None
    slope=float((s1+s2)/2)
    if abs(slope)*(len(x)-1)<=tol:return None  # indistinguishable from flat
    hr=hi-slope*x;lr=lo-slope*x
    # Anchor each line to confirmed pivots, not an unconfirmed terminal extreme.
    top=float(max(hr[j] for j in up));bot=float(min(lr[j] for j in dn))
    if top-bot<=2*tol:return None
    if np.any(hr>top+tol) or np.any(lr<bot-tol):return None
    u=distinct_touches([start+j for j in up if abs(hr[j]-top)<=tol])
    d=distinct_touches([start+j for j in dn if abs(lr[j]-bot)<=tol])
    if len(u)<2 or len(d)<2:return None
    valid=len(u)>=r.channel_min_touches and len(d)>=r.channel_min_touches
    return Zone(f"C:{start}:{end}","PARALLEL_CHANNEL",start,end,end,top,bot,slope,atr,u,d,valid,
                "ACTIVE" if valid else "PROVISIONAL")

def replay(df,r=Rules()):
    """Chronological persistent ladder. Geometry is immutable once validated.
    A 10–40 completed-session formation can persist indefinitely. A new nested
    box may form only from 10+ new completed sessions after the prior formation,
    with boundaries genuinely inside an active parent. No retroactive refits.
    Select the latest validated active box, or the most recent surviving flip
    when newer than the remaining parent. Preserve historical zones/events.
    """
    validate_frame(df)
    hi=np.maximum(df.Open.to_numpy(float),df.Close.to_numpy(float))
    lo=np.minimum(df.Open.to_numpy(float),df.Close.to_numpy(float))
    close=df.Close.to_numpy(float);atr=atr_at(df,r)
    zones=[];events=[];active_zones=[];provisional=None;min_start=0;last_break=None
    for i in range(len(df)):
        if not math.isfinite(atr[i]) or atr[i]<=0:continue
        if last_break and last_break["state"]=="FLIPPED_AWAIT_RETEST":
            p=last_break;side=p["side"];boundary=p["boundary"];tol=r.touch_atr*p["atr"]
            if side*(close[i]-boundary)<-tol:
                p["state"]="FAILED_FLIP";p["failed_at"]=i
                events.append({"i":i,"event":"FAILED_FLIP","zone":p["zone_id"],"side":side})
        surviving=[];broken=[]
        for z in active_zones:
            top=z.top(i);bot=z.bottom(i);buffer=r.break_atr*z.atr;tol=r.touch_atr*z.atr
            side=1 if close[i]>top+buffer else (-1 if close[i]<bot-buffer else 0)
            if side:
                boundary=top if side==1 else bot
                z.status="BROKEN_UP" if side==1 else "BROKEN_DOWN";z.retired=i
                broken.append((z,{"zone_id":z.id,"i":i,"side":side,"boundary":boundary,"atr":z.atr,
                                  "close":float(close[i]),"state":"FLIPPED_AWAIT_RETEST"}))
                events.append({"i":i,"event":z.status,"zone":z.id,"boundary":boundary,"close":float(close[i])})
            elif hi[i]>top+tol or lo[i]<bot-tol:
                z.status="BODY_VIOLATION";z.retired=i;events.append({"i":i,"event":z.status,"zone":z.id})
            else:
                z.end=i;surviving.append(z)
        retired=len(active_zones)!=len(surviving)
        active_zones=surviving
        if broken:
            # Multiple boundaries can break on the same bar; the latest formed
            # child is the primary flip, but every parent event is retained.
            last_break=max(broken,key=lambda item:item[0].formed)[1]
        if retired:
            min_start=i;provisional=None;continue
        parent=max(active_zones,key=lambda v:v.formed) if active_zones else None
        s_min=max(min_start,parent.formed+1 if parent else 0)
        maxn=min(r.max_bars,i-s_min+1);provisional=None;found=None
        def fits_parent(z):
            if parent is None:return True
            pb,pt=parent.bounds(i);zb,zt=z.bounds(i)
            tol=r.touch_atr*parent.atr
            # A child can share one boundary, but must be materially narrower,
            # with all observed endpoint bounds inside the parent envelope.
            return (zb>=pb-tol and zt<=pt+tol and (pt-pb)-(zt-zb)>2*tol
                    and z.bottom(z.start)>=parent.bottom(z.start)-tol
                    and z.top(z.start)<=parent.top(z.start)+tol)
        # Oldest eligible formation window preferred for a new independent box;
        # for nested children use the most recent (shortest qualifying) range.
        ns=list(range(maxn,r.min_bars-1,-1));ns=ns[::-1] if parent else ns
        for n in ns:
            s=i-n+1
            z=fit_horizontal(hi[s:i+1],lo[s:i+1],s,i,float(atr[i]),r)
            if z and fits_parent(z):found=z;break
        if found is None:
            for n in ns:
                s=i-n+1
                z=fit_channel(hi[s:i+1],lo[s:i+1],s,i,float(atr[i]),r)
                if not z or not fits_parent(z):continue
                if z.validated:found=z;break
                if provisional is None:provisional=z
        if found:
            zones.append(found);active_zones.append(found)
            events.append({"i":i,"event":"VALIDATED_ZONE","zone":found.id,"kind":found.kind,
                           "parent":parent.id if parent else None})
            if last_break and last_break["state"]=="FLIPPED_AWAIT_RETEST":
                last_break["state"]="SUPERSEDED"
    active=max(active_zones,key=lambda v:v.formed) if active_zones else None
    if last_break and last_break["state"]=="FLIPPED_AWAIT_RETEST" and active:
        if last_break["i"]>active.formed:active=None
    return {"zones":zones,"events":events,"active":active,"last_break":last_break,
            "provisional":provisional,"atr":float(atr[-1]) if math.isfinite(atr[-1]) else None,
            "snapshot_zones":[asdict(z) for z in zones]}

def target_space(zones,source,df,side,entry,stop,r=Rules(),boundary=None):
    """Target only a previously observed box's front edge. Do not invent a measured move.
    Historical channels use their observed last in-zone bounds, not extrapolation.
    A confirmed wick pivot between entry and target means no clean path.
    """
    if side not in (-1,1) or not all(math.isfinite(x) for x in (entry,stop)) or side*(entry-stop)<=0:
        return {"passes":False,"reason":"invalid_structural_risk","rr":None,"target":None}
    tol=r.touch_atr*source.atr
    bounds=[];parent_barriers=[]
    for z in zones:
        if z.id==source.id or not z.validated or z.formed>=source.formed:continue
        bot,top=z.bounds(z.end)
        # A still-active enclosing parent is a container, not a next box.
        # Its far boundary is nevertheless an obstacle if it precedes the
        # next distinct historical box. Unrelated prior ranges remain blocked.
        if bot+tol<entry<top-tol:
            sb,st=source.bounds(source.formed);pb,pt=z.bounds(source.formed)
            if z.status=="ACTIVE" and sb>=pb-tol and st<=pt+tol:
                parent_barriers.append((top if side==1 else bot,z.id))
                continue
            return {"passes":False,"reason":"entry_inside_prior_box","rr":None,"target":None,"obstruction":z.id}
        front=bot if side==1 else top
        if side*(front-entry)>0:bounds.append((side*(front-entry),front,z.id))
    if not bounds:return {"passes":False,"reason":"next_verified_box_missing","rr":None,"target":None}
    _,target,which=min(bounds)
    arr=df.High.to_numpy(float) if side==1 else df.Low.to_numpy(float)
    lower_lim=entry if boundary is None else max(entry,boundary+tol) if side==1 else min(entry,boundary-tol)
    blockers=[(float(arr[i]),i) for i in pivots(arr,side,r.pivot_wing)
              if side*(arr[i]-lower_lim)>0 and side*(target-arr[i])>tol]
    rr=side*(target-entry)/(side*(entry-stop))
    prior_parent=[(p,k) for p,k in parent_barriers if side*(p-entry)>0 and side*(target-p)>tol]
    if prior_parent:
        p,k=min(prior_parent,key=lambda x:side*(x[0]-entry))
        return {"passes":False,"reason":"intervening_parent_boundary","rr":rr,"target":target,"target_zone":which,"obstruction":p,"parent_zone":k}
    if blockers:
        p,i=min(blockers,key=lambda x:side*(x[0]-entry))
        return {"passes":False,"reason":"intervening_confirmed_wick_pivot","rr":rr,"target":target,"target_zone":which,"obstruction":p,"obstruction_i":i}
    return {"passes":rr>=r.minimum_r,"reason":"clean_next_box" if rr>=r.minimum_r else "below_2R",
            "rr":rr,"target":target,"target_zone":which,"preferred_3R":rr>=r.preferred_r}
