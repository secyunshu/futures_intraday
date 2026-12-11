#!/usr/bin/env python3
"""Pre-registered short-leg exploration on top of v1.2 (2026-12-12).

Design (frozen before running):
  long leg  = v1.2 unchanged (v1.1 long only when daily close > SMA200)
  short leg = only when daily close <= SMA200, mirror v1.1 breakdown signal,
              INTRADAY ONLY (enter next bar open, exit at the 15:45 bar close,
              no overnight), tighter stop optional, reduced size.
Candidates (all reported; no cherry-picking):
  S1 structural stop, size 1/3, S2 structural 1/2, S3 tight 0.35%, 1/3,
  S4 tight 0.25%, 1/3, S5 structural 1 lot, S6 tight 0.35% 1 lot.
IS  = 2020-04-27..2024-12-31 (select)
OOS = pre-2020 NQ 2019-01..2020-04 (313 sessions, q200 proxy + d200 partial),
      only baseline and the single pre-selected winner are run there.
Selection rule (frozen): highest Calmar among candidates with return >= v1.2
baseline and max_dd <= baseline + 0.5pp; if none qualifies -> no-go.
"""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import backtrader as bt, numpy as np, pandas as pd

HERE=Path(__file__).resolve().parent; REPO=HERE.parents[1]; CACHE=REPO.parent/".research_cache/short_leg_20261212"
V11=REPO/"research/v11_replay"; MIR=REPO/"research/mirror_short_20261211"; DIR=REPO/"research/trend_direction_20261211"; PRE=REPO/"research/pre2020_direction_20261211"
for p in (V11,MIR,DIR,PRE): sys.path.insert(0,str(p))
from engine import CASH, COMMISSION, MULT, X, new_broker, size  # noqa
from study import K, load_bars, mirror, roll_adjust, signals_ext  # noqa
from run_direction import DirFeed, daily_equity  # noqa
from run_pre2020 import load_nq, signals_for, build_feed as pre_build, pit_regime, eligible_sessions  # noqa

MARGIN=5540; SLIP=0.25; EXTRA=("2026-12-10",)
IS=("2020-04-27","2024-12-31 23:59:59"); DEV=("2025-01-01","2026-12-10 16:00:00")
CANDIDATES={
 "baseline": dict(factor=0.0, stop_pct=0.0),
 "S1_struct_third": dict(factor=1/3, stop_pct=0.0),
 "S2_struct_half": dict(factor=1/2, stop_pct=0.0),
 "S3_tight035_third": dict(factor=1/3, stop_pct=0.0035),
 "S4_tight025_third": dict(factor=1/3, stop_pct=0.0025),
 "S5_struct_1lot": dict(factor=None, stop_pct=0.0),
 "S6_tight035_1lot": dict(factor=None, stop_pct=0.0035),
}

def build_full():
    raw=load_bars(REPO.parent/".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv")
    adj=roll_adjust(raw)
    long=signals_ext(adj,EXTRA); short=signals_ext(mirror(adj),EXTRA)
    df=long[["open","high","low","close","volume"]].copy()
    df["lsig"]=long.sleeve.astype(float); df["lstop"]=long.stop.astype(float)
    df["ssig"]=short.sleeve.astype(float)
    df["sstop"]=np.where(short.sleeve.to_numpy()!=0, K-short.stop.to_numpy(), 0.0)
    df["regime"]=0.0; df["bn"]=long.bn.astype(float); df["session"]=long.session.astype(float)
    return df, raw.close

