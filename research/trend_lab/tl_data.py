#!/usr/bin/env python3
"""trend_lab 数据层：MNQ 15 分钟清洗、ET 交易时段、交易日历、SPY 基准。

约定（已实测确认）：
  - 富途 K 线时间戳 = **bar 结束时间**，时区 = 美东 ET。
  - 每日维护中断 17:00–18:00 ET；周五 17:00 收盘，周日 18:00 开盘。
  - RTH = 09:30–16:00 ET，对应 bar 标签 09:45 … 16:00（共 26 根）。
  - 2020-04-01 ~ 2020-04-25 是接口回填的空白 bar（volume=0、OHLC 全等），必须剔除。
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
MULT = 2.0          # MNQ: $2 / point
TICK = 0.25         # 0.25 point = $0.50
VALID_START = "2020-04-26"

# bar 标签（结束时间）落在这些时刻即属于 RTH
RTH_END = [(9, 45)] + [(h, m) for h in range(10, 16) for m in (0, 15, 30, 45)] + [(16, 0)]


def _rth_mask(dt: pd.Series) -> pd.Series:
    """dt 为 bar 结束时间；返回是否 RTH bar。"""
    mins = dt.dt.hour * 60 + dt.dt.minute
    return (mins >= 9 * 60 + 45) & (mins <= 16 * 60)


def load_mnq(clean: bool = True) -> pd.DataFrame:
    df = pd.read_csv(os.path.join(DATA, "mnq_15m_full.csv"), parse_dates=["dt"])
    df = df.sort_values("dt").drop_duplicates("dt").reset_index(drop=True)
    if clean:
        df = df[df["dt"] >= pd.Timestamp(VALID_START)].copy()
        # 剔除接口空白 bar：无成交且四价全等
        blank = (df["volume"] <= 0) & (df["high"] == df["low"]) & (df["open"] == df["close"])
        df = df[~blank].copy()
        # OHLC 合法性
        df = df[(df["high"] >= df[["open", "close"]].max(axis=1)) &
                (df["low"] <= df[["open", "close"]].min(axis=1)) &
                (df["high"] >= df["low"])].copy()
    df["bar_start"] = df["dt"] - pd.Timedelta(minutes=15)
    df["is_rth"] = _rth_mask(df["dt"])
    df["hm"] = df["dt"].dt.hour * 60 + df["dt"].dt.minute
    # 交易日：RTH bar 用当天日期；非 RTH bar 归属到「下一个 RTH 日」
    day = df["dt"].dt.normalize()
    df["rth_day"] = day.where(df["is_rth"], day + pd.Timedelta(days=1))
    df["rth_day"] = _roll_forward_weekend(df)
    return df.reset_index(drop=True)


def _roll_forward_weekend(df: pd.DataFrame) -> pd.Series:
    """把周六/周日的 rth_day 推到下周一（节假日顺延由数据本身缺失处理）。"""
    d = df["rth_day"].copy()
    dow = d.dt.dayofweek
    # Sat -> Mon(+2), Sun -> Mon(+1)
    d = d.where(dow != 5, d + pd.Timedelta(days=2))
    d = d.where(dow != 6, d + pd.Timedelta(days=1))
    return d


AUDIT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "audit", "out")


def load_valid_days() -> set:
    """回测可用交易日 = NYSE 完整 26 根 bar 交易日 − 16 个主连换月 session。

    依据 results/audit/out/trading_day_flags.csv 与 roll_dates.csv：
      - 45 个 "NYSE 休市但 CME 短时段" 假日剔除（14 根 bar、量 8.8%）
      - 13 个半日市剔除（15 根 bar，EOD 平仓会成交到 18:15 夜盘开盘，非 13:15 收盘）
      - 16 个换月 session 剔除（RTH 开盘相对前日 RTH 高点虚高，污染 PDH/gap/ATR 输入）
    主样本 = 1,647 − 16 = 1,631 个完整交易日。
    """
    flags = pd.read_csv(os.path.join(AUDIT_OUT, "trading_day_flags.csv"))
    roll = pd.read_csv(os.path.join(AUDIT_OUT, "roll_dates.csv"))
    ok = set(flags[flags["is_nyse_session"].astype(bool)]["day"].astype(str))
    full = set(flags[flags["full_26_bars"].astype(bool)]["day"].astype(str))
    rollset = set(roll["roll_session"].astype(str))
    return (ok & full) - rollset


def build_rth(df: pd.DataFrame) -> pd.DataFrame:
    """RTH 视图：只保留 09:45…16:00 标签的 bar，按 rth_day 分组。

    增加：
      bar_no       当日在 RTH 中的序号（0 = 09:45，25 = 16:00）
      day_open_rth 当日第一根 RTH bar 的 open（= 09:30 开盘附近）
    """
    r = df[df["is_rth"]].copy()
    r = r.sort_values("dt")
    g = r.groupby("rth_day")
    r["bar_no"] = g.cumcount()
    r["bars_per_day"] = g["dt"].transform("size")
    r["day_open_rth"] = g["open"].transform("first")
    r["day_high"] = g["high"].transform("max")
    r["day_low"] = g["low"].transform("min")
    return r.reset_index(drop=True)


def build_daily(df: pd.DataFrame) -> pd.DataFrame:
    """按 rth_day 聚合日线（用于 PDH/PDL、ATR 日线、日收益）。"""
    sub = df[df["is_rth"]]
    g = sub.groupby("rth_day")
    d = pd.DataFrame({
        "open": g["open"].first(),
        "high": g["high"].max(),
        "low": g["low"].min(),
        "close": g["close"].last(),
        "volume": g["volume"].sum(),
        "bars": g["close"].size(),
    })
    d.index.name = "day"
    return d.reset_index()


def load_spy() -> pd.DataFrame:
    """SPY 日线（富途不复权，价格收益）。返回 open/close。"""
    df = pd.read_csv(os.path.join(DATA, "spy_daily_ohlc.csv"), parse_dates=["dt"])
    df = df.drop_duplicates("dt").sort_values("dt").set_index("dt")
    return df


def load_qqq() -> pd.DataFrame:
    df = pd.read_csv(os.path.join(DATA, "qqq_daily_ohlc.csv"), parse_dates=["dt"])
    return df.drop_duplicates("dt").sort_values("dt").set_index("dt")


def daily_rth(df: pd.DataFrame) -> pd.DataFrame:
    """RTH 每日 OHLC（供策略里计算 PDH/PDL 与日线 ATR）。"""
    return build_daily(df)


if __name__ == "__main__":
    df = load_mnq()
    r = build_rth(df)
    d = build_daily(df)
    print("bars", len(df), df.dt.min(), df.dt.max())
    print("rth bars", len(r), "rth days", r.rth_day.nunique())
    print("rth bars/day:", r.groupby("rth_day").size().value_counts().head(10).to_dict())
    print("non-RTH bars", (~df.is_rth).sum())
    print("daily rows", len(d), d.day.min(), d.day.max())
    print(r[["dt", "bar_start", "bar_no", "bars_per_day", "rth_day"]].head(3).to_string())
