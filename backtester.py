"""
backtester.py
Moteur de backtesting vectorisé intégré au bot.

Principes :
  - Fenêtre glissante (rolling window) → réutilise les stratégies existantes
  - Anti look-ahead prix : signal généré sur df[:i], trade exécuté sur bar i+1
  - Embargo sentiment : le score de sentiment calculé à la bar i n'est
    appliqué qu'à partir de la bar i + sentiment_embargo_bars (défaut=1).
    Simule le délai de traitement réel (~15-30 secondes en production).
  - Coûts de transaction et slippage configurables
  - Métriques complètes : PnL, win rate, Sharpe, max drawdown, profit factor
  - Compatible avec TOUTES les stratégies du bot (même interface StrategySignal)
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# STRUCTURES DE DONNÉES
# ─────────────────────────────────────────────────────────────

@dataclass
class BacktestTrade:
    bar_open:    int
    bar_close:   Optional[int]
    direction:   str
    entry:       float
    stop_loss:   float
    take_profit: float
    close_price: Optional[float] = None
    pnl_pct:     float = 0.0      # PnL en % du capital à l'entrée
    pnl_usd:     float = 0.0
    result:      str   = "open"   # "win" | "loss" | "open"
    strategy:    str   = ""
    setup_type:  str   = ""


@dataclass
class BacktestResult:
    pair:                   str
    timeframe:              str
    strategy:               str
    bars_analyzed:          int
    total_trades:           int
    wins:                   int
    losses:                 int
    win_rate:               float   # en %
    total_pnl_pct:          float   # PnL total en % du capital initial
    total_pnl_usd:          float
    max_drawdown_pct:       float
    profit_factor:          float
    sharpe_ratio:           float
    avg_bars_held:          float
    avg_rr_realized:        float
    initial_balance:        float
    final_balance:          float
    sentiment_embargo_bars: int                  = 1
    trades:                 List[BacktestTrade]  = field(default_factory=list)
    equity_curve:           List[float]          = field(default_factory=list)


# ─────────────────────────────────────────────────────────────
# MOTEUR DE BACKTESTING
# ─────────────────────────────────────────────────────────────

class Backtester:
    """
    Backtest en rolling window — réutilise les stratégies du bot telles quelles.

    Fonctionnement :
    ┌─────────────────────────────────────────────────┐
    │ for i in range(lookback, len(df)):               │
    │   window = df.iloc[:i]          # données connues│
    │   signal = strategy.run(window) # analyse        │
    │   if signal.valid:              # anti look-ahead │
    │     ouvre trade sur bar i       # (bar suivant)  │
    │   check SL/TP sur bar ouvert                     │
    └─────────────────────────────────────────────────┘
    """

    def __init__(
        self,
        initial_balance:        float = 1000.0,
        risk_pct:               float = 1.0,    # % du capital risqué par trade
        slippage_pct:           float = 0.0002, # 2 pips (0.02%)
        commission_pct:         float = 0.0001, # 1 pip (0.01%) par trade
        lookback:               int   = 100,    # barres minimales avant le 1er signal
        max_open_trades:        int   = 1,      # 1 = pas de pyramidage
        sentiment_embargo_bars: int   = 1,      # délai embargo sentiment (anti look-ahead)
    ):
        self.initial_balance        = initial_balance
        self.risk_pct               = risk_pct
        self.slippage_pct           = slippage_pct
        self.commission_pct         = commission_pct
        self.lookback               = lookback
        self.max_open_trades        = max_open_trades
        self.sentiment_embargo_bars = sentiment_embargo_bars

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE
    # ──────────────────────────────────────────

    def run(
        self,
        df: pd.DataFrame,
        strategy_engine,           # StrategyEngine instance
        pair: str,
        strategy_name: str = "auto",
        quant_tp_pct: float = None,   # Override TP : TP = entry ± entry × (pct/100)
        quant_sl_pct: float = None,   # Override SL cap : SL à max quant_sl_pct% de l'entrée
    ) -> Optional[BacktestResult]:
        """
        Lance le backtest complet.

        Paramètres :
            df              : DataFrame OHLCV historique
            strategy_engine : instance de StrategyEngine
            pair            : symbole (ex. "XAUUSD")
            strategy_name   : nom de la stratégie à tester
        """
        if df is None or len(df) < self.lookback + 20:
            logger.warning(f"[Backtest] Données insuffisantes : {len(df) if df is not None else 0} barres")
            return None

        # Sauvegarde de la stratégie active
        original_strategy = strategy_engine.active_strategy
        strategy_engine.set_strategy(strategy_name)

        balance      = self.initial_balance
        equity_curve = [balance]
        trades: List[BacktestTrade] = []
        open_trade: Optional[BacktestTrade] = None

        # Cache embargo sentiment : {bar_index: sentiment_score}
        # Le score calculé à la bar i n'est disponible qu'à partir de i + embargo
        _sentiment_cache: Dict[int, Any] = {}

        highs  = df['high'].values
        lows   = df['low'].values
        closes = df['close'].values
        n      = len(df)

        for i in range(self.lookback, n - 1):
            # ── 1. Vérifier SL/TP du trade ouvert sur la bougie actuelle ──
            if open_trade is not None:
                high_i  = highs[i]
                low_i   = lows[i]
                closed  = False

                if open_trade.direction == "buy":
                    if low_i <= open_trade.stop_loss:
                        open_trade = self._close_trade(
                            open_trade, open_trade.stop_loss, i, balance, "loss"
                        )
                        closed = True
                    elif high_i >= open_trade.take_profit:
                        open_trade = self._close_trade(
                            open_trade, open_trade.take_profit, i, balance, "win"
                        )
                        closed = True
                else:  # sell
                    if high_i >= open_trade.stop_loss:
                        open_trade = self._close_trade(
                            open_trade, open_trade.stop_loss, i, balance, "loss"
                        )
                        closed = True
                    elif low_i <= open_trade.take_profit:
                        open_trade = self._close_trade(
                            open_trade, open_trade.take_profit, i, balance, "win"
                        )
                        closed = True

                if closed:
                    balance += open_trade.pnl_usd
                    balance  = max(balance, 0.0)
                    trades.append(open_trade)
                    open_trade = None

            equity_curve.append(balance)

            # ── 2. Chercher un nouveau signal si pas de trade ouvert ──
            if open_trade is not None:
                continue
            if balance <= 0:
                break

            # Fenêtre de données connues (ANTI LOOK-AHEAD prix)
            window = df.iloc[:i + 1]

            # Embargo sentiment : récupérer le score pré-calculé disponible
            # (calculé à la bar i - embargo, donc connu sans look-ahead)
            embargo_bar = i - self.sentiment_embargo_bars
            embargoed_sentiment = _sentiment_cache.get(embargo_bar)

            try:
                # En backtesting, passer [] (liste vide) et non None pour éviter
                # que strategy_engine déclenche un fetch live du scraper à chaque barre
                signal = strategy_engine.run(window, pair, headlines=[])
            except Exception as e:
                logger.debug(f"[Backtest] Erreur signal bar {i}: {e}")
                continue

            # Si un score de sentiment embargué est disponible, l'appliquer
            if embargoed_sentiment is not None and signal.valid:
                try:
                    modifier = embargoed_sentiment.get("modifier", 1.0)
                    signal.confidence = round(
                        min(1.0, max(0.0, signal.confidence * modifier)), 3
                    )
                except Exception:
                    pass

            if not signal.valid:
                continue

            # ── 3. Ouvrir le trade sur la PROCHAINE bougie (anti look-ahead) ──
            entry_bar = i + 1
            entry_price = closes[entry_bar]

            # Appliquer slippage
            if signal.direction == "buy":
                entry_price *= (1 + self.slippage_pct)
            else:
                entry_price *= (1 - self.slippage_pct)

            # Commission (billet d'entrée)
            commission = entry_price * self.commission_pct
            balance   -= commission

            # ── Overrides QUANT_MODE TP/SL (Walk-Forward auto-opt) ──────────
            sig_sl = signal.stop_loss
            sig_tp = signal.take_profit

            if quant_tp_pct is not None:
                if signal.direction == "buy":
                    sig_tp = entry_price * (1 + quant_tp_pct / 100)
                else:
                    sig_tp = entry_price * (1 - quant_tp_pct / 100)

            if quant_sl_pct is not None:
                sl_dist_pct = abs(entry_price - sig_sl) / entry_price * 100
                if sl_dist_pct > quant_sl_pct:
                    if signal.direction == "buy":
                        sig_sl = entry_price * (1 - quant_sl_pct / 100)
                    else:
                        sig_sl = entry_price * (1 + quant_sl_pct / 100)

            open_trade = BacktestTrade(
                bar_open=entry_bar,
                bar_close=None,
                direction=signal.direction,
                entry=entry_price,
                stop_loss=sig_sl,
                take_profit=sig_tp,
                strategy=signal.strategy,
                setup_type=signal.setup_type,
            )

        # ── 4. Fermer le dernier trade ouvert à la clôture ──
        if open_trade is not None:
            open_trade = self._close_trade(
                open_trade, closes[-1], n - 1, balance, "open"
            )
            balance += open_trade.pnl_usd
            trades.append(open_trade)
            equity_curve.append(balance)

        # Restaurer la stratégie
        strategy_engine.set_strategy(original_strategy)

        return self._compute_metrics(
            trades, equity_curve, pair, df, strategy_name, n,
            self.sentiment_embargo_bars,
        )

    # ──────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────

    def _close_trade(
        self,
        trade: BacktestTrade,
        price: float,
        bar: int,
        balance: float,
        result: str,
    ) -> BacktestTrade:
        """Ferme un trade et calcule son PnL."""
        # Commission de sortie
        price *= (1 - self.commission_pct) if trade.direction == "buy" else (1 + self.commission_pct)

        if trade.direction == "buy":
            pnl_pct = (price - trade.entry) / trade.entry * 100
        else:
            pnl_pct = (trade.entry - price) / trade.entry * 100

        risk_amount = balance * (self.risk_pct / 100)
        sl_dist_pct = abs(trade.entry - trade.stop_loss) / trade.entry * 100
        if sl_dist_pct > 0:
            pnl_usd = pnl_pct / sl_dist_pct * risk_amount
        else:
            pnl_usd = 0.0

        trade.close_price = price
        trade.bar_close   = bar
        trade.pnl_pct     = round(pnl_pct, 4)
        trade.pnl_usd     = round(pnl_usd, 2)
        trade.result      = result
        return trade

    def _compute_metrics(
        self,
        trades: List[BacktestTrade],
        equity: List[float],
        pair: str,
        df: pd.DataFrame,
        strategy: str,
        n: int,
        sentiment_embargo_bars: int = 1,
    ) -> BacktestResult:
        """Calcule toutes les métriques du backtest — vectorisé."""
        closed = [t for t in trades if t.result in ("win", "loss")]
        wins   = [t for t in closed if t.result == "win"]
        losses = [t for t in closed if t.result == "loss"]

        total   = len(closed)
        win_ct  = len(wins)
        loss_ct = len(losses)
        wr      = win_ct / total * 100 if total > 0 else 0.0

        # PnL
        pnl_usd_list = [t.pnl_usd for t in closed]
        total_pnl    = sum(pnl_usd_list)
        final_bal    = self.initial_balance + total_pnl
        total_pnl_pct = total_pnl / self.initial_balance * 100

        # Profit factor
        gross_profit = sum(t.pnl_usd for t in wins)
        gross_loss   = abs(sum(t.pnl_usd for t in losses))
        pf = gross_profit / gross_loss if gross_loss > 0 else (float('inf') if gross_profit > 0 else 0.0)

        # Max drawdown (vectorisé)
        eq_arr  = np.array(equity)
        peak    = np.maximum.accumulate(eq_arr)
        dd      = (eq_arr - peak) / (peak + 1e-10) * 100
        max_dd  = float(np.min(dd))

        # Sharpe ratio (sur les rendements des trades)
        if len(pnl_usd_list) > 1:
            rets    = np.array(pnl_usd_list) / self.initial_balance
            sharpe  = float(np.mean(rets) / (np.std(rets) + 1e-10) * np.sqrt(252))
        else:
            sharpe  = 0.0

        # Durée moyenne en barres
        durations = [
            t.bar_close - t.bar_open
            for t in closed
            if t.bar_close is not None
        ]
        avg_bars = float(np.mean(durations)) if durations else 0.0

        # RR moyen réalisé
        rr_list = []
        for t in closed:
            sl_dist = abs(t.entry - t.stop_loss)
            if sl_dist > 0 and t.close_price is not None:
                if t.direction == "buy":
                    rr_list.append((t.close_price - t.entry) / sl_dist)
                else:
                    rr_list.append((t.entry - t.close_price) / sl_dist)
        avg_rr = float(np.mean(rr_list)) if rr_list else 0.0

        return BacktestResult(
            pair=pair,
            timeframe=df.get('timeframe', 'N/A') if hasattr(df, 'get') else 'N/A',
            strategy=strategy,
            bars_analyzed=n,
            total_trades=total,
            wins=win_ct,
            losses=loss_ct,
            win_rate=round(wr, 1),
            total_pnl_pct=round(total_pnl_pct, 2),
            total_pnl_usd=round(total_pnl, 2),
            max_drawdown_pct=round(max_dd, 2),
            profit_factor=round(min(pf, 99.0), 2),
            sharpe_ratio=round(sharpe, 2),
            avg_bars_held=round(avg_bars, 1),
            avg_rr_realized=round(avg_rr, 2),
            initial_balance=self.initial_balance,
            final_balance=round(final_bal, 2),
            sentiment_embargo_bars=sentiment_embargo_bars,
            trades=trades,
            equity_curve=equity,
        )

    # ──────────────────────────────────────────
    # FORMATAGE TELEGRAM
    # ──────────────────────────────────────────

    @staticmethod
    def format_result(r: BacktestResult) -> str:
        """Formate les résultats pour l'affichage Telegram."""
        pnl_icon  = "📈" if r.total_pnl_usd >= 0 else "📉"
        pf_icon   = "✅" if r.profit_factor >= 1.5 else ("⚠️" if r.profit_factor >= 1.0 else "❌")
        wr_icon   = "✅" if r.win_rate >= 55 else ("⚠️" if r.win_rate >= 45 else "❌")
        sh_icon   = "✅" if r.sharpe_ratio >= 1.0 else ("⚠️" if r.sharpe_ratio >= 0.5 else "❌")
        dd_icon   = "✅" if r.max_drawdown_pct >= -10 else ("⚠️" if r.max_drawdown_pct >= -20 else "❌")

        strategies_fr = {
            "smc":          "SMC",
            "ict":          "ICT",
            "supplydemand": "Supply & Demand",
            "priceaction":  "Price Action",
            "momentum":     "Momentum (ALMA/SMA)",
            "meanreversion":"Mean Reversion (BB)",
            "rsimomentum":  "RSI Momentum",
            "rocmomentum":  "ROC Momentum",
            "volatility":   "Volatility (GARCH)",
            "abcd":         "ABCD Harmonique",
            "gap":          "Gap ATR",
            "pairs":        "Pairs Trading",
            "auto":         "Auto",
        }
        strat_label = strategies_fr.get(r.strategy, r.strategy)

        last_5 = r.trades[-5:] if r.trades else []
        last_trades_str = ""
        for t in reversed(last_5):
            icon = "✅" if t.result == "win" else ("🔄" if t.result == "open" else "❌")
            last_trades_str += (
                f"\n  {icon} {t.direction.upper()} | "
                f"PnL {t.pnl_usd:+.2f}$ ({t.pnl_pct:+.2f}%)"
            )

        embargo_note = (
            f"\n🕐 Embargo sentiment : `{r.sentiment_embargo_bars} barre(s)`"
            if r.sentiment_embargo_bars > 0 else ""
        )

        return (
            f"📊 *Backtest — {r.pair}*\n"
            f"{'─' * 32}\n"
            f"🎯 Stratégie : `{strat_label}`\n"
            f"📦 Barres analysées : `{r.bars_analyzed}`\n"
            f"💰 Capital initial : `{r.initial_balance:.0f}$`\n"
            f"{embargo_note}\n"
            f"{'─' * 32}\n"
            f"*Résultats :*\n"
            f"{pnl_icon} PnL total : `{r.total_pnl_usd:+.2f}$` ({r.total_pnl_pct:+.1f}%)\n"
            f"💼 Balance finale : `{r.final_balance:.2f}$`\n"
            f"{wr_icon} Win Rate : `{r.win_rate}%` ({r.wins}W / {r.losses}L)\n"
            f"{pf_icon} Profit Factor : `{r.profit_factor}`\n"
            f"{sh_icon} Sharpe Ratio : `{r.sharpe_ratio}`\n"
            f"{dd_icon} Max Drawdown : `{r.max_drawdown_pct}%`\n"
            f"📐 RR moyen réalisé : `{r.avg_rr_realized}`\n"
            f"⏱ Durée moy. : `{r.avg_bars_held:.0f} barres`\n"
            f"🔢 Trades totaux : `{r.total_trades}`\n"
            f"{'─' * 32}\n"
            f"*5 derniers trades :*{last_trades_str}\n"
            f"{'─' * 32}\n"
            f"⚠️ _Résultats passés ≠ performances futures_"
        )

    # ──────────────────────────────────────────
    # WALK-FORWARD VALIDATION
    # ──────────────────────────────────────────

    def walk_forward(
        self,
        df:             pd.DataFrame,
        strategy_engine,
        pair:           str,
        strategy_name:  str,
        n_splits:       int   = 5,
        train_pct:      float = 0.70,
        optimizer=None,
        apply_best:     bool  = False,
    ) -> str:
        """
        Vraie Walk-Forward Analysis (Strauss — Algorithmic Essentials).

        Pour chaque fenêtre :
          ┌──────────── IS (70%) ────────────┐┌─── OOS (30%) ───┐
          │ 1. GA optimize sur IS            ││ 2. Test OOS      │
          └──────────────────────────────────┘└─────────────────┘

        Si `optimizer` est fourni : optimise les params sur IS à chaque fenêtre
        puis les injecte pour le test OOS.  Sinon : simple validation OOS
        (comportement original).

        Si `apply_best` est True : les meilleurs params de la dernière fenêtre
        IS sont conservés dans l'engine après la WFA.

        Le ratio IS/OOS mesure la dégradation entre in-sample et out-of-sample :
          - IS/OOS < 1.5  → stratégie robuste
          - IS/OOS > 2.0  → sur-ajustement probable
        """
        n = len(df)
        window_size = n // n_splits
        if window_size < self.lookback + 40:
            return (
                f"❌ Walk-Forward impossible — chaque fenêtre doit contenir "
                f"≥ {self.lookback + 40} barres (actuellement {window_size}).\n"
                f"Augmentez les données ou réduisez n_splits."
            )

        results:        List[dict] = []
        last_best_result = None   # Pour apply_best

        for k in range(n_splits):
            start = k * window_size
            end   = start + window_size if k < n_splits - 1 else n
            fold  = df.iloc[start:end].reset_index(drop=True)

            split_idx = int(len(fold) * train_pct)
            is_fold   = fold.iloc[:split_idx].reset_index(drop=True)
            oos_fold  = fold.iloc[split_idx:].reset_index(drop=True)

            if len(oos_fold) < self.lookback + 20:
                continue

            # ── 1. Optimisation sur IS (si optimizer fourni) ──────────────
            is_pf    = None
            opt_result = None
            if optimizer is not None and len(is_fold) >= self.lookback + 40:
                try:
                    opt_result = optimizer.run(
                        is_fold, strategy_engine, pair, strategy_name,
                        method="ga",
                        pop_size=10,   # Rapide pour ne pas bloquer
                        n_gen=8,
                    )
                    if opt_result is not None:
                        optimizer.apply_best_params(strategy_engine, strategy_name, opt_result)
                        last_best_result = opt_result
                        # IS benchmark
                        r_is = self.run(is_fold, strategy_engine, pair, strategy_name)
                        is_pf = r_is.profit_factor if r_is else None
                        logger.info(
                            f"[WFA] Fenêtre {k+1} IS optimisée → "
                            f"{opt_result.best_params} | PF_IS={is_pf}"
                        )
                except Exception as e:
                    logger.warning(f"[WFA] Erreur optimisation fenêtre {k+1}: {e}")

            # ── 2. Backtest OOS avec les params courants ──────────────────
            r = self.run(oos_fold, strategy_engine, pair, strategy_name)
            if r is None:
                continue

            results.append({
                "fold":    k + 1,
                "bars":    len(oos_fold),
                "wr":      r.win_rate,
                "pnl":     r.total_pnl_usd,
                "pf":      r.profit_factor,
                "sh":      r.sharpe_ratio,
                "dd":      r.max_drawdown_pct,
                "trades":  r.total_trades,
                "is_pf":   is_pf,
                "params":  opt_result.best_params if opt_result else {},
            })

        # ── Restaure les params par défaut si apply_best=False ────────────
        if optimizer is not None and not apply_best:
            instance = optimizer._get_instance(strategy_engine, strategy_name)
            if instance is not None:
                from price_action_strategy import PriceActionStrategy
                if isinstance(instance, PriceActionStrategy):
                    default = PriceActionStrategy()
                    for attr in ("tolerance_pct", "atr_buffer", "atr_fallback", "rr", "adaptive"):
                        setattr(instance, attr, getattr(default, attr))

        if not results:
            return "❌ Walk-Forward : aucun résultat (données insuffisantes dans chaque fenêtre)."

        # ── Statistiques agrégées ──────────────────────────────────────────
        avg_wr  = float(np.mean([r["wr"]  for r in results]))
        avg_pnl = float(np.mean([r["pnl"] for r in results]))
        avg_pf  = float(np.mean([r["pf"]  for r in results]))
        avg_sh  = float(np.mean([r["sh"]  for r in results]))
        avg_dd  = float(np.mean([r["dd"]  for r in results]))

        # Coefficient de variation du Win Rate (robustesse)
        wr_std = float(np.std([r["wr"] for r in results]))
        wr_cv  = wr_std / (avg_wr + 1e-6)
        stable = wr_cv < 0.20

        # Ratio IS/OOS (dégradation due à l'overfitting)
        is_oos_ratios = [
            r["is_pf"] / (r["pf"] + 1e-6)
            for r in results
            if r.get("is_pf") is not None and r["pf"] > 0
        ]
        avg_is_oos = float(np.mean(is_oos_ratios)) if is_oos_ratios else None

        stability_icon = "✅ Stable" if stable else "⚠️ Instable"
        if avg_is_oos is not None:
            if avg_is_oos < 1.5:
                overfit_icon = "✅ Robuste"
            elif avg_is_oos < 2.0:
                overfit_icon = "⚠️ Attention"
            else:
                overfit_icon = "❌ Sur-ajustement"
        else:
            overfit_icon = ""

        folds_str = ""
        for r in results:
            pnl_icon = "📈" if r["pnl"] >= 0 else "📉"
            is_str   = f" IS_PF={r['is_pf']:.2f}" if r.get("is_pf") else ""
            param_str = (
                " | " + " ".join(f"{k}={v}" for k, v in r["params"].items())
                if r.get("params") else ""
            )
            folds_str += (
                f"\n  Fenêtre {r['fold']} ({r['bars']} barres) : "
                f"{pnl_icon} PnL={r['pnl']:+.2f}$ | "
                f"WR={r['wr']:.0f}% | "
                f"OOS_PF={r['pf']:.2f}{is_str} | "
                f"T={r['trades']}"
                f"{param_str}"
            )

        strategies_fr = {
            "momentum": "Momentum", "meanreversion": "Mean Reversion",
            "rsimomentum": "RSI Momentum", "rocmomentum": "ROC Momentum",
            "smc": "SMC", "ict": "ICT", "volatility": "Volatility",
            "abcd": "ABCD", "gap": "Gap ATR", "priceaction": "Price Action",
            "auto": "Auto",
        }
        mode_str = (
            "🧬 IS-optimize + OOS-validate" if optimizer
            else "📋 OOS-validate uniquement"
        )
        apply_str = " _(meilleurs params conservés)_" if apply_best and optimizer else ""
        is_oos_str = (
            f"\n🔬 IS/OOS ratio : `{avg_is_oos:.2f}` → {overfit_icon}"
            if avg_is_oos is not None else ""
        )

        return (
            f"🔄 *Walk-Forward Strauss — {pair}*\n"
            f"{'─' * 32}\n"
            f"🎯 Stratégie : `{strategies_fr.get(strategy_name, strategy_name)}`\n"
            f"⚙️ Mode : {mode_str}{apply_str}\n"
            f"📦 {n} barres → {n_splits} fenêtres "
            f"({train_pct*100:.0f}% IS / {(1-train_pct)*100:.0f}% OOS)\n"
            f"{'─' * 32}\n"
            f"*Résultats par fenêtre :*{folds_str}\n"
            f"{'─' * 32}\n"
            f"*Métriques moyennes (OOS) :*\n"
            f"📊 Win Rate moy. : `{avg_wr:.1f}%` (σ={wr_std:.1f}%)\n"
            f"💰 PnL moy.      : `{avg_pnl:+.2f}$`\n"
            f"🔁 Profit Factor : `{avg_pf:.2f}`\n"
            f"📐 Sharpe moy.   : `{avg_sh:.2f}`\n"
            f"📉 Drawdown moy. : `{avg_dd:.1f}%`\n"
            f"{'─' * 32}\n"
            f"🧬 Stabilité WR : {stability_icon} (CV={wr_cv:.0%})"
            f"{is_oos_str}\n"
            f"⚠️ _CV > 20% ou IS/OOS > 2.0 → sur-ajustement probable_"
        )