class ShortIntraday(bt.Strategy):
    params=(("raw_close",None),("margin",MARGIN),("factor",1/3),("stop_pct",0.0))
    def __init__(self):
        self.trades=[]; self.equity=[]; self.lastday=None; self.prot=None
        self.live=None; self.signal=None; self.dirn=0; self.st=0.0; self.sleeve=""; self.exiting=False
    def next_open(self):
        if not self.position or self.live is None or self.lastday is None: return
        if self.dirn!=1: return  # shorts exit intraday only
        if self.data.bn[0]==0 and self.data.session[0] and self.data.datetime.date(0)>self.lastday and self.data.open[0]>self.st:
            if self.prot is not None: self.cancel(self.prot)
            self.exiting=True; self.close()
    def next(self):
        dt=self.data.datetime.datetime(0); self.equity.append((dt,self.broker.getvalue(),self.position.size))
        # intraday short exit on the 15:45 bar close (fill at next open = 15:45 price)
        if self.position and self.dirn==-1 and self.data.bn[0]==24:
            if self.prot is not None: self.cancel(self.prot)
            self.exiting=True; self.close(); return
        if self.position or dt.date()==self.lastday or not 0<=self.data.bn[0]<=24: return
        regime=float(self.data.regime[0]); dirn=0; stop=0.0; sleeve=""
        if regime>0 and self.data.lsig[0]:
            dirn=1; stop=min(self.data.lstop[0], self.data.close[0]-0.5); sleeve="ORB" if self.data.lsig[0]==1 else "B"
        elif regime<0 and self.data.ssig[0]:
            dirn=-1; sleeve="ORB" if self.data.ssig[0]==1 else "B"
            if self.p.stop_pct>0:
                stop=self.data.close[0]*(1+self.p.stop_pct)
            else:
                stop=max(self.data.sstop[0], self.data.close[0]+0.5)
        if dirn==0: return
        base=size(self.broker.getvalue(), float(self.p.raw_close.at[dt]), None, self.p.margin)
        if dirn==1:
            qty=base
        elif self.p.factor is None:
            qty=1
        elif self.p.factor>0:
            qty=max(1, math.floor(base*self.p.factor))
        else:
            qty=0
        if qty<1: return
        self.lastday=dt.date(); self.signal=dt; self.dirn=dirn; self.st=stop; self.sleeve=sleeve; self.exiting=False
        if dirn==1: self.buy(size=qty); self.prot=self.sell(size=qty,price=stop,exectype=bt.Order.Stop)
        else: self.sell(size=qty); self.prot=self.buy(size=qty,price=stop,exectype=bt.Order.Stop)
    def notify_order(self,o):
        if o.status in (o.Margin,o.Rejected): raise RuntimeError(str(o))
        if o.status!=o.Completed: return
        dt=bt.num2date(o.executed.dt)
        is_exit=self.exiting or (self.prot is not None and o.ref==self.prot.ref)
        if not is_exit:
            self.live=(dt,self.dirn,o.executed.price,abs(o.executed.size),o.executed.comm); return
        if self.live is None: raise RuntimeError("exit without entry")
        ed,dirn,ep,qty,fee=self.live; xp=o.executed.price
        net=dirn*(xp-ep)*MULT*qty-fee-o.executed.comm
        reason="STOP" if (self.prot is not None and o.ref==self.prot.ref) else ("NEXT_0930" if dirn==1 else "INTRADAY_1545")
        self.trades.append((self.signal,ed,dt,"LONG" if dirn==1 else "SHORT",self.sleeve,int(qty),ep,xp,self.st,reason,net))
        self.live=None; self.prot=None; self.exiting=False

def run(df,raw_close,regime,name,cfg,window,out):
    data=df[(df.index>=window[0])&(df.index<=window[1])].copy()
    data["regime"]=regime.reindex(data.index.normalize()).fillna(0.0).to_numpy()
    core=new_broker(); core.adddata(DirFeed(dataname=data))
    core.addstrategy(ShortIntraday,raw_close=raw_close.reindex(data.index),margin=MARGIN,factor=cfg["factor"] or 0.0,stop_pct=cfg["stop_pct"])
    core.broker.setcash(CASH); core.broker.setcommission(commission=COMMISSION,mult=MULT,margin=MARGIN,commtype=bt.CommInfoBase.COMM_FIXED); core.broker.set_slippage_fixed(SLIP)
    s=core.run()[0]
    marks=pd.DataFrame(s.equity,columns=["dt","value","pos"]).set_index("dt")
    t=pd.DataFrame(s.trades,columns=["signal_dt","entry_dt","exit_dt","side","sleeve","size","entry","exit","stop","reason","net"])
    d=daily_equity(marks); r=d.pct_change(); dd=(d/d.cummax()-1).min(); days=(d.index[-1]-d.index[0]).days
    row=dict(case=name,entries=len(t),longs=int((t.side=="LONG").sum()),shorts=int((t.side=="SHORT").sum()),
             ret_pct=float(100*(d.iloc[-1]/CASH-1)),cagr=float(100*((d.iloc[-1]/CASH)**(365.25/days)-1)),
             max_dd=float(100*dd),sharpe=float(r.mean()/r.std()*np.sqrt(252)),
             short_net=float(t[t.side=="SHORT"].net.sum()) if len(t) else 0.0,
             long_net=float(t[t.side=="LONG"].net.sum()) if len(t) else 0.0)
    out.mkdir(parents=True,exist_ok=True); t.to_csv(out/f"{name}.csv",index=False)
    return row,t,d

