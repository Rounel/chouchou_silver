"""
performance_tracker.py
Journal des trades et statistiques de performance.
- Win rate, Profit factor, Drawdown, Expectancy
- Résumés journalier et hebdomadaire
- Export CSV
"""

import csv
import json
import logging
import math
from datetime import datetime, timedelta, timezone

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
from typing import List, Optional
from dataclasses import dataclass, asdict
import os

import config
from trade_executor import Trade

logger = logging.getLogger(__name__)


@dataclass
class Stats:
    total_trades: int
    win_trades: int
    loss_trades: int
    win_rate: float
    profit_factor: float
    total_pnl: float
    max_drawdown: float
    avg_rr: float
    expectancy: float
    best_trade: float
    worst_trade: float
    avg_win: float
    avg_loss: float
    consecutive_wins: int
    consecutive_losses: int
    sharpe_ratio:            float = 0.0
    psr:                     float = 0.0   # Probabilistic Sharpe Ratio (P[SR > 1.0])
    information_coefficient: float = 0.0  # IC Spearman direction→signe PnL
    information_ratio:       float = 0.0  # IR = mean/std × √252
    var_95:                  float = 0.0  # VaR 95% paramétrique ($)
    # ── Métriques étendues (Module 9) ────────────────────────────
    sortino_ratio:           float = 0.0  # pénalise uniquement la volatilité négative
    calmar_ratio:            float = 0.0  # CAGR / max drawdown — survie long terme
    recovery_factor:         float = 0.0  # total_pnl / max_drawdown — efficacité capital
    k_ratio:                 float = 0.0  # pente / std_error courbe de capital (stabilité)


