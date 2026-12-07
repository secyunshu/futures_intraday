import sys, numpy as np, pandas as pd
import tl_engine as ENG, tl_metrics as M, tl_run as R
import tl_structure_b as SB
seed=int(sys.argv[1]); n_iter=int(sys.argv[2]); out=sys.argv[3]
rng=np.random.default_rng(seed)
f=R.load_features(); N=78; TOL=0.4; pref=f"stb{N}_{int(TOL*100)}"
fb=SB.build_b(f,N,tol_atr=TOL); bl=SB.signals_b(fb,pref,"B"); sl=SB.stop_ref_b(fb,pref,bl)
orb_sig=R.build_signal(f,"ORB60",dict(trend_align=True),"long"); orb_stop=R.build_stop_px(f,"ORB60",orb_sig)
sig=pd.Series(0.0,index=f.index); px=pd.Series(np.nan,index=f.index)
sig=sig.where(orb_sig<=0,1.0); px=px.where(orb_sig<=0,orb_stop)
t=(sig==0)&(bl>0); sig=sig.where(~t,1.0); px=px.where(~t,sl)
df=R.merge_sig(f,sig,px)
r=ENG.run_backtest(df,start="2020-04-26",end="2026-12-02",stop_mode="ref",exit_mode="stop",eod_flat=True,max_entries_per_day=1,size_mode="fixed",fixed_size=1)
tr=r["trades"].copy(); tr["entry_dt"]=pd.to_datetime(tr["entry_dt"])
rth=f[f.is_rth].reset_index(drop=True); rth_idx=f.index[f.is_rth].to_numpy()
base=f[['dt','open','high','low','close','volume','atr','bar_no','bars_today','is_rth']].copy()
pos_by_dt={d:i for i,d in enumerate(rth["dt"])}
idx_by={(d,int(b)):i for i,(d,b) in enumerate(zip(rth["rth_day"].dt.date,rth["bar_no"].astype(int)))}
close_a=rth["close"].to_numpy(float); atr_a=rth["atr"].to_numpy(float)
px_r=px.loc[f.is_rth].reset_index(drop=True).to_numpy(float)
samples=[]
for _,x in tr.iterrows():
    j=pos_by_dt[x["entry_dt"]]; i=j-1
    if i<0: continue
    sp=px_r[i]
    if not np.isfinite(sp): continue
    samples.append((int(rth.loc[i,"bar_no"]), float((close_a[i]-sp)/atr_a[i])))
samples=np.array(samples); n=len(samples)
valid_days=np.array(sorted(set(f.loc[f.is_rth&f.is_valid_day,"rth_day"].dt.date)))
rows=[]
for k in range(n_iter):
    days=rng.choice(valid_days,size=n,replace=False)
    sa=np.zeros(len(f)); sp=np.full(len(f),np.nan)
    for d,(bno,st) in zip(days,samples):
        i=idx_by.get((d,int(bno)))
        if i is None: continue
        ai=atr_a[i]
        if not np.isfinite(ai) or ai<=0: continue
        kk=rth_idx[i]; sa[kk]=1.0; sp[kk]=close_a[i]-st*ai
    d2=base.copy(); d2["sig"]=sa; d2["stop_px"]=sp
    rr=ENG.run_backtest(d2,start="2020-04-26",end="2026-12-02",stop_mode="ref",exit_mode="stop",eod_flat=True,max_entries_per_day=1,size_mode="fixed",fixed_size=1)
    st=M.stats(M.equity_daily(rr["equity"]))
    rows.append(dict(net=rr["final"]-100000,sharpe=st["sharpe"]))
pd.DataFrame(rows).to_csv(out,index=False)
print("done",out,len(rows))
