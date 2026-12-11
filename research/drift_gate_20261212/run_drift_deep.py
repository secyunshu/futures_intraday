#!/usr/bin/env python3
"""Granular drift usage on top of v1.2 (pre-registered 2026-12-12).

Instead of "20d mean < 0 => block all longs" (tested, rejected), test:
  D1 deep block: mean < -100 => block, < -50 => half size
  D2 half only:  mean < -100 => half size, never block
  D3 percentile: mean < p5 of trailing 252d => block, < p20 => half size
  D4 block B-sleeve only when mean < 0
  D5 block ORB-sleeve only when mean < 0
IS 2020-04-27..2024-12-31; DEV 2025-01-01..2026-12-10 (already observed).
"""
import math, sys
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

class ScaledDual(Dual):
    def next(self):
        dt=self.data.datetime.datetime(0); self.equity.append((dt,self.broker.getvalue(),self.position.size))
        if self.position or dt.date()==self.lastday or not 0<=self.data.bn[0]<=24: return
        reg=float(self.data.regime[0]); scale=min(max(reg,0.0),1.0)
        if not (reg>0 and self.data.lsig[0]): return
        stop=min(self.data.lstop[0], self.data.close[0]-0.5)
        base=size=self.size_qty(dt)
        qty=base if scale>=1 else max(1, math.floor(base*scale))
        if qty<1: return
        self.lastday=dt.date(); self.signal=dt; self.dirn=1; self.st=stop
        self.sleeve="ORB" if self.data.lsig[0]==1 else "B"; self.exiting=False
        self.buy(size=qty); self.prot=self.sell(size=qty,price=stop,exectype=bt.Order.Stop)
    def size_qty(self,dt):
        from engine import size as sz
        return sz(self.broker.getvalue(), float(self.p.raw_close.at[dt]), None, self.p.margin)

def run(data, raw_close, name, out, strategy=ScaledDual):
    core=new_broker(); core.adddata(DirFeed(dataname=data)); core.addstrategy(strategy,raw_close=raw_close.reindex(data.index),cap=None,margin=MARGIN,mode="long_flat")
    core.broker.setcash(CASH); core.broker.setcommission(commission=COMMISSION,mult=MULT,margin=MARGIN,commtype=bt.CommInfoBase.COMM_FIXED); core.broker.set_slippage_fixed(SLIP)
    s=core.run()[0]; marks=pd.DataFrame(s.equity,columns=["dt","value","pos"]).set_index("dt")
    t=pd.DataFrame(s.trades,columns=["signal_dt","entry_dt","exit_dt","side","sleeve","size","entry","exit","stop","reason","net"])
    d=daily_equity(marks); out.mkdir(parents=True,exist_ok=True); d.to_csv(out/f"{name}.csv",header=["equity"])
    return d,len(t),t

def met(d,w):
    e=d[(d.index>=w[0])&(d.index<=w[1])]
    r=e.pct_change().dropna(); dd=(e/e.cummax()-1).min(); days=(e.index[-1]-e.index[0]).days
    return dict(ret=100*(e.iloc[-1]/e.iloc[0]-1),cagr=100*((e.iloc[-1]/e.iloc[0])**(365.25/days)-1),dd=100*dd,sharpe=float(r.mean()/r.std()*np.sqrt(252)))

def main():
    out=CACHE/"results_deep"; out.mkdir(parents=True,exist_ok=True)
    raw=load_bars(REPO.parent/".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv"); adj=roll_adjust(raw); df=build_feed(adj)
    rth=adj.between_time("09:45","16:00"); g=rth.groupby(rth.index.normalize())
    over=(g.open.first()-g.close.last().shift()).dropna()
    reg=pd.read_csv(TD/"inputs/regimes.csv",parse_dates=["session"]).set_index("session")["d200"]; sessions=reg.index
    mean20=pd.Series({d: over[over.index<d].iloc[-20:].mean() if len(over[over.index<d])>=20 else np.nan for d in sessions})
    p5=pd.Series({d: (lambda p: p.quantile(0.05) if len(p)>=126 else np.nan)(over[over.index<d].rolling(20).mean().dropna().iloc[-252:]) for d in sessions})
    p20=pd.Series({d: (lambda p: p.quantile(0.20) if len(p)>=126 else np.nan)(over[over.index<d].rolling(20).mean().dropna().iloc[-252:]) for d in sessions})
    def combo(scale_fn):
        return pd.Series({d: (0.0 if reg[d]<=0 else scale_fn(d)) for d in sessions})
    variants={
      "baseline":combo(lambda d:1.0),
      "D1_deep":combo(lambda d: 0.0 if (np.isfinite(mean20[d]) and mean20[d]<-100) else (0.5 if (np.isfinite(mean20[d]) and mean20[d]<-50) else 1.0)),
      "D2_half":combo(lambda d: 0.5 if (np.isfinite(mean20[d]) and mean20[d]<-100) else 1.0),
      "D3_pct":combo(lambda d: 0.0 if (np.isfinite(p5[d]) and mean20[d]<p5[d]) else (0.5 if (np.isfinite(p20[d]) and mean20[d]<p20[d]) else 1.0)),
    }
    rows=[]
    for name,comb in variants.items():
        data=df.copy(); data["regime"]=comb.reindex(data.index.normalize()).fillna(0.0).to_numpy()
        d,n,_=run(data,raw.close,name,out)
        for wn,w in (("full",FULL),("is",IS),("dev",DEV)): rows.append(dict(case=name,window=wn,entries=n,**met(d,w)))
        print(f"{name:10s} entries {n:3d} full ret {met(d,FULL)['ret']:+8.1f}% DD {met(d,FULL)['dd']:6.1f}% Sharpe {met(d,FULL)['sharpe']:.2f} | IS Sharpe {met(d,IS)['sharpe']:.2f} | DEV ret {met(d,DEV)['ret']:+.1f}% DD {met(d,DEV)['dd']:.1f}% Sharpe {met(d,DEV)['sharpe']:.2f}")
    # sleeve-mask variants (block only one sleeve when mean<0)
    for name,block_sleeve in (("D4_blockB",2),("D5_blockORB",1)):
        data=df.copy(); lsig=data.lsig.to_numpy().copy(); days=data.index.normalize()
        for i,d in enumerate(days):
            if reg.reindex([d]).iloc[0]<=0: continue
            if np.isfinite(mean20.get(d,np.nan)) and mean20.get(d,np.nan)<0 and int(lsig[i])==block_sleeve: lsig[i]=0
        data["lsig"]=lsig
        d,n,_=run(data,raw.close,name,out)
        for wn,w in (("full",FULL),("is",IS),("dev",DEV)): rows.append(dict(case=name,window=wn,entries=n,**met(d,w)))
        print(f"{name:10s} entries {n:3d} full ret {met(d,FULL)['ret']:+8.1f}% DD {met(d,FULL)['dd']:6.1f}% Sharpe {met(d,FULL)['sharpe']:.2f} | IS Sharpe {met(d,IS)['sharpe']:.2f} | DEV ret {met(d,DEV)['ret']:+.1f}% DD {met(d,DEV)['dd']:.1f}% Sharpe {met(d,DEV)['sharpe']:.2f}")
    pd.DataFrame(rows).to_csv(out/"summary.csv",index=False)

if __name__=="__main__": main()