def pre_build_both(pre):
    days=eligible_sessions(pre)
    sig=signals_for(pre,days)
    msig=signals_for(mirror(pre),days)
    df=sig[["open","high","low","close","volume"]].copy()
    df["lsig"]=sig.sleeve.astype(float); df["lstop"]=sig.stop.astype(float)
    df["ssig"]=msig.sleeve.astype(float)
    df["sstop"]=np.where(msig.sleeve.to_numpy()!=0, K-msig.stop.to_numpy(), 0.0)
    df["regime"]=0.0; df["bn"]=sig.bn.astype(float); df["session"]=sig.session.astype(float)
    return df


def d200_regime(daily):
    out={}
    for d in daily.index:
        p=daily[daily.index<d]
        out[d]=0.0 if len(p)<200 else (1.0 if p.iloc[-1]>p.iloc[-200:].mean() else -1.0)
    return pd.Series(out)

def main():
    out=CACHE/"results"; out.mkdir(parents=True,exist_ok=True)
    df,raw_close=build_full()
    daily=pd.read_csv(REPO.parent/".research_cache/mnq_trend_direction_20261211/inputs/mnq_daily.csv",parse_dates=["dt"]).set_index("dt").close
    reg=d200_regime(daily)
    rows=[]
    for name,cfg in CANDIDATES.items():
        row,t,d=run(df,raw_close,reg,name,cfg,IS,out); rows.append(row)
        print(f"{name:20s} ret {row['ret_pct']:+8.1f}%  DD {row['max_dd']:7.1f}%  Sharpe {row['sharpe']:.2f}  L{row['longs']}/S{row['shorts']}  shortNet {row['short_net']:+,.0f}")
    table=pd.DataFrame(rows); table.to_csv(out/"summary_is.csv",index=False)
    base=table[table.case=="baseline"].iloc[0]
    ok=table[(table.case!="baseline")&(table.ret_pct>=base.ret_pct)&(table.max_dd<=base.max_dd+0.5)]
    print("\nbaseline:",base.to_dict())
    pick=None
    if len(ok):
        ok=ok.assign(calmar=ok.cagr/ok.max_dd.abs()).sort_values("calmar",ascending=False)
        pick=ok.iloc[0].case; print("PRESELECTED:",pick); print(ok[["case","ret_pct","max_dd","cagr","calmar","short_net"]].to_string(index=False))
    else:
        print("NO CANDIDATE QUALIFIES -> no-go, OOS not run")
    (out/"selection.json").write_text(json.dumps({"is_rows":rows,"preselected":pick},indent=2))
    if pick:
        # OOS pre-2020: q200 gate, only baseline + pick
        pre=load_nq(); pdf=pre_build_both(pre)
        rth=pre.between_time("09:45","16:00"); nqd=rth.groupby(rth.index.normalize()).close.last()
        qqq=pd.read_csv(REPO.parent/".research_cache/mnq_trend_direction_20261211/inputs/qqq_daily.csv",parse_dates=["dt"]).set_index("dt").close
        sess=pd.DatetimeIndex(sorted(set(pdf.index.normalize())))
        qreg=pit_regime(qqq,200,sess); dreg=pit_regime(nqd,200,sess)
        rows2=[]
        for gname,greg in (("q200",qreg),("d200",dreg)):
            for cname in ("baseline",pick):
                data=pdf.copy(); data["regime"]=greg.reindex(data.index.normalize()).fillna(0.0).to_numpy()
                core=new_broker(); core.adddata(DirFeed(dataname=data))
                cfg=CANDIDATES[cname]
                core.addstrategy(ShortIntraday,raw_close=pre.close.reindex(data.index),margin=MARGIN,factor=cfg["factor"] or 0.0,stop_pct=cfg["stop_pct"])
                core.broker.setcash(CASH); core.broker.setcommission(commission=COMMISSION,mult=MULT,margin=MARGIN,commtype=bt.CommInfoBase.COMM_FIXED); core.broker.set_slippage_fixed(SLIP)
                s=core.run()[0]; marks=pd.DataFrame(s.equity,columns=["dt","value","pos"]).set_index("dt")
                t=pd.DataFrame(s.trades,columns=["signal_dt","entry_dt","exit_dt","side","sleeve","size","entry","exit","stop","reason","net"])
                d=daily_equity(marks); r=d.pct_change(); dd=(d/d.cummax()-1).min(); daysn=(d.index[-1]-d.index[0]).days
                row=dict(gate=gname,case=cname,entries=len(t),shorts=int((t.side=="SHORT").sum()),
                         ret_pct=float(100*(d.iloc[-1]/CASH-1)),max_dd=float(100*dd),
                         sharpe=float(r.mean()/r.std()*np.sqrt(252)),short_net=float(t[t.side=="SHORT"].net.sum()))
                rows2.append(row); print("OOS",gname,cname,row)
        pd.DataFrame(rows2).to_csv(out/"summary_oos.csv",index=False)

if __name__=="__main__": main()
