"""
analyse_journal.py
Analyse complète de trades_journal.csv → rapport Markdown.

Usage :
    python analyse_journal.py
    python analyse_journal.py --csv mon_journal.csv --out rapport.md
"""

import argparse
import math
import os
import sys
from datetime import datetime, timezone

# Force UTF-8 output on Windows consoles (avoids UnicodeEncodeError for →, ✅, etc.)
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

import numpy as np
import pandas as pd


# ─────────────────────────────────────────────────────────────────────────────
# PARAMÈTRES PAR DÉFAUT
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_CSV = "trades_journal.csv"
DEFAULT_OUT = "rapport_journal.md"

# Sessions ICT (heure UTC)
SESSION_MAP = {
    range( 0,  7): "asian",
    range( 7, 13): "london",
    range(13, 16): "overlap",
    range(16, 21): "new_york",
    range(21, 24): "off_hours",
}

WEEKDAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _session_from_hour(h: int) -> str:
    for r, name in SESSION_MAP.items():
        if h in r:
            return name
    return "off_hours"


def _pf(series: pd.Series) -> float:
    """Profit Factor d'une série de PnL."""
    wins   = series[series > 0].sum()
    losses = abs(series[series <= 0].sum())
    return round(wins / losses, 2) if losses > 0 else float("nan")


def _expectancy(series: pd.Series) -> float:
    if len(series) == 0:
        return 0.0
    wins   = series[series > 0]
    losses = series[series <= 0]
    wr     = len(wins) / len(series)
    aw     = wins.mean()   if len(wins)   > 0 else 0.0
    al     = abs(losses.mean()) if len(losses) > 0 else 0.0
    return round(wr * aw - (1 - wr) * al, 2)


def _max_drawdown(equity: pd.Series) -> float:
    rolling_max = equity.cummax()
    dd = equity - rolling_max
    return round(dd.min(), 2)


def _sharpe(series: pd.Series) -> float:
    if len(series) < 2:
        return 0.0
    mu  = series.mean()
    std = series.std(ddof=1)
    return round((mu / std) * math.sqrt(252), 3) if std > 0 else 0.0


def _streak(series: pd.Series) -> tuple[int, int]:
    """Retourne (max_wins_consec, max_losses_consec)."""
    max_w = max_l = cur_w = cur_l = 0
    for v in series:
        if v > 0:
            cur_w += 1; cur_l = 0
            max_w = max(max_w, cur_w)
        else:
            cur_l += 1; cur_w = 0
            max_l = max(max_l, cur_l)
    return max_w, max_l


def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _fmt_pnl(v: float) -> str:
    sign = "+" if v >= 0 else ""
    return f"{sign}{v:,.2f} $"


def _flag(pf_val: float) -> str:
    if math.isnan(pf_val):
        return "⚪"
    if pf_val >= 1.5:
        return "✅"
    if pf_val >= 1.0:
        return "⚠️"
    return "❌"


