from __future__ import annotations
import json, sys
from pathlib import Path
import pandas as pd
import common
from common import CACHE_ROOT


def attr(b, a):
    b = b.copy(); a = a.copy(); b["key"] = pd.to_datetime(b["signal_dt"]).astype(str); a["key"] = pd.to_datetime(a["signal_dt"]).astype(str)
    bm = {r.key: r for r in b.itertuples()}; am = {r.key: r for r in a.itertuples()}
    direct = path = skip = 0.0
    for k, br in bm.items():
        ar = am.get(k)
        if ar is None: skip += -float(br.net); continue
        apl = float(ar.net) / int(ar.size); bpl = float(br.net) / int(br.size)
        direct += int(br.size) * (apl - bpl); path += (int(ar.size) - int(br.size)) * apl
    extra = sum(float(ar.net) for k, ar in am.items() if k not in bm)
    end = float(a["net"].sum() - b["net"].sum())
    # use daily end diff from files if present later
    return direct, path, skip, extra


def main(run_id="round1_20261214"):
    d = CACHE_ROOT / run_id; out = {}
    for arm in ("ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"):
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            b = pd.read_csv(d / f"B0__{scen}_trades.csv"); a = pd.read_csv(d / f"{arm}__{scen}_trades.csv")
            bd = pd.read_csv(d / f"B0__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            ad = pd.read_csv(d / f"{arm}__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            direct, path, skip, extra = attr(b, a); end = float(ad.iloc[-1] - bd.iloc[-1])
            out[f"{arm}__{scen}"] = {"matched": int(len(a)), "direct_exit": direct, "size_path": path,
                                     "skipped": skip, "extra": extra, "end_diff": end,
                                     "path_residual": end - direct - path - skip - extra}
    common.json_write(d / "attribution.json", out)
    files = {}
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json", "manifest.json"):
            files[str(p.relative_to(d))] = common.sha256_file(p)
    (d / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": files})
    print("fixed", len(out))


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214")
