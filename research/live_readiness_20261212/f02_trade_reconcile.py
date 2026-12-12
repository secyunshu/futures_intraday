#!/usr/bin/env python3
"""F02: complete trade-level reconciliation old (598) vs new (600) replay."""
from __future__ import annotations
import json
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
OLD = Path("/Users/yunshu/project/trades/.research_cache/mnq_trend_direction_20261211/results/d200_long_flat_trades.csv")
NEW = HERE / "baseline_trades.csv"

def load(path: Path) -> pd.DataFrame:
    t = pd.read_csv(path, parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    t["sid"] = t.signal_dt.dt.strftime("%Y-%m-%d %H:%M") + "|" + t.sleeve.astype(str)
    if t.sid.duplicated().any():
        raise SystemExit(f"duplicate stable ids in {path}")
    return t

def main() -> None:
    old, new = load(OLD), load(NEW)
    m = old.merge(new, on="sid", how="outer", suffixes=("_old", "_new"), indicator=True)
    rows = []
    for _, r in m.iterrows():
        if r._merge == "left_only":
            rows.append(dict(sid=r.sid, kind="removed", net_old=r.net_old, net_new=float("nan"),
                             delta_net=-r.net_old, size_old=r.size_old, size_new=float("nan")))
        elif r._merge == "right_only":
            rows.append(dict(sid=r.sid, kind="added", net_old=float("nan"), net_new=r.net_new,
                             delta_net=r.net_new, size_old=float("nan"), size_new=r.size_new))
        else:
            flags = []
            if r.entry_dt_old != r.entry_dt_new: flags.append("entry_changed")
            if r.exit_dt_old != r.exit_dt_new: flags.append("exit_changed")
            if r.size_old != r.size_new: flags.append("size_changed")
            if abs(r.entry_old - r.entry_new) > 1e-9: flags.append("entry_price_changed")
            if abs(r.exit_old - r.exit_new) > 1e-9: flags.append("exit_price_changed")
            if abs(r.net_old - r.net_new) > 1e-6: flags.append("net_changed")
            rows.append(dict(sid=r.sid, kind="matched" if not flags else "changed",
                             net_old=r.net_old, net_new=r.net_new, delta_net=r.net_new - r.net_old,
                             size_old=r.size_old, size_new=r.size_new, flags=";".join(flags)))
    d = pd.DataFrame(rows)
    d.sort_values("sid").to_csv(HERE / "f02_trade_diff.csv", index=False)
    added, removed = d[d.kind == "added"], d[d.kind == "removed"]
    changed = d[d.kind == "changed"]
    matched = d[d.kind.isin(["matched", "changed"])]
    summary = dict(
        old_trades=len(old), new_trades=len(new),
        added=len(added), removed=len(removed), matched=len(matched), changed=len(changed),
        count_bridge=len(old) + len(added) - len(removed),
        count_bridge_ok=len(old) + len(added) - len(removed) == len(new),
        net_old=round(float(old.net.sum()), 2), net_new=round(float(new.net.sum()), 2),
        pnl_bridge=round(float(added.net_new.sum()) - float(removed.net_old.sum()) + float(changed.delta_net.sum()), 2),
        pnl_bridge_ok=abs((float(new.net.sum()) - float(old.net.sum()))
                          - (float(added.net_new.sum()) - float(removed.net_old.sum()) + float(changed.delta_net.sum()))) < 1e-6,
        matching_floor=dict(net_old=round(float(matched.net_old.fillna(0).sum()), 2)),
    )
    (HERE / "f02_reconciliation.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"\nadded:\n{added[['sid','net_new']].to_string(index=False)}")
    print(f"removed:\n{removed[['sid','net_old']].to_string(index=False)}")
    if not (summary["count_bridge_ok"] and summary["pnl_bridge_ok"]):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
