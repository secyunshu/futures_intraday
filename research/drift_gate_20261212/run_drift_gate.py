#!/usr/bin/env python3
"""Hard overnight-drift gate on top of v1.2 (d200 long/flat), 2026-12-12.

Gate: allow new longs only when d200 is UP AND the trailing overnight drift is
healthy. Sensitivity: window W in {5,10,20,30,40} for the rolling mean < 0 rule,
plus W=20 with consecutive-negative streak >= 10, plus streak-only.
IS 2020-04-27..2024-12-31, DEV 2025-01-01..2026-12-10 (recent, already observed).
"""
import sys
from pathlib import Path
import backtrader as bt, numpy as np, pandas as pd
HERE=Path(__file__).resolve().parent; REPO=HERE.parents[1]
CACHE=REPO.parent/".research_cache/drift_gate_20261212"; TD=REPO.parent/".research_cache/mnq_trend_direction_20261211"
for p in (REPO/"research/v11_replay", REPO/"research/mirror_short_20261211", REPO/"research/trend_direction_20261211"):
    sys.path.insert(0,str(p))
from engine import CASH, COMMISSION, MULT, new_broker  # noqa
from study import load_bars, roll_adjust  # noqa
from run_direction import build_feed, DirFeed, Dual, daily_equity  # noqa

MARGIN=5540; SLIP=0.25
FULL=("2020-04-27","2026-12-10 16:00:00"); IS=("2020-04-27","2024-12-31 23:59:59"); DEV=("2025-01-01","2026-12-10 16:00:00")

def run(data, raw_close, name, out):
    core=new_broker(); core.adddata(DirFeed(dataname=data))
    core.addstrategy(Dual, raw_close=raw_close.reindex(data.index), cap=None, margin=MARGIN, mode="long_flat")
    core.broker.setcash(CASH); core.broker.setcommission(commission=COMMISSION,mult=MULT,margin=MARGIN,commtype=bt.CommInfoBase.COMM_FIXED); core.broker.set_slippage_fixed(SLIP)
    s=core.run()[0]
    marks=pd.DataFrame(s.equity,columns=["dt","value","pos"]).set_index("dt")
    t=pd.DataFrame(s.trades,columns=["signal_dt","entry_dt","exit_dt","side","sleeve","size","entry","exit","stop","reason","net"])
    d=daily_equity(marks); out.mkdir(parents=True,exist_ok=True); d.to_csv(out/f"{name}.csv",header=["equity"])
    return d,len(t)

def metrics(d,window):
    e=d[(d.index>=window[0])&(d.index<=window[1])]
    if len(e)<3: return None
    r=e.pct_change().dropna(); dd=(e/e.cummax()-1).min(); days=(e.index[-1]-e.index[0]).days
    return dict(ret=100*(e.iloc[-1]/e.iloc[0]-1),cagr=100*((e.iloc[-1]/e.iloc[0])**(365.25/days)-1),dd=100*dd,sharpe=float(r.mean()/r.std()*np.sqrt(252)))

def main():
    out=CACHE/"results"; out.mkdir(parents=True,exist_ok=True)
    raw=load_bars(REPO.parent/".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv")
    adj=roll_adjust(raw); df=build_feed(adj)
    rth=adj.between_time("09:45","16:00"); g=rth.groupby(rth.index.normalize())
    op=g.open.first(); cl=g.close.last(); over=(op-cl.shift()).dropna()
    reg=pd.read_csv(TD/"inputs/regimes.csv",parse_dates=["session"]).set_index("session")["d200"]
    sessions=reg.index
    def drift_gate(W,streak=None,only_streak=False):
        res={}
        for d in sessions:
            prior=over[over.index<d]
            if len(prior)<W:
                res[d]=True; continue
            ok=True
            if not only_streak and prior.iloc[-W:].mean()<0: ok=False
            if streak:
                st=0
                for v in prior.iloc[::-1]:
                    if v<0: st+=1
                    else: break
                if st>=streak: ok=False
            res[d]=ok
        return pd.Series(res)
    variants={"d200_only":None,"driftW5":(5,None),"driftW10":(10,None),"driftW20":(20,None),
              "driftW30":(30,None),"driftW40":(40,None),"driftW20_streak10":(20,10),"drift_streak10_only":(20,10,True)}
    rows=[]
    for name,cfg in variants.items():
        data=df.copy()
        if cfg is None:
            comb=pd.Series([1.0 if reg[d]>0 else -1.0 for d in sessions],index=sessions)
        else:
            W=cfg[0]; st=cfg[1] if len(cfg)>1 else None; only=len(cfg)>2
            dg=drift_gate(W,st,only)
            comb=pd.Series([1.0 if (reg[d]>0 and dg[d]) else -1.0 for d in sessions],index=sessions)
        data["regime"]=comb.reindex(data.index.normalize()).fillna(0.0).to_numpy()
        d,n=run(data,raw.close,name,out)
        for wname,w in (("full",FULL),("is",IS),("dev",DEV)):
            m=metrics(d,w)
            if m: rows.append(dict(case=name,window=wname,entries=n,**m))
        blocked=float((comb==-1).mean()*100)
        print(f"{name:22s} blocked_sessions {blocked:5.1f}%  entries {n:3d}  full ret {metrics(d,FULL)['ret']:+8.1f}%  DD {metrics(d,FULL)['dd']:6.1f}%  Sharpe {metrics(d,FULL)['sharpe']:.2f}")
    pd.DataFrame(rows).to_csv(out/"summary.csv",index=False)
    print("\nIS/DEV detail:")
    t=pd.DataFrame(rows); print(t.round(2).to_string(index=False))

if __name__=="__main__": main()
