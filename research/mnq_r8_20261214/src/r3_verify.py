"""Read-only R3b/R3 rework verification: python src/r3_verify.py <run_id>."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, mnq_baseline as B, r2_metrics
from common import CACHE_ROOT, COMMISSION

REQ = ["summary.json","manifest.json","checksums.sha256","accounts_all.csv","annual.json",
       "bridges.json","bootstrap.json","segments.csv","margin_1p5.csv","gates.json",
       "trades_baseline__base.csv","orders_baseline__base.csv","daily_baseline__base.csv",
       "bt_seven_triggers.csv","bt_seven_summary.json"]
EXPECT = {"trades":600,"daily":1667,"ending":471099.42074419215}

def _maxabs(a,b): return float(np.max(np.abs(np.asarray(a,dtype=float)-np.asarray(b,dtype=float))))

def verify(run_dir: Path, replay=True):
    err=[]; chk={}
    miss=[f for f in REQ if not (run_dir/f).exists()]
    chk["required_files"]=not miss
    if miss: return {"ok":False,"errors":[f"missing {miss}"],"checks":chk}
    lines=(run_dir/"checksums.sha256").read_text().splitlines()
    bad=[f for h,f in (ln.split("  ",1) for ln in lines) if not (run_dir/f).exists() or common.sha256_file(run_dir/f)!=h]
    chk["checksums"]=not bad
    if bad: err.append(f"checksum {bad[:3]}")
    acc=pd.read_csv(run_dir/"accounts_all.csv")
    chk["accounts_38"]=bool(len(acc)==38 and acc["arm"].nunique()==19)
    chk["r3b_arms"]=bool(set(acc["arm"])>= {"ORB_C3","ORB_C4","unified_C3","unified_C4"})
    base=acc[(acc.arm=="baseline")&(acc.cost=="base")].iloc[0]
    chk["baseline_p0"]=bool(int(base.trades)==600 and abs(base.ending_equity-EXPECT["ending"])<=0.01)
    # L baseline exact column-wise max(abs)
    ref_d=pd.read_csv(common.L_CACHE/"baseline_daily.csv",index_col=0,parse_dates=True)["equity"]
    ref_t=pd.read_csv(common.L_CACHE/"baseline_trades.csv")
    d=pd.read_csv(run_dir/"daily_baseline__base.csv",index_col=0,parse_dates=True)["equity"]
    t=pd.read_csv(run_dir/"trades_baseline__base.csv")
    chk["base_daily_index"]=d.index.equals(ref_d.index)
    chk["base_daily_diff"]=_maxabs(d,ref_d)<=0.01
    chk["base_trades_n"]=len(t)==len(ref_t)
    cols=["entry","exit","stop","net","size"]
    chk["base_trade_maxabs"]=bool(len(t)==len(ref_t) and all(_maxabs(t[c].astype(float),ref_t[c].astype(float))<=0.01 for c in cols))
    chk["base_time_reason"]=bool(len(t)==len(ref_t) and all((pd.to_datetime(t[c]).to_numpy()==pd.to_datetime(ref_t[c]).to_numpy()).all() for c in ("signal_dt","entry_dt","exit_dt")) and (t["reason"].astype(str).to_numpy()==ref_t["reason"].astype(str).to_numpy()).all())
    # R2 final double-cost baseline
    summ=json.loads((run_dir/"summary.json").read_text()); r2=summ.get("r2_double_compare",{})
    chk["r2_double"]=bool(r2 and r2.get("daily_max_abs_diff",9)<=0.01 and r2.get("trade_net_max_abs_diff",9)<=0.01 and r2.get("n")==[600,600])
    # annual sums to full net
    ann=json.loads((run_dir/"annual.json").read_text())
    bad_ann=[]
    for k,v in ann.items():
        dly=pd.read_csv(run_dir/f"daily_{k}.csv",index_col=0,parse_dates=True)["equity"].dropna()
        total=sum(x["net"] for x in v.values())
        if abs(total-(dly.iloc[-1]-dly.iloc[0]))>0.01: bad_ann.append(k)
        if abs(dly.iloc[0]-50000.0)>1e-6: bad_ann.append(k)
    chk["annual_sums"]=not bad_ann
    if bad_ann: err.append(f"annual {bad_ann[:3]}")
    # bootstrap full 1666
    boot=json.loads((run_dir/"bootstrap.json").read_text())
    chk["bootstrap_36"]=bool(len(boot)==36)
    chk["bootstrap_1666"]=bool(all(v["n_returns"]==1666 and v["block"]==20 and v["n_boot"]==10000 and v["seed"]==20261213 for v in boot.values()))
    # bridges residual/open_mtm/per module
    br=json.loads((run_dir/"bridges.json").read_text())
    chk["bridges_36"]=bool(len(br)==36)
    chk["bridges_residual"]=bool(all(abs(v["residual"])<=0.01 and abs(v["end_delta"]-(v["exit_effect"]+v["qty_effect"]+v["skipped"]+v["extra"]+v["open_mtm_diff"]))<=0.01 for v in br.values()))
    chk["bridges_per_module"]=bool(all(set(v["per_module"])=={"B","ORB"} for v in br.values()))
    chk["bridges_open_mtm"]=bool(all("open_mtm_diff" in v for v in br.values()))
    # gates base only / non-dom includes baseline
    g=json.loads((run_dir/"gates.json").read_text())
    chk["gates_base_only"]=all("__base" in x for x in g.get("gated_base",[]))
    chk["non_dom_baseline"]=("baseline__base" in g.get("non_dominated",[]))
    # per-account files, daily index, metrics, trade net recompute, max abs
    bad_daily=[]; bad_metric=[]; bad_net=[]; bad_nan=[]
    for r in acc.itertuples():
        fp=run_dir/f"daily_{r.account}.csv"
        if not fp.exists(): bad_daily.append(r.account); continue
        dd=pd.read_csv(fp,index_col=0,parse_dates=True)["equity"]
        if not dd.index.equals(d.index): bad_daily.append(r.account)
        if dd.isna().any(): bad_nan.append(r.account)
        m=r2_metrics.account_metrics(dd.dropna())
        if abs(m["cagr_pct"]-r.cagr_pct)>1e-6 or abs(m["max_dd_pct"]-r.max_dd_daily_pct)>1e-6 or abs(m["ending_equity"]-r.ending_equity)>0.01: bad_metric.append(r.account)
        tr=pd.read_csv(run_dir/f"trades_{r.account}.csv")
        if len(tr):
            rec=(tr["exit"]-tr["entry"])*2.0*tr["size"]-tr["entry_fee"]-tr["exit_fee"]
            if float(np.max(np.abs(rec-tr["net"])))>0.01: bad_net.append(r.account)
            if not np.isfinite(tr[["entry","exit","size","net","entry_fee","exit_fee"]].to_numpy()).all(): bad_nan.append(r.account)
    chk["daily_index_all"]=not bad_daily
    chk["metrics_recomputed"]=not bad_metric
    chk["trade_net_reconcile"]=not bad_net
    chk["no_nan_to_zero"]=not bad_nan
    for k in ("daily_index_all","metrics_recomputed","trade_net_reconcile","no_nan_to_zero"):
        if not chk[k]: err.append(f"{k} {bad_daily[:2] or bad_metric[:2] or bad_net[:2] or bad_nan[:2]}")
    # trigger counts from trades match account row
    trig_bad=[]
    for r in acc.itertuples():
        tr=pd.read_csv(run_dir/f"trades_{r.account}.csv")
        vc=tr["reason"].value_counts().to_dict() if len(tr) else {}
        if int(r.trig_F)!=vc.get("F_EXIT",0) or int(r.trig_W)!=vc.get("W_EXIT",0) or int(r.trig_T)!=vc.get("T_EXIT",0) or int(r.trig_STOP)!=vc.get("STOP",0):
            trig_bad.append(r.account)
    chk["trigger_counts"]=not trig_bad
    # C risk caps: planned risk <= configured pct for C arms
    cap_map={"B_C":(.02,{"B"}),"ORB_C":(.02,{"ORB"}),"unified_C":(.02,{"B","ORB"}),
             "ORB_C3":(.03,{"ORB"}),"ORB_C4":(.04,{"ORB"}),
             "unified_C3":(.03,{"B","ORB"}),"unified_C4":(.04,{"B","ORB"})}
    cap_bad=[]
    for arm,(cap,mods) in cap_map.items():
        for tag in ("base","double"):
            tr=pd.read_csv(run_dir/f"trades_{arm}__{tag}.csv")
            if len(tr):
                sub=tr[tr["sleeve"].isin(mods)]
                if len(sub) and float(sub["planned_risk_pct"].max())>cap+1e-12: cap_bad.append(f"{arm}__{tag}")
    chk["C_risk_cap"]=not cap_bad
    # segments/margin rows and ledgers
    seg=pd.read_csv(run_dir/"segments.csv"); mar=pd.read_csv(run_dir/"margin_1p5.csv")
    n_extra=len(summ.get("extra_validation_arms",[]))
    chk["segments_rows"]=len(seg)==2*n_extra
    chk["margin_rows"]=len(mar)==n_extra
    seg_led=all((run_dir/f"seg_trades_{r.arm}__{r.segment}.csv").exists() for r in seg.itertuples())
    mar_led=all((run_dir/f"margin_trades_{r.arm}.csv").exists() for r in mar.itertuples())
    chk["segments_ledgers"]=bool(seg_led and mar_led)
    # B_T seven triggers
    t7=pd.read_csv(run_dir/"bt_seven_triggers.csv"); t7s=json.loads((run_dir/"bt_seven_summary.json").read_text())
    chk["bt_seven"]=bool(len(t7)==7 and abs(float(t7["net"].sum())-t7s["net_sum"])<=0.01)
    # key native replay
    if replay:
        reg=B.regime_series(); f=feeds.build_mnq_feed(reg,None,B.raw_bars().close)
        cfg=lab_engine.RunCfg(mode="b0",arm="B0",instrument="MNQ",group="A",leg_exit_label="16:00",allow_b0=True)
        res=lab_engine.run_case(f,None,cfg,arm="B0",with_leg=False)
        chk["replay"]=bool(len(res["trades"])==600 and len(res["daily"])==1667 and abs(res["daily"].iloc[-1]-EXPECT["ending"])<=0.01 and _maxabs(res["daily"].reindex(d.index),d)<=0.01)
    checks={k:bool(v) for k,v in chk.items()}; checks["all"]=all(checks.values())
    return {"ok":(not err) and checks["all"],"errors":err,"checks":checks}

def main(run_id="round1_20261213_r2"):
    d=CACHE_ROOT/run_id; rep=verify(d); common.json_write(d/"verify.json",rep)
    print(json.dumps(rep,indent=2,ensure_ascii=False)[:7000]); sys.exit(0 if rep["ok"] else 1)

if __name__=="__main__": main(sys.argv[1] if len(sys.argv)>1 else "round1_20261213_r2")
