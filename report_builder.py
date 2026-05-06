"""
report_builder.py
Calcule toutes les sections analytiques depuis trades_journal.csv.
Réutilise la logique pandas de analyse_journal.py — ne génère pas de Markdown.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from analyse_journal import (
    load, _pf, _expectancy, _max_drawdown, _sharpe, _streak,
    WEEKDAY_ORDER,
)

_SESSION_LABELS = {
    "asian":     "00–07",
    "london":    "07–13",
    "overlap":   "13–16",
    "new_york":  "16–21",
    "off_hours": "21–24",
}
_WEEKDAY_INDEX = {d: i for i, d in enumerate(WEEKDAY_ORDER)}
_SESSION_ORDER = ["asian", "london", "overlap", "new_york", "off_hours"]


def _safe_pf(series: pd.Series) -> float | None:
    v = _pf(series)
    return None if math.isnan(v) else float(v)


def _dim_rows(groupby) -> list[dict]:
    rows = []
    for name, grp in groupby:
        wins = grp[grp["win"]]
        losses = grp[~grp["win"]]
        rows.append({
            "name": str(name),
            "trades": int(len(grp)),
            "win_rate": round(float(grp["win"].mean()), 4),
            "pnl_total": round(float(grp["pnl"].sum()), 2),
            "profit_factor": _safe_pf(grp["pnl"]),
            "expectancy": float(_expectancy(grp["pnl"])),
            "avg_win": round(float(wins["pnl"].mean()), 2) if len(wins) > 0 else 0.0,
            "avg_loss": round(float(losses["pnl"].mean()), 2) if len(losses) > 0 else 0.0,
        })
    rows.sort(key=lambda r: r["pnl_total"], reverse=True)
    return rows


def build(csv_path: str) -> dict[str, Any]:
    df = load(csv_path)
    if df.empty:
        raise ValueError("CSV vide ou invalide")

    now = datetime.now(timezone.utc)

    # ── Section 1 : Résumé global ─────────────────────────────────────────────
    df_s = df.sort_values("close_time")
    equity = df_s["pnl"].cumsum()
    streak_w, streak_l = _streak(df_s["pnl"])
    wins = df[df["win"]]
    losses = df[~df["win"]]

    rr_sub = df.dropna(subset=["rr_actual"])
    rr_sub = rr_sub[rr_sub["rr_actual"].between(0, 20)]

    summary = {
        "total_trades": int(len(df)),
        "winners": int(len(wins)),
        "losers": int(len(losses)),
        "win_rate": round(float(df["win"].mean()), 4),
        "pnl_total": round(float(df["pnl"].sum()), 2),
        "profit_factor": _safe_pf(df["pnl"]),
        "expectancy": float(_expectancy(df["pnl"])),
        "avg_win": round(float(wins["pnl"].mean()), 2) if len(wins) > 0 else 0.0,
        "avg_loss": round(float(losses["pnl"].mean()), 2) if len(losses) > 0 else 0.0,
        "best_trade": round(float(df["pnl"].max()), 2),
        "worst_trade": round(float(df["pnl"].min()), 2),
        "max_drawdown": round(float(_max_drawdown(equity)), 2),
        "sharpe": float(_sharpe(df["pnl"])),
        "max_win_streak": int(streak_w),
        "max_loss_streak": int(streak_l),
        "avg_duration_win": round(float(wins["duration_min"].mean()), 1) if len(wins) > 0 else 0.0,
        "avg_duration_loss": round(float(losses["duration_min"].mean()), 1) if len(losses) > 0 else 0.0,
        "rr_avg_winners": (
            round(float(rr_sub[rr_sub["win"]]["rr_actual"].mean()), 2)
            if rr_sub["win"].any() else 0.0
        ),
        "rr_avg_losers": (
            round(float(rr_sub[~rr_sub["win"]]["rr_actual"].mean()), 2)
            if (~rr_sub["win"]).any() else 0.0
        ),
    }

    # ── Section 2 : Par stratégie ─────────────────────────────────────────────
    by_strategy = _dim_rows(df.groupby("strategy"))

    # ── Section 3 : Par setup_type ────────────────────────────────────────────
    by_setup = _dim_rows(df.groupby("setup_type"))
    setup_strategy = (
        df.groupby("setup_type")["strategy"]
        .agg(lambda x: x.mode().iloc[0] if len(x) > 0 else "")
    )
    for row in by_setup:
        row["strategy_name"] = str(setup_strategy.get(row["name"], ""))

    # ── Section 4 : Par paire ─────────────────────────────────────────────────
    by_pair = _dim_rows(df.groupby("pair"))

    # ── Section 5 : Par direction ─────────────────────────────────────────────
    by_direction = []
    for d, g in df.groupby("direction"):
        by_direction.append({
            "direction": str(d),
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(float(g["pnl"].sum()), 2),
            "profit_factor": _safe_pf(g["pnl"]),
        })

    # ── Section 6 : Par session ───────────────────────────────────────────────
    by_session = []
    for s in _SESSION_ORDER:
        g = df[df["session"] == s]
        if len(g) == 0:
            continue
        by_session.append({
            "session_name": s,
            "hours_utc": _SESSION_LABELS.get(s, ""),
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(float(g["pnl"].sum()), 2),
            "profit_factor": _safe_pf(g["pnl"]),
        })

    # ── Section 7 : Par heure UTC ─────────────────────────────────────────────
    by_hour = []
    for h, g in df.groupby("hour_utc"):
        by_hour.append({
            "hour": int(h),
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(float(g["pnl"].sum()), 2),
            "profit_factor": _safe_pf(g["pnl"]),
        })
    by_hour.sort(key=lambda r: r["pnl_total"], reverse=True)

    # ── Section 8 : Par jour ──────────────────────────────────────────────────
    by_weekday = []
    for d in WEEKDAY_ORDER:
        g = df[df["weekday"] == d]
        if len(g) == 0:
            continue
        by_weekday.append({
            "weekday": d,
            "weekday_index": int(_WEEKDAY_INDEX[d]),
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(float(g["pnl"].sum()), 2),
            "profit_factor": _safe_pf(g["pnl"]),
        })

    # ── Section 9 : Par mois + cumul ─────────────────────────────────────────
    by_month = []
    cumul = 0.0
    for m, g in sorted(df.groupby("month"), key=lambda x: x[0]):
        pnl_m = float(g["pnl"].sum())
        cumul += pnl_m
        by_month.append({
            "month": str(m),
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(pnl_m, 2),
            "profit_factor": _safe_pf(g["pnl"]),
            "pnl_cumulative": round(cumul, 2),
        })

    # ── Section 11 : Par raison de clôture ───────────────────────────────────
    by_close_reason = []
    if df["close_reason"].ne("").any():
        for r, g in df[df["close_reason"] != ""].groupby("close_reason"):
            by_close_reason.append({
                "close_reason": str(r),
                "trades": int(len(g)),
                "win_rate": round(float(g["win"].mean()), 4),
                "pnl_total": round(float(g["pnl"].sum()), 2),
                "profit_factor": _safe_pf(g["pnl"]),
            })

    # ── Section 13 : ATR quartiles ────────────────────────────────────────────
    atr_quartiles = []
    if (df["atr_entry"] > 0).any():
        sub = df[df["atr_entry"] > 0].copy()
        sub["atr_q"] = pd.qcut(
            sub["atr_entry"], q=4,
            labels=["Q1 (faible)", "Q2", "Q3", "Q4 (fort)"],
        )
        for i, (q, g) in enumerate(sub.groupby("atr_q", observed=True)):
            atr_quartiles.append({
                "quartile": str(q),
                "quartile_order": i,
                "avg_atr": round(float(g["atr_entry"].mean()), 4),
                "trades": int(len(g)),
                "win_rate": round(float(g["win"].mean()), 4),
                "pnl_total": round(float(g["pnl"].sum()), 2),
                "profit_factor": _safe_pf(g["pnl"]),
            })

    # ── Section 14 : Buckets durée ────────────────────────────────────────────
    dur_sub = df.dropna(subset=["duration_min"]).copy()
    dur_bins   = [0, 1, 5, 15, 60, 240, float("inf")]
    dur_labels = ["< 1 min", "1–5 min", "5–15 min", "15–60 min", "1–4 h", "> 4 h"]
    dur_sub["dur_bucket"] = pd.cut(dur_sub["duration_min"], bins=dur_bins, labels=dur_labels, right=False)
    duration_buckets = []
    for i, (label, g) in enumerate(dur_sub.groupby("dur_bucket", observed=True)):
        duration_buckets.append({
            "bucket": str(label),
            "bucket_order": i,
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(float(g["pnl"].sum()), 2),
            "profit_factor": _safe_pf(g["pnl"]),
        })

    # ── Section 15 : Buckets RR ───────────────────────────────────────────────
    rr_sub2 = df.dropna(subset=["rr_actual"]).copy()
    rr_sub2 = rr_sub2[rr_sub2["rr_actual"].between(0, 20)]
    rr_bins   = [0, 0.5, 1.0, 1.5, 2.0, 3.0, float("inf")]
    rr_labels = ["< 0.5", "0.5–1.0", "1.0–1.5", "1.5–2.0", "2.0–3.0", "> 3.0"]
    rr_sub2["rr_bucket"] = pd.cut(rr_sub2["rr_actual"], bins=rr_bins, labels=rr_labels, right=False)
    rr_buckets = []
    for i, (label, g) in enumerate(rr_sub2.groupby("rr_bucket", observed=True)):
        rr_buckets.append({
            "bucket": str(label),
            "bucket_order": i,
            "trades": int(len(g)),
            "win_rate": round(float(g["win"].mean()), 4),
            "pnl_total": round(float(g["pnl"].sum()), 2),
        })

    # ── Section 16 : Croisement stratégie × session ───────────────────────────
    pivot = df.pivot_table(
        values="pnl", index="strategy", columns="session",
        aggfunc="sum", fill_value=0,
    )
    strategy_x_session = []
    for strat in pivot.index:
        for sess in pivot.columns:
            strategy_x_session.append({
                "strategy_name": str(strat),
                "session_name": str(sess),
                "pnl_total": round(float(pivot.loc[strat, sess]), 2),
            })

    return {
        "meta": {
            "generated_at": now,
            "source": os.path.basename(csv_path),
            "total_trades": int(len(df)),
            "period_start": str(df["open_time"].min().date()),
            "period_end": str(df["open_time"].max().date()),
        },
        "summary": summary,
        "by_strategy": by_strategy,
        "by_setup_type": by_setup,
        "by_pair": by_pair,
        "by_direction": by_direction,
        "by_session": by_session,
        "by_hour": by_hour,
        "by_weekday": by_weekday,
        "by_month": by_month,
        "by_close_reason": by_close_reason,
        "atr_quartiles": atr_quartiles,
        "duration_buckets": duration_buckets,
        "rr_buckets": rr_buckets,
        "strategy_x_session": strategy_x_session,
    }