def _strat_table(g: pd.core.groupby.DataFrameGroupBy) -> str:
    """Génère un tableau Markdown à partir d'un groupby."""
    rows = []
    for name, grp in g:
        trades  = len(grp)
        wr      = grp["win"].mean()
        pnl_tot = grp["pnl"].sum()
        pf_val  = _pf(grp["pnl"])
        exp     = _expectancy(grp["pnl"])
        avg_w   = grp.loc[grp["win"],  "pnl"].mean() if grp["win"].any()  else 0.0
        avg_l   = grp.loc[~grp["win"], "pnl"].mean() if (~grp["win"]).any() else 0.0
        rows.append((name, trades, wr, pnl_tot, pf_val, exp, avg_w, avg_l))

    rows.sort(key=lambda r: r[3], reverse=True)

    lines = [
        "| Nom | Trades | WR | PnL total | PF | Expect. | Avg win | Avg loss |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, trades, wr, pnl_tot, pf_val, exp, avg_w, avg_l in rows:
        flag = _flag(pf_val)
        pf_str = f"{pf_val:.2f}" if not math.isnan(pf_val) else "—"
        lines.append(
            f"| `{name}` | {trades} | {_pct(wr)} | {_fmt_pnl(pnl_tot)} "
            f"| {flag} {pf_str} | {_fmt_pnl(exp)} | {_fmt_pnl(avg_w)} | {_fmt_pnl(avg_l)} |"
        )
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# CHARGEMENT ET PRÉPARATION
# ─────────────────────────────────────────────────────────────────────────────

def load(csv_path: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path)

    df["open_time"]  = pd.to_datetime(df["open_time"],  errors="coerce")
    df["close_time"] = pd.to_datetime(df["close_time"], errors="coerce")
    df["pnl"]        = pd.to_numeric(df["pnl"],         errors="coerce")
    df["entry"]      = pd.to_numeric(df["entry"],       errors="coerce")
    df["stop_loss"]  = pd.to_numeric(df["stop_loss"],   errors="coerce")
    df["take_profit"]= pd.to_numeric(df["take_profit"], errors="coerce")
    df["close_price"]= pd.to_numeric(df["close_price"], errors="coerce")

    df = df.dropna(subset=["pnl", "open_time"])

    df["win"]          = df["pnl"] > 0
    df["duration_min"] = (df["close_time"] - df["open_time"]).dt.total_seconds() / 60
    df["hour_utc"]     = df["open_time"].dt.hour
    df["weekday"]      = df["open_time"].dt.day_name()
    df["month"]        = df["open_time"].dt.to_period("M").astype(str)
    df["sl_dist"]      = (df["entry"] - df["stop_loss"]).abs()
    df["rr_actual"]    = (df["close_price"] - df["entry"]).abs() / df["sl_dist"].replace(0, np.nan)

    # Session depuis l'heure UTC (colonne existante prioritaire)
    if "session" not in df.columns or df["session"].eq("").all():
        df["session"] = df["hour_utc"].map(_session_from_hour)

    # Colonnes optionnelles (nouvelles — absentes sur l'ancien CSV)
    for col, default in [
        ("regime",               ""),
        ("atr_entry",            0.0),
        ("timetp_triggered",     False),
        ("timesl_triggered",     False),
        ("close_reason",         ""),
        ("inverted",             False),
        ("invert_reason",        ""),
        ("midpoint_sl_triggered",False),
        ("take_profit_original", 0.0),
        ("dynamic_tp_tier",      0),
        ("rr_planned",           0.0),
    ]:
        if col not in df.columns:
            df[col] = default

    df["timetp_triggered"]      = df["timetp_triggered"].astype(str).str.lower().eq("true")
    df["timesl_triggered"]      = df["timesl_triggered"].astype(str).str.lower().eq("true")
    df["midpoint_sl_triggered"] = df["midpoint_sl_triggered"].astype(str).str.lower().eq("true")
    df["inverted"]              = df["inverted"].astype(str).str.lower().eq("true")
    df["atr_entry"]             = pd.to_numeric(df["atr_entry"],            errors="coerce").fillna(0.0)
    df["take_profit_original"]  = pd.to_numeric(df["take_profit_original"], errors="coerce").fillna(0.0)
    df["rr_planned"]            = pd.to_numeric(df["rr_planned"],           errors="coerce").fillna(0.0)
    df["dynamic_tp_tier"]       = pd.to_numeric(df["dynamic_tp_tier"],      errors="coerce").fillna(0).astype(int)

    return df


# ─────────────────────────────────────────────────────────────────────────────
# SECTIONS DU RAPPORT
# ─────────────────────────────────────────────────────────────────────────────

def section_resume(df: pd.DataFrame) -> str:
    df_s    = df.sort_values("close_time")
    equity  = df_s["pnl"].cumsum()
    max_dd  = _max_drawdown(equity)
    streak_w, streak_l = _streak(df_s["pnl"])

    wins   = df[df["win"]]
    losses = df[~df["win"]]

    lines = [
        "## 1. Résumé global\n",
        f"| Métrique | Valeur |",
        f"|---|---|",
        f"| Trades totaux | **{len(df):,}** |",
        f"| Gagnants | {len(wins):,} ({_pct(df['win'].mean())}) |",
        f"| Perdants | {len(losses):,} ({_pct((~df['win']).mean())}) |",
        f"| PnL total | **{_fmt_pnl(df['pnl'].sum())}** |",
        f"| Profit Factor | **{_pf(df['pnl'])}** |",
        f"| Expectancy | {_fmt_pnl(_expectancy(df['pnl']))} / trade |",
        f"| Avg win | {_fmt_pnl(wins['pnl'].mean() if len(wins) > 0 else 0)} |",
        f"| Avg loss | {_fmt_pnl(losses['pnl'].mean() if len(losses) > 0 else 0)} |",
        f"| Meilleur trade | {_fmt_pnl(df['pnl'].max())} |",
        f"| Pire trade | {_fmt_pnl(df['pnl'].min())} |",
        f"| Drawdown max | {_fmt_pnl(max_dd)} |",
        f"| Sharpe (trade) | {_sharpe(df['pnl'])} |",
        f"| Série win max | {streak_w} |",
        f"| Série loss max | {streak_l} |",
        f"| Durée moy. win | {wins['duration_min'].mean():.1f} min |" if len(wins) > 0 else "",
        f"| Durée moy. loss | {losses['duration_min'].mean():.1f} min |" if len(losses) > 0 else "",
        f"| Période | {df['open_time'].min().date()} → {df['open_time'].max().date()} |",
    ]
    return "\n".join(l for l in lines if l)


def section_strategie(df: pd.DataFrame) -> str:
    lines = ["## 2. Par stratégie\n", _strat_table(df.groupby("strategy"))]
    return "\n".join(lines)


def section_setup(df: pd.DataFrame) -> str:
    g = df.groupby("setup_type")
    lines = [
        "## 3. Par setup_type\n",
        "> ✅ PF ≥ 1.5  ⚠️ PF 1.0–1.5  ❌ PF < 1.0\n",
        _strat_table(g),
    ]
    return "\n".join(lines)


def section_paire(df: pd.DataFrame) -> str:
    lines = ["## 4. Par paire\n", _strat_table(df.groupby("pair"))]
    return "\n".join(lines)


def section_direction(df: pd.DataFrame) -> str:
    lines = [
        "## 5. Par direction\n",
        "| Direction | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|",
    ]
    for d, g in df.groupby("direction"):
        lines.append(
            f"| `{d}` | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_session(df: pd.DataFrame) -> str:
    order = ["asian", "london", "overlap", "new_york", "off_hours"]
    lines = [
        "## 6. Par session ICT\n",
        "| Session | Heures UTC | Trades | WR | PnL total | PF |",
        "|---|---|---:|---:|---:|---:|",
    ]
    labels = {
        "asian":     "00–07",
        "london":    "07–13",
        "overlap":   "13–16",
        "new_york":  "16–21",
        "off_hours": "21–24",
    }
    for s in order:
        g = df[df["session"] == s]
        if len(g) == 0:
            continue
        lines.append(
            f"| **{s}** | {labels.get(s, '—')} | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_heure(df: pd.DataFrame) -> str:
    lines = [
        "## 7. Par heure UTC\n",
        "| Heure | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|",
    ]
    g = df.groupby("hour_utc")
    rows = []
    for h, grp in g:
        rows.append((h, len(grp), grp["win"].mean(), grp["pnl"].sum(), _pf(grp["pnl"])))
    rows.sort(key=lambda r: r[3], reverse=True)
    for h, trades, wr, pnl_tot, pf_val in rows:
        lines.append(
            f"| `{h:02d}h` | {trades} | {_pct(wr)} "
            f"| {_fmt_pnl(pnl_tot)} | {_flag(pf_val)} {pf_val} |"
        )
    return "\n".join(lines)


def section_jour_semaine(df: pd.DataFrame) -> str:
    lines = [
        "## 8. Par jour de la semaine\n",
        "| Jour | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|",
    ]
    for d in WEEKDAY_ORDER:
        g = df[df["weekday"] == d]
        if len(g) == 0:
            continue
        lines.append(
            f"| {d} | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_mensuel(df: pd.DataFrame) -> str:
    lines = [
        "## 9. Par mois\n",
        "| Mois | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|",
    ]
    for m, g in sorted(df.groupby("month")):
        lines.append(
            f"| {m} | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_regime(df: pd.DataFrame) -> str:
    has_data = df["regime"].ne("").any()
    lines = ["## 10. Par régime de marché\n"]
    if not has_data:
        lines.append(
            "> ℹ️ Colonne `regime` absente des trades existants — "
            "sera remplie pour les nouveaux trades.\n"
        )
        return "\n".join(lines)
    lines.append(_strat_table(df[df["regime"] != ""].groupby("regime")))
    return "\n".join(lines)


def section_close_reason(df: pd.DataFrame) -> str:
    has_data = df["close_reason"].ne("").any()
    lines = ["## 11. Par raison de clôture\n"]
    if not has_data:
        lines.append(
            "> ℹ️ Colonne `close_reason` absente des trades existants — "
            "sera remplie pour les nouveaux trades.\n"
        )
        return "\n".join(lines)
    lines += [
        "| Raison | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|",
    ]
    for r, g in df[df["close_reason"] != ""].groupby("close_reason"):
        lines.append(
            f"| `{r}` | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_timetp_timesl(df: pd.DataFrame) -> str:
    has_tp = df["timetp_triggered"].any()
    has_sl = df["timesl_triggered"].any()
    lines  = ["## 12. Impact Time-TP / Time-SL\n"]

    if not has_tp and not has_sl:
        lines.append(
            "> ℹ️ Aucun trade avec Time-TP ou Time-SL dans le journal actuel — "
            "sera rempli pour les nouveaux trades.\n"
        )
        return "\n".join(lines)

    for label, col in [("Time-TP", "timetp_triggered"), ("Time-SL", "timesl_triggered")]:
        g_on  = df[df[col] == True]
        g_off = df[df[col] == False]
        if len(g_on) == 0:
            continue
        lines += [
            f"### {label}\n",
            f"| Groupe | Trades | WR | PnL total | PF |",
            f"|---|---:|---:|---:|---:|",
            f"| Déclenché | {len(g_on)} | {_pct(g_on['win'].mean())} "
            f"| {_fmt_pnl(g_on['pnl'].sum())} | {_flag(_pf(g_on['pnl']))} {_pf(g_on['pnl'])} |",
            f"| Non déclenché | {len(g_off)} | {_pct(g_off['win'].mean())} "
            f"| {_fmt_pnl(g_off['pnl'].sum())} | {_flag(_pf(g_off['pnl']))} {_pf(g_off['pnl'])} |\n",
        ]
    return "\n".join(lines)


def section_atr(df: pd.DataFrame) -> str:
    has_data = (df["atr_entry"] > 0).any()
    lines = ["## 13. Corrélation ATR vs PnL\n"]
    if not has_data:
        lines.append(
            "> ℹ️ Colonne `atr_entry` absente des trades existants — "
            "sera remplie pour les nouveaux trades.\n"
        )
        return "\n".join(lines)

    sub = df[df["atr_entry"] > 0].copy()
    corr_pnl = sub["atr_entry"].corr(sub["pnl"])
    corr_win = sub["atr_entry"].corr(sub["win"].astype(float))

    # Quartiles ATR
    sub["atr_q"] = pd.qcut(sub["atr_entry"], q=4, labels=["Q1 (faible)", "Q2", "Q3", "Q4 (fort)"])
    lines += [
        f"- Corrélation ATR ↔ PnL : **{corr_pnl:.3f}**",
        f"- Corrélation ATR ↔ Win Rate : **{corr_win:.3f}**\n",
        "| Quartile ATR | ATR moyen | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for q, g in sub.groupby("atr_q", observed=True):
        lines.append(
            f"| {q} | {g['atr_entry'].mean():.2f} | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_duree(df: pd.DataFrame) -> str:
    sub = df.dropna(subset=["duration_min"])
    lines = [
        "## 14. Durée des trades\n",
        "| Stat | Winners | Losers |",
        "|---|---:|---:|",
    ]
    wins   = sub[sub["win"]]["duration_min"]
    losses = sub[~sub["win"]]["duration_min"]
    for stat, fn in [("Médiane (min)", "median"), ("Moyenne (min)", "mean"),
                     ("P10 (min)", lambda s: s.quantile(0.1)),
                     ("P90 (min)", lambda s: s.quantile(0.9))]:
        if callable(fn):
            wv = fn(wins) if len(wins) > 0 else 0
            lv = fn(losses) if len(losses) > 0 else 0
        else:
            wv = getattr(wins, fn)() if len(wins) > 0 else 0
            lv = getattr(losses, fn)() if len(losses) > 0 else 0
        lines.append(f"| {stat} | {wv:.1f} | {lv:.1f} |")

    # Buckets de durée
    lines += [
        "\n### Répartition par durée\n",
        "| Durée | Trades | WR | PnL total | PF |",
        "|---|---:|---:|---:|---:|",
    ]
    bins   = [0, 1, 5, 15, 60, 240, float("inf")]
    labels = ["< 1 min", "1–5 min", "5–15 min", "15–60 min", "1–4 h", "> 4 h"]
    sub = sub.copy()
    sub["dur_bucket"] = pd.cut(sub["duration_min"], bins=bins, labels=labels, right=False)
    for label, g in sub.groupby("dur_bucket", observed=True):
        lines.append(
            f"| {label} | {len(g)} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(_pf(g['pnl']))} {_pf(g['pnl'])} |"
        )
    return "\n".join(lines)


def section_rr(df: pd.DataFrame) -> str:
    sub = df.dropna(subset=["rr_actual"])
    sub = sub[sub["rr_actual"].between(0, 20)]  # filtrer outliers
    lines = [
        "## 15. RR réalisé\n",
        f"- RR moyen (winners) : **{sub[sub['win']]['rr_actual'].mean():.2f}**",
        f"- RR moyen (losers) : **{sub[~sub['win']]['rr_actual'].mean():.2f}**\n",
        "| Bucket RR | Trades | WR | PnL total |",
        "|---|---:|---:|---:|",
    ]
    bins   = [0, 0.5, 1.0, 1.5, 2.0, 3.0, float("inf")]
    labels = ["< 0.5", "0.5–1.0", "1.0–1.5", "1.5–2.0", "2.0–3.0", "> 3.0"]
    sub = sub.copy()
    sub["rr_bucket"] = pd.cut(sub["rr_actual"], bins=bins, labels=labels, right=False)
    for label, g in sub.groupby("rr_bucket", observed=True):
        lines.append(
            f"| {label} | {len(g)} | {_pct(g['win'].mean())} | {_fmt_pnl(g['pnl'].sum())} |"
        )
    return "\n".join(lines)


def section_strat_session(df: pd.DataFrame) -> str:
    """Croisement stratégie × session."""
    pivot = df.pivot_table(
        values="pnl", index="strategy", columns="session",
        aggfunc="sum", fill_value=0,
    )
    session_order = [s for s in ["asian","london","overlap","new_york","off_hours"] if s in pivot.columns]
    pivot = pivot[session_order]

    lines = [
        "## 16. Croisement stratégie × session (PnL total)\n",
        "| Stratégie | " + " | ".join(session_order) + " | **Total** |",
        "|---|" + "|".join(["---:"] * (len(session_order) + 1)) + "|",
    ]
    for strat, row in pivot.iterrows():
        total = row.sum()
        cells = " | ".join(_fmt_pnl(row[s]) for s in session_order)
        lines.append(f"| `{strat}` | {cells} | **{_fmt_pnl(total)}** |")
    return "\n".join(lines)


def section_strat_setup(df: pd.DataFrame) -> str:
    """Top 5 et bottom 5 setup_type par stratégie."""
    lines = ["## 17. Meilleurs / pires setup_type par stratégie\n"]
    for strat, grp in df.groupby("strategy"):
        sg = grp.groupby("setup_type")["pnl"].sum().sort_values(ascending=False)
        if len(sg) < 2:
            continue
        top    = sg.head(3)
        bottom = sg.tail(3)
        lines.append(f"### `{strat}`\n")
        lines.append("**Top :**")
        for s, v in top.items():
            lines.append(f"- `{s}` → {_fmt_pnl(v)}")
        lines.append("\n**Flop :**")
        for s, v in bottom.items():
            lines.append(f"- `{s}` → {_fmt_pnl(v)}")
        lines.append("")
    return "\n".join(lines)


def section_equity(df: pd.DataFrame) -> str:
    """Résumé de l'equity curve par mois."""
    df_s   = df.sort_values("close_time")
    eq     = df_s["pnl"].cumsum()
    max_dd = _max_drawdown(eq)

    # Drawdown mensuel
    df_s = df_s.copy()
    df_s["equity"] = eq.values
    monthly = df_s.groupby("month")["pnl"].sum()

    lines = [
        "## 18. Equity curve — résumé mensuel\n",
        f"- **PnL final cumulé** : {_fmt_pnl(eq.iloc[-1])}",
        f"- **Drawdown max** : {_fmt_pnl(max_dd)}\n",
        "| Mois | PnL mensuel | Cumulé |",
        "|---|---:|---:|",
    ]
    cumul = 0.0
    for m, v in monthly.items():
        cumul += v
        lines.append(f"| {m} | {_fmt_pnl(v)} | {_fmt_pnl(cumul)} |")
    return "\n".join(lines)


def section_conclusions(df: pd.DataFrame) -> str:
    """Conclusions automatiques basées sur les données."""
    lines = ["## 19. Conclusions & recommandations automatiques\n"]

    # Stratégies rentables vs perdantes
    strat_pnl = df.groupby("strategy")["pnl"].sum()
    good = strat_pnl[strat_pnl > 0].sort_values(ascending=False)
    bad  = strat_pnl[strat_pnl <= 0].sort_values()

    if len(good) > 0:
        lines.append("### ✅ Stratégies rentables\n")
        for s, v in good.items():
            pf_val = _pf(df[df["strategy"] == s]["pnl"])
            lines.append(f"- **`{s}`** : {_fmt_pnl(v)} (PF={pf_val})")
        lines.append("")

    if len(bad) > 0:
        lines.append("### ❌ Stratégies perdantes (à bloquer avec `/stratblock disable`)\n")
        for s, v in bad.items():
            pf_val = _pf(df[df["strategy"] == s]["pnl"])
            lines.append(f"- **`{s}`** : {_fmt_pnl(v)} (PF={pf_val})")
        lines.append("")

    # Setup_types à bloquer
    setup_pf = df.groupby("setup_type").apply(lambda x: _pf(x["pnl"]))
    setup_pnl = df.groupby("setup_type")["pnl"].sum()
    dangerous = setup_pnl[(setup_pnl < -1000) & (setup_pf < 0.7)].sort_values()
    if len(dangerous) > 0:
        lines.append("### 🚫 Setup_types à haut risque (PF < 0.7 et pertes > 1 000 $)\n")
        for s, v in dangerous.items():
            lines.append(f"- `{s}` : {_fmt_pnl(v)} (PF={setup_pf[s]:.2f})")
        lines.append("")

    # Meilleure session
    sess_pnl = df.groupby("session")["pnl"].sum()
    best_sess = sess_pnl.idxmax() if len(sess_pnl) > 0 else "—"
    worst_sess = sess_pnl.idxmin() if len(sess_pnl) > 0 else "—"
    lines.append(f"### 🕐 Sessions\n")
    lines.append(f"- Meilleure session : **{best_sess}** ({_fmt_pnl(sess_pnl.get(best_sess, 0))})")
    lines.append(f"- Pire session : **{worst_sess}** ({_fmt_pnl(sess_pnl.get(worst_sess, 0))})")
    lines.append("")

    # Direction
    dir_pnl = df.groupby("direction")["pnl"].sum()
    lines.append("### 📐 Direction\n")
    for d, v in dir_pnl.items():
        wr = df[df["direction"] == d]["win"].mean()
        lines.append(f"- `{d}` : {_fmt_pnl(v)} (WR={_pct(wr)})")
    lines.append("")

    # Jours
    day_pnl = df.groupby("weekday")["pnl"].sum()
    best_day  = day_pnl.idxmax() if len(day_pnl) > 0 else "—"
    worst_day = day_pnl.idxmin() if len(day_pnl) > 0 else "—"
    lines.append("### 📅 Jours\n")
    lines.append(f"- Meilleur jour : **{best_day}** ({_fmt_pnl(day_pnl.get(best_day, 0))})")
    lines.append(f"- Pire jour : **{worst_day}** ({_fmt_pnl(day_pnl.get(worst_day, 0))})")

    return "\n".join(lines)


def section_inversions(df: pd.DataFrame) -> str:
    lines = ["## 20. Inversions de signal\n"]

    inv     = df[df["inverted"]]
    non_inv = df[~df["inverted"]]

    def _row(label, sub):
        if len(sub) == 0:
            return f"| {label} | 0 | — | — | — | — |"
        wr = sub["win"].mean()
        pf = _pf(sub["pnl"])
        return (
            f"| {label} | {len(sub):,} | {_pct(wr)} | {_fmt_pnl(sub['pnl'].sum())} "
            f"| {_flag(pf)} {pf:.2f} | {sub['pnl'].mean():+.2f} $ |"
        )

    lines.append("| Groupe | Trades | WR | PnL total | PF | Expect. |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    lines.append(_row("Normal (non inversé)", non_inv))
    lines.append(_row("Inversé (toutes raisons)", inv))
    lines.append("")

    if inv.empty:
        lines.append("> ℹ️ Aucun trade inversé dans ce journal.\n")
        return "\n".join(lines)

    # Breakdown par préfixe de raison
    inv2 = inv.copy()
    inv2["reason_prefix"] = inv2["invert_reason"].str.split(":").str[0].fillna("inconnu")
    grp = inv2.groupby("reason_prefix")

    lines.append("### Détail par type d'inversion\n")
    lines.append("| Type | Trades | WR | PnL total | PF | Expect. |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for prefix, g in grp:
        wr = g["win"].mean()
        pf = _pf(g["pnl"])
        lines.append(
            f"| `{prefix}` | {len(g):,} | {_pct(wr)} | {_fmt_pnl(g['pnl'].sum())} "
            f"| {_flag(pf)} {pf:.2f} | {g['pnl'].mean():+.2f} $ |"
        )

    return "\n".join(lines)


def section_rr_planned(df: pd.DataFrame) -> str:
    lines = ["## 21. RR planifié vs résultat\n"]

    valid = df[df["rr_planned"] > 0].copy()
    if valid.empty:
        lines.append("> ℹ️ Aucun trade avec rr_planned dans ce journal.\n")
        return "\n".join(lines)

    corr = valid["rr_planned"].corr(valid["win"].astype(float))
    lines.append(f"- Corrélation RR planifié ↔ Win : **{corr:+.3f}**\n")

    bins   = [0, 1.0, 1.5, 2.0, 3.0, float("inf")]
    labels = ["< 1.0", "1.0–1.5", "1.5–2.0", "2.0–3.0", "> 3.0"]
    valid["rr_bin"] = pd.cut(valid["rr_planned"], bins=bins, labels=labels, right=False)

    lines.append("| Bucket RR planifié | Trades | WR | PnL total | PF |")
    lines.append("|---|---:|---:|---:|---:|")
    for lbl in labels:
        g = valid[valid["rr_bin"] == lbl]
        if g.empty:
            continue
        pf = _pf(g["pnl"])
        lines.append(
            f"| `{lbl}` | {len(g):,} | {_pct(g['win'].mean())} "
            f"| {_fmt_pnl(g['pnl'].sum())} | {_flag(pf)} {pf:.2f} |"
        )

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# ASSEMBLAGE
# ─────────────────────────────────────────────────────────────────────────────

def build_report(df: pd.DataFrame, csv_path: str) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    header = (
        f"# Rapport Journal — TRADO\n\n"
        f"**Généré le** : {now}  \n"
        f"**Source** : `{os.path.basename(csv_path)}`  \n"
        f"**Trades analysés** : {len(df):,}\n\n"
        "---\n"
    )

    sections = [
        section_resume,
        section_strategie,
        section_setup,
        section_paire,
        section_direction,
        section_session,
        section_heure,
        section_jour_semaine,
        section_mensuel,
        section_regime,
        section_close_reason,
        section_timetp_timesl,
        section_atr,
        section_duree,
        section_rr,
        section_strat_session,
        section_strat_setup,
        section_equity,
        section_conclusions,
        section_inversions,
        section_rr_planned,
    ]

    parts = [header]
    for fn in sections:
        try:
            parts.append(fn(df))
        except Exception as exc:
            parts.append(f"## {fn.__name__}\n\n> ⚠️ Erreur : {exc}\n")
        parts.append("\n---\n")

    return "\n\n".join(parts)


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Analyse trades_journal.csv → rapport Markdown")
    parser.add_argument("--csv", default=DEFAULT_CSV, help=f"Chemin du CSV (défaut : {DEFAULT_CSV})")
    parser.add_argument("--out", default=DEFAULT_OUT, help=f"Fichier de sortie (défaut : {DEFAULT_OUT})")
    args = parser.parse_args()

    if not os.path.exists(args.csv):
        print(f"[ERREUR] Fichier introuvable : {args.csv}", file=sys.stderr)
        sys.exit(1)

    print(f"Chargement de {args.csv}…")
    df = load(args.csv)
    print(f"{len(df):,} trades chargés.")

    print("Génération du rapport…")
    report = build_report(df, args.csv)

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"Rapport enregistré → {args.out}")


if __name__ == "__main__":
    main()