class PerformanceTracker:
    """Suivi complet des performances."""

    # Schéma complet — 25 colonnes
    _CSV_HEADER = [
        "id", "pair", "direction", "entry", "stop_loss", "take_profit",
        "lot_size", "open_time", "close_time", "close_price",
        "pnl", "strategy", "setup_type",
        "session", "regime", "atr_entry",
        "timetp_triggered", "timesl_triggered", "close_reason",
        "inverted", "invert_reason",
        "midpoint_sl_triggered", "take_profit_original",
        "dynamic_tp_tier", "rr_planned",
    ]

    def __init__(self):
        self.log_file   = config.LOG_FILE
        self.stats_file = config.STATS_FILE
        self.trades: List[Trade] = []
        self._migrate_csv_header()
        self._load_history()

    # ──────────────────────────────────────────
    # ENREGISTREMENT
    # ──────────────────────────────────────────

    def record_trade(self, trade: Trade):
        """Enregistre un trade fermé dans le journal."""
        if trade.status != "closed":
            return

        self.trades.append(trade)
        self._append_csv(trade)
        self._save_stats()
        logger.info(f"[Tracker] Trade enregistré : {trade.id} | PnL={trade.pnl}$")

    def _migrate_csv_header(self):
        """
        Si le fichier CSV existe avec un en-tête incomplet (< 19 colonnes),
        réécrit le fichier avec le bon en-tête et complète les anciennes lignes
        avec des champs vides. S'exécute une seule fois au démarrage.
        """
        if not os.path.exists(self.log_file):
            return
        n = len(self._CSV_HEADER)
        try:
            with open(self.log_file, "r", newline="", encoding="utf-8") as f:
                reader = csv.reader(f)
                rows = list(reader)
            if not rows:
                return
            if rows[0] == self._CSV_HEADER:
                return  # déjà à jour
            # Réécriture avec en-tête corrigé et padding des lignes courtes
            new_rows = [self._CSV_HEADER]
            for row in rows[1:]:
                padded = (row + [""] * n)[:n]
                new_rows.append(padded)
            with open(self.log_file, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerows(new_rows)
            logger.info(f"[Tracker] CSV migré vers le schéma 25 colonnes ({len(new_rows)-1} trades)")
        except Exception as e:
            logger.warning(f"[Tracker] Migration CSV échouée (non bloquant) : {e}")

    def _append_csv(self, trade: Trade):
        file_exists = os.path.exists(self.log_file)
        with open(self.log_file, "a", newline="") as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(self._CSV_HEADER)
            writer.writerow([
                trade.id, trade.pair, trade.direction,
                trade.entry, trade.stop_loss, trade.take_profit,
                trade.lot_size,
                trade.open_time.isoformat() if trade.open_time else "",
                trade.close_time.isoformat() if trade.close_time else "",
                trade.close_price, trade.pnl,
                trade.strategy, trade.setup_type,
                getattr(trade, "session",          ""),
                getattr(trade, "regime",           ""),
                getattr(trade, "atr_entry",        0.0),
                getattr(trade, "timetp_triggered", False),
                getattr(trade, "timesl_triggered", False),
                getattr(trade, "close_reason",     ""),
                getattr(trade, "inverted",               False),
                getattr(trade, "invert_reason",          ""),
                getattr(trade, "midpoint_sl_triggered",  False),
                getattr(trade, "take_profit_original",   0.0),
                getattr(trade, "dynamic_tp_tier",        0),
                getattr(trade, "rr_planned",             0.0),
            ])

    # ──────────────────────────────────────────
    # CALCUL DES STATS
    # ──────────────────────────────────────────

    def calculate_stats(self, trades: Optional[List[Trade]] = None) -> Stats:
        trades = trades or self.trades
        closed = [t for t in trades if t.status == "closed" and t.pnl is not None]

        if not closed:
            return Stats(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)

        wins  = [t for t in closed if t.pnl > 0]
        losses = [t for t in closed if t.pnl <= 0]

        total_pnl  = sum(t.pnl for t in closed)
        gross_win  = sum(t.pnl for t in wins) if wins else 0
        gross_loss = abs(sum(t.pnl for t in losses)) if losses else 1

        win_rate = len(wins) / len(closed) * 100 if closed else 0
        profit_factor = gross_win / gross_loss if gross_loss else float("inf")

        avg_win  = gross_win / len(wins)   if wins   else 0
        avg_loss = gross_loss / len(losses) if losses else 0
        expectancy = (win_rate / 100 * avg_win) - ((1 - win_rate / 100) * avg_loss)

        # Drawdown max
        running_pnl = 0
        peak = 0
        max_dd = 0
        for t in closed:
            running_pnl += t.pnl
            if running_pnl > peak:
                peak = running_pnl
            dd = peak - running_pnl
            if dd > max_dd:
                max_dd = dd

        # RR moyen
        rr_list = []
        for t in closed:
            sl_dist = abs(t.entry - t.stop_loss)
            tp_dist = abs(t.take_profit - t.entry)
            if sl_dist:
                rr_list.append(tp_dist / sl_dist)
        avg_rr = sum(rr_list) / len(rr_list) if rr_list else 0

        # Consécutifs
        max_consec_wins = max_consec_losses = 0
        cur_wins = cur_losses = 0
        for t in closed:
            if t.pnl > 0:
                cur_wins += 1
                cur_losses = 0
                max_consec_wins = max(max_consec_wins, cur_wins)
            else:
                cur_losses += 1
                cur_wins = 0
                max_consec_losses = max(max_consec_losses, cur_losses)

        pnl_series = [t.pnl for t in closed]
        sharpe = self._sharpe(pnl_series)
        psr    = self._psr(pnl_series, sr_benchmark=1.0)

        ic  = self._information_coefficient(closed)
        ir  = self._information_ratio(pnl_series)
        var = self._var_95(pnl_series)

        # Métriques étendues (activées par défaut — pures analytics)
        sortino   = 0.0
        calmar    = 0.0
        recovery  = 0.0
        k_ratio   = 0.0
        if getattr(config, "PERF_EXTENDED_METRICS_ENABLED", True):
            sortino  = self._sortino(pnl_series)
            calmar   = self._calmar(pnl_series, max_dd)
            recovery = self._recovery_factor(total_pnl, max_dd)
            k_ratio  = self._k_ratio(pnl_series)

        return Stats(
            total_trades=len(closed),
            win_trades=len(wins),
            loss_trades=len(losses),
            win_rate=round(win_rate, 1),
            profit_factor=round(profit_factor, 2),
            total_pnl=round(total_pnl, 2),
            max_drawdown=round(max_dd, 2),
            avg_rr=round(avg_rr, 2),
            expectancy=round(expectancy, 2),
            best_trade=round(max((t.pnl for t in closed), default=0), 2),
            worst_trade=round(min((t.pnl for t in closed), default=0), 2),
            avg_win=round(avg_win, 2),
            avg_loss=round(avg_loss, 2),
            consecutive_wins=max_consec_wins,
            consecutive_losses=max_consec_losses,
            sharpe_ratio=round(sharpe, 3),
            psr=round(psr, 3),
            information_coefficient=round(ic, 4),
            information_ratio=round(ir, 3),
            var_95=round(var, 2),
            sortino_ratio=round(sortino, 3),
            calmar_ratio=round(calmar, 3),
            recovery_factor=round(recovery, 3),
            k_ratio=round(k_ratio, 4),
        )

    # ──────────────────────────────────────────
    # MÉTRIQUES QUANT
    # ──────────────────────────────────────────

    # ──────────────────────────────────────────
    # MÉTRIQUES ÉTENDUES (Module 9)
    # ──────────────────────────────────────────

    @staticmethod
    def _sortino(pnl_list: list) -> float:
        """Sortino = mean(PnL) / std(PnL négatifs seulement) × √252."""
        arr = [x for x in pnl_list if x is not None]
        if len(arr) < 2:
            return 0.0
        mu       = sum(arr) / len(arr)
        neg_only = [x for x in arr if x < 0]
        if not neg_only:
            return 0.0
        down_std = (sum(x ** 2 for x in neg_only) / len(neg_only)) ** 0.5
        return (mu / down_std * (252 ** 0.5)) if down_std > 0 else 0.0

    @staticmethod
    def _calmar(pnl_list: list, max_dd: float) -> float:
        """Calmar = CAGR_approximatif / |max_drawdown|."""
        if max_dd == 0 or len(pnl_list) < 2:
            return 0.0
        n         = len(pnl_list)
        total_ret = sum(pnl_list)
        # CAGR proxy : (1 + cumul_ret/|max_dd|)^(252/n) - 1
        # On normalise le cumul par le max_dd pour une unité relative
        base      = 1.0 + (total_ret / abs(max_dd)) if max_dd != 0 else 1.0
        if base <= 0:
            return 0.0
        cagr = base ** (252.0 / max(n, 1)) - 1.0
        return cagr / abs(max_dd) if max_dd != 0 else 0.0

    @staticmethod
    def _recovery_factor(total_pnl: float, max_dd: float) -> float:
        """Recovery Factor = profit_total / max_drawdown."""
        return round(total_pnl / abs(max_dd), 3) if max_dd != 0 else 0.0

    @staticmethod
    def _k_ratio(pnl_list: list) -> float:
        """
        K-Ratio = pente de la régression linéaire de la courbe de capital
                  divisée par son écart-type.
        Mesure la stabilité de la croissance : valeurs élevées = équité lisse.
        """
        arr = [x for x in pnl_list if x is not None]
        n   = len(arr)
        if n < 4:
            return 0.0

        # Courbe de capital cumulée
        equity = []
        cum = 0.0
        for v in arr:
            cum += v
            equity.append(cum)

        # Régression linéaire manuelle (pas de numpy requis)
        xs   = list(range(n))
        xm   = sum(xs) / n
        ym   = sum(equity) / n
        ss_xx = sum((x - xm) ** 2 for x in xs)
        ss_xy = sum((xs[i] - xm) * (equity[i] - ym) for i in range(n))

        if ss_xx == 0:
            return 0.0

        slope = ss_xy / ss_xx
        intercept = ym - slope * xm
        residuals = [equity[i] - (slope * xs[i] + intercept) for i in range(n)]
        se = (sum(r ** 2 for r in residuals) / max(n - 2, 1)) ** 0.5
        return (slope / se) if se > 0 else 0.0

    def session_breakdown(self, trades: Optional[List[Trade]] = None) -> dict:
        """
        Décompose les performances par session (London, NY, Asian, Pacific).
        Utilise le champ trade.session déjà rempli par le bot.
        Returns:
            {session: {"win_rate": float, "profit_factor": float, "count": int, "pnl": float}}
        """
        source = trades or [t for t in self.trades if t.status == "closed" and t.pnl is not None]
        result: dict = {}
        for t in source:
            sess = getattr(t, "session", "") or "unknown"
            if sess not in result:
                result[sess] = {"wins": 0, "losses": 0, "gross_win": 0.0, "gross_loss": 0.0}
            if t.pnl > 0:
                result[sess]["wins"]      += 1
                result[sess]["gross_win"] += t.pnl
            else:
                result[sess]["losses"]     += 1
                result[sess]["gross_loss"] += abs(t.pnl)

        breakdown = {}
        for sess, d in result.items():
            total = d["wins"] + d["losses"]
            gl    = d["gross_loss"] if d["gross_loss"] > 0 else 1
            breakdown[sess] = {
                "count":         total,
                "win_rate":      round(d["wins"] / total * 100, 1) if total > 0 else 0.0,
                "profit_factor": round(d["gross_win"] / gl, 2),
                "pnl":           round(d["gross_win"] - d["gross_loss"], 2),
            }
        return breakdown

    def strategy_attribution(self, trades: Optional[List[Trade]] = None) -> dict:
        """
        Décompose les performances par stratégie.
        Returns:
            {strategy: {"win_rate": float, "profit_factor": float, "count": int, "pnl": float}}
        """
        source = trades or [t for t in self.trades if t.status == "closed" and t.pnl is not None]
        result: dict = {}
        for t in source:
            strat = getattr(t, "strategy", "") or "unknown"
            if strat not in result:
                result[strat] = {"wins": 0, "losses": 0, "gross_win": 0.0, "gross_loss": 0.0}
            if t.pnl > 0:
                result[strat]["wins"]      += 1
                result[strat]["gross_win"] += t.pnl
            else:
                result[strat]["losses"]     += 1
                result[strat]["gross_loss"] += abs(t.pnl)

        attribution = {}
        for strat, d in result.items():
            total = d["wins"] + d["losses"]
            gl    = d["gross_loss"] if d["gross_loss"] > 0 else 1
            attribution[strat] = {
                "count":         total,
                "win_rate":      round(d["wins"] / total * 100, 1) if total > 0 else 0.0,
                "profit_factor": round(d["gross_win"] / gl, 2),
                "pnl":           round(d["gross_win"] - d["gross_loss"], 2),
            }
        return attribution

    # ──────────────────────────────────────────
    # MÉTRIQUES QUANT (existantes)
    # ──────────────────────────────────────────

    @staticmethod
    def _information_coefficient(trades: list) -> float:
        """
        IC = corrélation de Spearman entre direction prédite (+1 buy / -1 sell)
        et signe du PnL (+1 win / -1 loss). Calcul manuel sans scipy.
        """
        if len(trades) < 5:
            return 0.0

        predicted = [1 if t.direction == "buy" else -1 for t in trades]
        actual    = [1 if t.pnl > 0 else -1 for t in trades]

        def _rank(lst):
            sorted_idx = sorted(range(len(lst)), key=lambda i: lst[i])
            ranks = [0.0] * len(lst)
            i = 0
            while i < len(sorted_idx):
                j = i
                while j < len(sorted_idx) - 1 and lst[sorted_idx[j]] == lst[sorted_idx[j+1]]:
                    j += 1
                avg_rank = (i + j) / 2 + 1
                for k in range(i, j + 1):
                    ranks[sorted_idx[k]] = avg_rank
                i = j + 1
            return ranks

        rp = _rank(predicted)
        ra = _rank(actual)
        n  = len(trades)
        d2 = sum((rp[i] - ra[i]) ** 2 for i in range(n))
        return 1 - (6 * d2) / (n * (n ** 2 - 1))

    @staticmethod
    def _information_ratio(pnl_list: list) -> float:
        """IR = mean(PnL) / std(PnL) × √252."""
        arr = [x for x in pnl_list if x is not None]
        if len(arr) < 2:
            return 0.0
        mu  = sum(arr) / len(arr)
        std = (sum((x - mu) ** 2 for x in arr) / (len(arr) - 1)) ** 0.5
        return (mu / std * (252 ** 0.5)) if std != 0 else 0.0

    @staticmethod
    def _var_95(pnl_list: list) -> float:
        """VaR 95% paramétrique : |E(R) - 1.645 × σ(R)| en dollars."""
        arr = [x for x in pnl_list if x is not None]
        if len(arr) < 5:
            return 0.0
        mu  = sum(arr) / len(arr)
        std = (sum((x - mu) ** 2 for x in arr) / (len(arr) - 1)) ** 0.5
        return abs(mu - 1.645 * std)

    def format_quant_stats(self) -> str:
        """Retourne un résumé des métriques quantitatives formaté."""
        stats = self.calculate_stats()
        ic_icon  = "✅" if stats.information_coefficient > 0.05 else ("⚠️" if stats.information_coefficient > 0 else "❌")
        ir_icon  = "✅" if stats.information_ratio > 0.5 else ("⚠️" if stats.information_ratio > 0 else "❌")
        return (
            f"📐 *Métriques Quant*\n\n"
            f"{ic_icon} IC (prédiction→résultat) : `{stats.information_coefficient:.4f}`\n"
            f"{ir_icon} IR (Information Ratio) : `{stats.information_ratio:.3f}`\n"
            f"⚠️ VaR 95% : `{stats.var_95:.2f}$`\n"
            f"🔢 Trades analysés : `{stats.total_trades}`"
        )

    # ──────────────────────────────────────────
    # PSR — Probabilistic Sharpe Ratio (Strauss)
    # ──────────────────────────────────────────

    @staticmethod
    def _sharpe(pnl_list: list, periods_per_year: int = 252) -> float:
        """Sharpe annualisé sur série de PnL par trade."""
        if len(pnl_list) < 2:
            return 0.0
        arr  = [x for x in pnl_list if x is not None]
        mu   = sum(arr) / len(arr)
        std  = (sum((x - mu) ** 2 for x in arr) / (len(arr) - 1)) ** 0.5
        if std == 0:
            return 0.0
        return (mu / std) * (periods_per_year ** 0.5)

    @staticmethod
    def _psr(pnl_list: list, sr_benchmark: float = 1.0) -> float:
        """
        Probabilistic Sharpe Ratio de Bailey & Lopez de Prado.
        Retourne P(SR_réel > sr_benchmark) en [0, 1].

        PSR = Φ( (SR_hat - SR*) * sqrt(T-1)
                  / sqrt(1 - skew*SR_hat + (kurt-1)/4 * SR_hat²) )
        """
        arr = [x for x in pnl_list if x is not None]
        T   = len(arr)
        if T < 4:
            return 0.0

        mu  = sum(arr) / T
        std = (sum((x - mu) ** 2 for x in arr) / (T - 1)) ** 0.5
        if std == 0:
            return 0.0

        sr_hat = mu / std  # Sharpe non annualisé (trade-par-trade)

        # Moments centré-réduits
        skew = sum(((x - mu) / std) ** 3 for x in arr) / T
        kurt = sum(((x - mu) / std) ** 4 for x in arr) / T  # kurtosis brut

        denom = (1 - skew * sr_hat + (kurt - 1) / 4 * sr_hat ** 2) ** 0.5
        if denom <= 0:
            return 0.0

        z = (sr_hat - sr_benchmark) * ((T - 1) ** 0.5) / denom

        # Φ(z) — CDF normale standard (approximation de Abramowitz & Stegun)
        def _phi(z):
            if z < -6:
                return 0.0
            if z > 6:
                return 1.0
            a1, a2, a3, a4, a5 = 0.319381530, -0.356563782, 1.781477937, -1.821255978, 1.330274429
            k = 1.0 / (1.0 + 0.2316419 * abs(z))
            poly = k * (a1 + k * (a2 + k * (a3 + k * (a4 + k * a5))))
            pdf  = math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)
            p    = 1.0 - pdf * poly
            return p if z >= 0 else 1.0 - p

        return _phi(z)

    def _save_stats(self):
        stats = self.calculate_stats()
        with open(self.stats_file, "w") as f:
            json.dump(
                {k: v for k, v in stats.__dict__.items()},
                f, indent=2
            )

    def _load_history(self):
        if not os.path.exists(self.log_file):
            return
        try:
            with open(self.log_file, "r") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    t = Trade(
                        id=row["id"], pair=row["pair"],
                        direction=row["direction"],
                        entry=float(row["entry"]),
                        stop_loss=float(row["stop_loss"]),
                        take_profit=float(row["take_profit"]),
                        lot_size=float(row["lot_size"]),
                        open_time=datetime.fromisoformat(row["open_time"]) if row["open_time"] else _utcnow(),
                        close_time=datetime.fromisoformat(row["close_time"]) if row["close_time"] else None,
                        close_price=float(row["close_price"]) if row["close_price"] else None,
                        pnl=float(row["pnl"]) if row["pnl"] else None,
                        status="closed",
                        strategy=row.get("strategy", ""),
                        setup_type=row.get("setup_type", ""),
                        session=row.get("session", ""),
                        regime=row.get("regime", ""),
                        atr_entry=float(row["atr_entry"]) if row.get("atr_entry") else 0.0,
                        timetp_triggered=row.get("timetp_triggered", "False") == "True",
                        timesl_triggered=row.get("timesl_triggered", "False") == "True",
                        close_reason=row.get("close_reason", ""),
                        inverted=row.get("inverted", "False") == "True",
                        invert_reason=row.get("invert_reason", ""),
                        midpoint_sl_triggered=row.get("midpoint_sl_triggered", "False") == "True",
                        take_profit_original=float(row.get("take_profit_original", 0) or 0),
                        dynamic_tp_tier=int(row.get("dynamic_tp_tier", 0) or 0),
                        rr_planned=float(row.get("rr_planned", 0) or 0),
                    )
                    self.trades.append(t)
            logger.info(f"[Tracker] {len(self.trades)} trades chargés depuis historique")
        except Exception as e:
            logger.warning(f"[Tracker] Erreur chargement historique : {e}")

    # ──────────────────────────────────────────
    # RÉSUMÉS TELEGRAM
    # ──────────────────────────────────────────

    def format_trade_notification(self, trade: Trade, opened: bool = True) -> str:
        icon = "📈" if trade.direction == "buy" else "📉"
        action = "OUVERT" if opened else "FERMÉ"
        lines = [
            f"{icon} *Trade {action}*",
            f"🔑 ID : `{trade.id}`",
            f"💱 Paire : `{trade.pair}`",
            f"📍 Direction : `{trade.direction.upper()}`",
            f"💰 Entrée : `{trade.entry}`",
            f"🛑 SL : `{trade.stop_loss}`",
            f"🎯 TP : `{trade.take_profit}`",
            f"📦 Lots : `{trade.lot_size}`",
            f"⚡ Stratégie : `{trade.strategy}` ({trade.setup_type})",
        ]
        if not opened and trade.pnl is not None:
            pnl_icon = "✅" if trade.pnl > 0 else "❌"
            lines.append(f"{pnl_icon} PnL : `{trade.pnl:+.2f}$`")
        return "\n".join(lines)

    def format_daily_summary(self) -> str:
        today = _utcnow().date()
        today_trades = [
            t for t in self.trades
            if t.close_time and t.close_time.date() == today
        ]
        stats = self.calculate_stats(today_trades)
        return (
            f"📊 *Résumé journalier — {today}*\n\n"
            f"🔢 Trades : {stats.total_trades}\n"
            f"✅ Gains : {stats.win_trades} | ❌ Pertes : {stats.loss_trades}\n"
            f"🎯 Win Rate : {stats.win_rate}%\n"
            f"💰 PnL : {stats.total_pnl:+.2f}$\n"
            f"📉 Max Drawdown : {stats.max_drawdown:.2f}$\n"
            f"🔁 Profit Factor : {stats.profit_factor}"
        )

    def format_weekly_summary(self) -> str:
        week_ago = _utcnow() - timedelta(days=7)
        week_trades = [
            t for t in self.trades
            if t.close_time and t.close_time >= week_ago
        ]
        stats = self.calculate_stats(week_trades)
        return (
            f"📊 *Résumé hebdomadaire*\n\n"
            f"🔢 Trades : {stats.total_trades}\n"
            f"✅ Win Rate : {stats.win_rate}%\n"
            f"💰 PnL Total : {stats.total_pnl:+.2f}$\n"
            f"📉 Max DD : {stats.max_drawdown:.2f}$\n"
            f"🔁 Profit Factor : {stats.profit_factor}\n"
            f"📐 RR Moyen : {stats.avg_rr}\n"
            f"🏆 Meilleur trade : +{stats.best_trade}$\n"
            f"💔 Pire trade : {stats.worst_trade}$\n"
            f"📊 Expectancy : {stats.expectancy:.2f}$"
        )

    def format_full_stats(self) -> str:
        stats = self.calculate_stats()
        psr_icon = "✅" if stats.psr >= 0.95 else ("⚠️" if stats.psr >= 0.75 else "❌")
        sr_icon  = "✅" if stats.sharpe_ratio >= 1.0 else ("⚠️" if stats.sharpe_ratio >= 0.5 else "❌")
        return (
            f"📈 *Statistiques globales*\n\n"
            f"🔢 Total trades : {stats.total_trades}\n"
            f"✅ Gagnants : {stats.win_trades} ({stats.win_rate}%)\n"
            f"❌ Perdants : {stats.loss_trades}\n"
            f"💰 PnL Total : {stats.total_pnl:+.2f}$\n"
            f"🔁 Profit Factor : {stats.profit_factor}\n"
            f"📐 RR Moyen : {stats.avg_rr}\n"
            f"📊 Expectancy : {stats.expectancy:.2f}$\n"
            f"📉 Max Drawdown : {stats.max_drawdown:.2f}$\n"
            f"🏆 Meilleur : +{stats.best_trade}$\n"
            f"💔 Pire : {stats.worst_trade}$\n"
            f"🔥 Série gains : {stats.consecutive_wins}\n"
            f"❄️ Série pertes : {stats.consecutive_losses}\n"
            f"{sr_icon} Sharpe : {stats.sharpe_ratio}\n"
            f"{psr_icon} PSR (P[SR>1]) : {stats.psr*100:.1f}%"
        )
