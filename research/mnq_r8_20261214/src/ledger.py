"""Normalised ledger hashes for independent replay comparison."""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd


def normalize_trades(df: pd.DataFrame, case: str) -> pd.DataFrame:
    t = df[df["case"] == case].copy() if "case" in df.columns else df.copy()
    if len(t) == 0:
        return t
    t["entry_dt"] = pd.to_datetime(t["entry_dt"]).dt.strftime("%Y-%m-%dT%H:%M:%S")
    t["exit_dt"] = pd.to_datetime(t["exit_dt"]).dt.strftime("%Y-%m-%dT%H:%M:%S")
    t["signal_dt"] = pd.to_datetime(t["signal_dt"]).dt.strftime("%Y-%m-%dT%H:%M:%S")
    for col in ("size",):
        t[col] = t[col].astype(np.int64)
    for col in ("entry", "exit", "stop", "net", "entry_fee", "exit_fee"):
        if col in t.columns:
            t[col] = t[col].astype(float).round(6)
    cols = [c for c in ("kind", "instrument", "signal_dt", "entry_dt", "exit_dt", "side",
                        "sleeve", "size", "entry", "exit", "stop", "reason", "net") if c in t.columns]
    t = t[cols].sort_values(["entry_dt", "exit_dt", "kind", "reason"]).reset_index(drop=True)
    return t


def ledger_hash(df: pd.DataFrame, case: str) -> str:
    t = normalize_trades(df, case)
    payload = "\n".join(",".join(str(v) for v in row) for row in t.itertuples(index=False, name=None))
    return hashlib.sha256(payload.encode()).hexdigest()


def all_case_hashes(trades_csv) -> dict[str, str]:
    df = pd.read_csv(trades_csv)
    if "case" not in df.columns:
        return {}
    return {c: ledger_hash(df, c) for c in sorted(df["case"].dropna().unique())}
