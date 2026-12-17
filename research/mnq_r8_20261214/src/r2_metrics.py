"""Account and trade metrics for the R2 study (native daily equity series)."""
from __future__ import annotations
import numpy as np
import pandas as pd
import common


def account_metrics(daily: pd.Series, cash: float = common.CASH) -> dict:
    e = daily.dropna().astype(float)
    if len(e) < 2:
        return {"days": int(len(e))}
    days = (e.index[-1] - e.index[0]).days
    cagr = ((e.iloc[-1] / cash) ** (365.25 / days) - 1) * 100 if days > 0 else np.nan
    dd = float((e / e.cummax() - 1).min() * 100)
    ret = e.pct_change().dropna()
    sharpe = float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan
    worst5 = float(ret.nsmallest(max(1, int(np.ceil(len(ret) * 0.05)))).mean()) if len(ret) else np.nan
    return {"days": int(len(e)), "start": str(e.index[0].date()), "end": str(e.index[-1].date()),
            "ending_equity": float(e.iloc[-1]), "cagr_pct": float(cagr), "max_dd_pct": dd,
            "sharpe": sharpe, "worst5_mean_ret": worst5}


def trade_metrics(trades: pd.DataFrame) -> dict:
    if trades is None or len(trades) == 0:
        return {"trades": 0}
    t = trades.copy(); t["net"] = t["net"].astype(float)
    return {"trades": int(len(t)), "net_sum": float(t["net"].sum()),
            "mean_net": float(t["net"].mean()), "win_rate": float((t["net"] > 0).mean()),
            "best": float(t["net"].max()), "worst": float(t["net"].min()),
            "top5_sum": float(t.nlargest(5, "net")["net"].sum())}


def yearly_metrics(daily: pd.Series) -> list[dict]:
    e = daily.dropna().astype(float)
    out = []
    for year, g in e.groupby(e.index.year):
        if len(g) < 2:
            out.append({"year": int(year), "days": int(len(g))})
            continue
        days = (g.index[-1] - g.index[0]).days
        cagr = ((g.iloc[-1] / g.iloc[0]) ** (365.25 / days) - 1) * 100 if days > 0 else np.nan
        dd = float((g / g.cummax() - 1).min() * 100)
        ret = g.pct_change().dropna()
        sharpe = float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan
        out.append({"year": int(year), "days": int(len(g)),
                    "period_return_pct": float((g.iloc[-1] / g.iloc[0] - 1) * 100),
                    "cagr_pct": float(cagr), "max_dd_pct": dd, "sharpe": sharpe,
                    "ending_equity": float(g.iloc[-1])})
    return out
