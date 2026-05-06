"""
bot.py
Contrôleur principal du bot de trading.
Orchestre tous les modules : analyse, stratégie, risque, exécution, Discord.
"""

import asyncio
import io
import logging
import sys
import time
from datetime import datetime, time as dtime, timezone

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _get_session(hour_utc: int) -> str:
    """Retourne la session ICT correspondant à l'heure UTC."""
    if  0 <= hour_utc <  7: return "asian"
    if  7 <= hour_utc < 13: return "london"
    if 13 <= hour_utc < 16: return "overlap"   # London + New York
    if 16 <= hour_utc < 21: return "new_york"
    return "off_hours"
from typing import Optional
import pandas as pd
import numpy as np
from dotenv import load_dotenv
load_dotenv()

import config
from strategy_engine import StrategyEngine
from risk_management import RiskManager, ScalingPosition
from trade_executor import TradeExecutor, Trade
from performance_tracker import PerformanceTracker
from news_filter import NewsFilter
from discord_interface import DiscordInterface
from backtester import Backtester
from optimizer import StrategyOptimizer
from meta_labeling import MetaLabeler
from timing_filter import TimingFilter
from panic_detector import PanicDetector
from dynamic_risk_trailing import DynamicRiskTrailing, remove_state as _trail_remove_state
from cpo import CPOptimizer
from market_regime import MarketRegimeDetector, RegimeState
from market_analysis import MarketAnalyzer
from silver_correlation_engine import SilverCorrelationEngine

try:
    from news_scraper import NewsScraper, NewsItem
    _news_scraper: Optional["NewsScraper"] = NewsScraper()
    _HAS_SCRAPER = True
except Exception:
    _HAS_SCRAPER = False
    _news_scraper = None

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL),
    format="%(asctime)s [%(name)s] %(levelname)s — %(message)s",
    handlers=[
        logging.StreamHandler(
            io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        ),
        logging.FileHandler("bot.log", encoding="utf-8"),
    ]
)
logger = logging.getLogger(__name__)


class TradingBot:
    """Bot de trading principal."""

    def __init__(self):
        self.running          = False
        self.active_pairs     = list(config.ACTIVE_PAIRS)  # Liste de paires tradées
        self.max_open_pairs   = config.MAX_OPEN_PAIRS
        if getattr(config, "SILVER_MODE_ENABLED", False):
            _silver_exec_pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
            self.active_pairs = [_silver_exec_pair]
            self.max_open_pairs = 1
            config.ACTIVE_PAIR = _silver_exec_pair
            config.ACTIVE_PAIRS = [_silver_exec_pair]

        if config.QUANT_MODE:
            self.active_timeframe = "M1"   # Scan minute par minute en mode quant
        else:
            _mode_tf = {"scalping": "M5", "intraday": "H1", "swing": "H4"}
            self.active_timeframe = _mode_tf.get(config.ACTIVE_MODE, "H1")

        # Modules
        self.engine       = StrategyEngine()
        self.risk_manager = RiskManager()
        self.executor     = TradeExecutor()
        self.tracker      = PerformanceTracker()
        self.news_filter  = NewsFilter()
        self.backtester   = Backtester(
            initial_balance=config.INITIAL_BALANCE,
            risk_pct=config.BACKTEST_RISK_PCT,
            slippage_pct=config.BACKTEST_SLIPPAGE,
            commission_pct=config.BACKTEST_COMMISSION,
        )
        self.discord      = DiscordInterface(self)

        # Optimiseur de paramètres
        self.optimizer = StrategyOptimizer(self.backtester)

        # Filtre temporel Strauss (Kill Zones, RSI 50 gate, biais intraday, MTF)
        self.timing_filter = TimingFilter(
            kill_zone_enabled  = config.TIMING_KILL_ZONE_ENABLED,
            rsi50_gate_enabled = config.TIMING_RSI50_GATE,
            min_bias           = config.TIMING_MIN_BIAS,
        )

        # DynamicRiskTrailing v15.0 — multi-mode trailing SL
        self._dyn_trail = DynamicRiskTrailing()

        # Meta-Labeler (couche IA corrective)
        self.meta_labeler = MetaLabeler(
            threshold  = config.METALABELING_POP_THRESHOLD,
            model_path = config.METALABELING_MODEL_PATH,
        )
        self.meta_labeler.load()   # Charge le modèle persisté si disponible

        # Planification automatique (schedule on/off)
        self.schedule_enabled = False
        self.schedule_periods: list = list(config.SCHEDULE_DEFAULT_PERIODS)

        # Planification WFA SLTP auto-opt
        self._last_wfa_sltp_time: Optional[datetime] = None

        # Override SL/TP en % du prix d'entrée (None = désactivé → logique stratégie)
        self.override_sl_pct: Optional[float] = None
        self.override_tp_pct: Optional[float] = None

        # Time-TP : déplace TP au prix courant à 5 min (profit lock + loss cut)
        self.timetp_enabled:  bool            = config.TIMETP_ENABLED_DEFAULT
        self.timetp_action:   str             = config.TIMETP_ACTION_DEFAULT
        self.timetp_seconds:  int             = config.TIMETP_SECONDS_DEFAULT
        self.timetp_retrace:  Optional[float] = config.TIMETP_RETRACE_DEFAULT
        self.timetp_tp_cible: float           = 0.5

        # Time-SL : fermeture forcée à 10 min (backstop absolu)
        self.timesl_enabled:  bool            = config.TIMESL_ENABLED_DEFAULT
        self.timesl_action:   str             = config.TIMESL_ACTION_DEFAULT
        self.timesl_seconds:  int             = config.TIMESL_SECONDS_DEFAULT
        self.timesl_advance:  Optional[float] = config.TIMESL_ADVANCE_DEFAULT
        self.timesl_sl_cible: float           = 0.5

        # CPO — Conditional Parameter Optimization (TP dynamique ML)
        self.cpo = CPOptimizer()
        self.cpo.load()   # Charge le modèle s'il existe
        self._last_cpo_train: Optional[datetime] = None

        # Détecteur de panique
        self.panic_detector:     PanicDetector = PanicDetector()
        self._panic_circuit_open: bool         = False

        # Analyseur technique partagé (RSI, indicateurs — réutilisé à chaque signal)
        self._market_analyzer: MarketAnalyzer = MarketAnalyzer()
        self.silver_correlation = SilverCorrelationEngine(
            corr_window=getattr(config, "SILVER_CORR_WINDOW", 20),
            stat_window=getattr(config, "SILVER_STAT_WINDOW", 120),
            min_corr=getattr(config, "SILVER_MIN_PEARSON", 0.85),
            max_coint_pvalue=getattr(config, "SILVER_COINTEGRATION_P_MAX", 0.05),
            z_entry=getattr(config, "SILVER_SPREAD_Z_ENTRY", 2.0),
            strict_zscore=getattr(config, "SILVER_STRICT_ZSCORE_ENTRY", False),
        )

        # Détecteur de régime de marché (Dow Theory + Ernest Chan)
        self.regime_detector = MarketRegimeDetector(
            method       = config.REGIME_METHOD,
            n_components = config.REGIME_GMM_COMPONENTS,
            lookback     = config.REGIME_GMM_LOOKBACK,
        )

        # Livermore Scaling In — positions en attente de tranche 2/3
        # Clé : pair, valeur : ScalingPosition
        self._livermore_positions: dict[str, ScalingPosition] = {}

        # API REST — event bus pour les clients SSE
        self._api_ready = False  # Mis à True après init_api()

        # Initialisation du peak balance
        balance = self.executor.get_balance()
        self.risk_manager.peak_balance = balance
        logger.info(
            f"[Bot] Initialisé | Balance={balance:.2f}$ | "
            f"Paires={', '.join(self.active_pairs)}"
        )

    # ──────────────────────────────────────────
    # CONTRÔLE
    # ──────────────────────────────────────────

    def start(
        self,
        mode:      Optional[str]   = None,
        strategy:  Optional[str]   = None,
        risk:      Optional[float] = None,
        timeframe: Optional[str]   = None,
        pair:      Optional[str]   = None,
        invert:    Optional[bool]  = None,
    ) -> tuple[str, list[str]]:
        """
        Démarre le bot. Retourne (message_résumé, liste_de_changements).

        Tous les paramètres sont optionnels. Ceux fournis sont appliqués
        avant le démarrage, dans l'ordre : mode → stratégie → risque →
        timeframe → paire → invert.
        """
        changes: list[str] = []

        # ── Appliquer les overrides ────────────────────────────────────────
        if mode is not None and mode in config.TRADING_MODES:
            self.engine.set_mode(mode)
            _tf = {"scalping": "M5", "intraday": "H1", "swing": "H4"}
            self.active_timeframe = _tf[mode]
            changes.append(f"Mode → `{mode}`")

        if (
            strategy is not None
            and not getattr(config, "SILVER_MODE_ENABLED", False)
            and self.engine.set_strategy(strategy)
        ):
            changes.append(f"Stratégie → `{strategy}`")
        elif strategy is not None and getattr(config, "SILVER_MODE_ENABLED", False):
            self.engine.set_strategy("fractal_smc")
            changes.append("Stratégie → `fractal_smc` (Silver Mode)")

        if risk is not None and self.risk_manager.set_risk(risk):
            changes.append(f"Risque → `{risk}%`")

        if timeframe is not None and timeframe in ("M1", "M5", "M15", "H1", "H4", "D1"):
            self.active_timeframe = timeframe
            changes.append(f"Timeframe → `{timeframe}`")

        if pair is not None:
            p = pair.upper()
            if getattr(config, "SILVER_MODE_ENABLED", False):
                p = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
                self.active_pairs = [p]
                config.ACTIVE_PAIRS = [p]
                changes.append(f"Paire → `{p}` (Silver Mode)")
            elif p in config.ASSET_CONFIG:
                self.active_pairs = [p]
                changes.append(f"Paire → `{p}` (focalisé)")
            else:
                changes.append(f"⚠️ Paire `{p}` inconnue — ignorée")

        if invert is not None:
            config.SIGNAL_INVERT = invert
            changes.append(f"Inversion → `{'on' if invert else 'off'}`")

        # ── Démarrage effectif ─────────────────────────────────────────────
        self.running = True
        self.risk_manager.bot_active = True
        balance   = self.executor.get_balance()
        pairs_str = ", ".join(self.active_pairs) if self.active_pairs else "Aucune"

        msg = (
            f"✅ Bot démarré\n"
            f"💱 Paires : {pairs_str}\n"
            f"⚡ Mode : {self.engine.active_mode}\n"
            f"🎯 Stratégie : {self.engine.active_strategy}\n"
            f"⚖️ Risque : {self.risk_manager.risk_pct}%\n"
            f"💰 Balance : {balance:.2f}$"
        )
        logger.info(
            f"[Bot] Démarré"
            + (f" | {', '.join(changes)}" if changes else "")
        )
        return msg, changes

    def stop(self) -> str:
        self.running = False
        logger.info("[Bot] Arrêté")
        return "Bot stoppé. Positions ouvertes conservées jusqu'au SL/TP."

    def resume_panic(self) -> str:
        """Réinitialise l'état panique et réactive le bot."""
        self._panic_circuit_open = False
        self.panic_detector.reset()
        config.SIGNAL_INVERT = False
        self.running = True
        self.risk_manager.bot_active = True
        logger.info("[Bot] Panic state reset — bot réactivé.")
        return "Bot réactivé — panic state reset."

    def get_status(self) -> str:
        balance = self.executor.get_balance()
        open_trades = self.executor.get_open_trades()
        stats = self.tracker.calculate_stats()
        risk = self.risk_manager
        pairs_str = ", ".join(self.active_pairs) if self.active_pairs else "Aucune"

        return (
            f"📊 *Statut du Bot*\n\n"
            f"{'🟢 Actif' if self.running else '🔴 Stoppé'}\n\n"
            f"💱 Paires : `{pairs_str}`\n"
            f"⏱ Timeframe : `{self.active_timeframe}`\n"
            f"⚡ Mode : `{self.engine.active_mode}`\n"
            f"🎯 Stratégie : `{self.engine.active_strategy}`\n"
            f"⚖️ Risque : `{risk.risk_pct}%`\n\n"
            f"💰 Balance : `{balance:.2f}$`\n"
            f"📂 Trades ouverts : `{len(open_trades)}`\n"
            f"📈 Trades totaux : `{stats.total_trades}`\n"
            f"🎯 Win Rate : `{stats.win_rate}%`\n"
            f"💹 PnL Total : `{stats.total_pnl:+.2f}$`\n\n"
            f"🛡 Pertes consécutives : `{risk.consecutive_losses}/{risk.max_consec_losses}`\n"
            f"📅 Trades aujourd'hui : `{risk.daily_trades}`{'/' + str(risk.max_daily_trades) if risk.max_daily_trades > 0 else ' (illimité)'}"
        )

    def get_dashboard(self) -> str:
        balance = self.executor.get_balance()
        stats = self.tracker.calculate_stats()
        open_trades = self.executor.get_open_trades()

        # News status pour chaque paire active
        news_lines = ""
        for pair in self.active_pairs:
            ok, reason = self.news_filter.is_trading_allowed(pair)
            news_lines += f"\n  {'🟢' if ok else '🔴'} {pair} : {'OK' if ok else reason}"

        trades_str = ""
        for t in open_trades:
            icon = "📈" if t.direction == "buy" else "📉"
            trades_str += f"\n  {icon} {t.pair} {t.direction.upper()} @ {t.entry}"

        pairs_str = ", ".join(self.active_pairs) if self.active_pairs else "Aucune"

        return (
            f"🎛 *Dashboard*\n"
            f"{'─' * 30}\n"
            f"💰 Balance : `{balance:.2f}$`\n"
            f"📈 PnL Total : `{stats.total_pnl:+.2f}$`\n"
            f"🎯 Win Rate : `{stats.win_rate}%`\n"
            f"🔁 Profit Factor : `{stats.profit_factor}`\n"
            f"📉 Max DD : `{stats.max_drawdown:.2f}$`\n"
            f"{'─' * 30}\n"
            f"⚡ Mode : `{self.engine.active_mode}`\n"
            f"🎯 Stratégie : `{self.engine.active_strategy}`\n"
            f"💱 Paires : `{pairs_str}`\n"
            f"⏱ TF : `{self.active_timeframe}`\n"
            f"⚖️ Risque : `{self.risk_manager.risk_pct}%`\n"
            f"{'─' * 30}\n"
            f"📰 News :{news_lines}\n"
            f"📂 Positions ouvertes : {len(open_trades)}"
            f"{trades_str}\n"
            f"{'─' * 30}\n"
            f"🕐 `{_utcnow().strftime('%Y-%m-%d %H:%M UTC')}`"
        )

    # ──────────────────────────────────────────
    # DONNÉES DE MARCHÉ (simulé / à connecter)
    # ──────────────────────────────────────────

    # Paires crypto reconnues (marché 24/7, données publiques Binance disponibles)
    _CRYPTO_PAIRS = {"BTCUSD", "ETHUSD", "BNBUSD", "SOLUSD", "XRPUSD"}

    def get_market_data(self, pair: str, timeframe: str, bars: int = 200) -> pd.DataFrame:
        """
        Récupère les données OHLCV depuis le broker.
        En mode demo + paire crypto : utilise l'API publique Binance (sans clé).
        En mode demo + paire forex/or : génère des données synthétiques.
        """
        if config.BROKER == "mt5" and self.executor._broker_client:
            return self._get_mt5_data(pair, timeframe, bars)
        elif config.BROKER == "binance" and self.executor._broker_client:
            return self._get_binance_data(pair, timeframe, bars)
        elif pair in self._CRYPTO_PAIRS:
            data = self._get_binance_public_data(pair, timeframe, bars)
            if data is not None:
                return data
            return self._generate_synthetic_data(pair, bars)
        else:
            return self._generate_synthetic_data(pair, bars)

    def _get_mt5_data(self, pair: str, timeframe: str, bars: int) -> pd.DataFrame:
        import MetaTrader5 as mt5
        tf_map = {
            "M1": mt5.TIMEFRAME_M1,  "M5": mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15, "H1": mt5.TIMEFRAME_H1,
            "H4": mt5.TIMEFRAME_H4,  "D1": mt5.TIMEFRAME_D1,
        }
        tf = tf_map.get(timeframe, mt5.TIMEFRAME_H1)
        try:
            rates = mt5.copy_rates_from_pos(pair, tf, 0, bars)
        except Exception as e:
            logger.warning(f"[MT5] copy_rates_from_pos({pair}) exception: {e} → synthétique")
            return self._generate_synthetic_data(pair, bars)
        if rates is None:
            err = mt5.last_error()
            logger.warning(f"[MT5] copy_rates_from_pos({pair}) returned None — {err} → synthétique")
            return self._generate_synthetic_data(pair, bars)
        df = pd.DataFrame(rates)
        df['time'] = pd.to_datetime(df['time'], unit='s')
        df = df.rename(columns={"tick_volume": "volume"})
        return df[['time', 'open', 'high', 'low', 'close', 'volume']]

    def _get_binance_data(self, pair: str, timeframe: str, bars: int) -> pd.DataFrame:
        tf_map = {"M1": "1m", "M5": "5m", "M15": "15m", "H1": "1h", "H4": "4h", "D1": "1d"}
        tf = tf_map.get(timeframe, "1h")
        klines = self.executor._broker_client.get_klines(
            symbol=pair.replace("USD", "USDT"), interval=tf, limit=bars
        )
        df = pd.DataFrame(klines, columns=[
            'time', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_volume', 'trades', 'taker_buy_base',
            'taker_buy_quote', 'ignore'
        ])
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        df['time'] = pd.to_datetime(df['time'], unit='ms')
        return df[['time', 'open', 'high', 'low', 'close', 'volume']]

    def _get_binance_public_data(self, pair: str, timeframe: str, bars: int) -> pd.DataFrame:
        """Données réelles Binance via API publique — aucune clé requise."""
        import requests
        tf_map = {"M1": "1m", "M5": "5m", "M15": "15m", "H1": "1h", "H4": "4h", "D1": "1d"}
        interval = tf_map.get(timeframe, "1h")
        symbol = pair.replace("USD", "USDT")
        try:
            resp = requests.get(
                "https://api.binance.com/api/v3/klines",
                params={"symbol": symbol, "interval": interval, "limit": bars},
                timeout=10,
            )
            resp.raise_for_status()
            klines = resp.json()
            df = pd.DataFrame(klines, columns=[
                'time', 'open', 'high', 'low', 'close', 'volume',
                'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                'taker_buy_quote', 'ignore'
            ])
            for col in ['open', 'high', 'low', 'close', 'volume']:
                df[col] = df[col].astype(float)
            df['time'] = pd.to_datetime(df['time'], unit='ms')
            logger.info(f"[Bot] Données Binance publiques chargées : {symbol} {interval} ({len(df)} bougies)")
            return df[['time', 'open', 'high', 'low', 'close', 'volume']]
        except Exception as e:
            logger.warning(f"[Bot] Binance public API échouée : {e} — fallback synthétique")
            return None

    def _generate_synthetic_data(self, pair: str, bars: int = 200) -> pd.DataFrame:
        """Données synthétiques pour mode demo/test."""
        np.random.seed(42)
        base_prices = {
            "XAUUSD": 2300.0, "BTCUSD": 65000.0,
            "EURUSD": 1.0850, "GBPUSD": 1.2700, "XAGUSD": 29.0,
        }
        base = base_prices.get(pair, 1.0)
        returns = np.random.normal(0, 0.001, bars)
        closes = base * np.cumprod(1 + returns)

        highs  = closes * (1 + np.abs(np.random.normal(0, 0.0005, bars)))
        lows   = closes * (1 - np.abs(np.random.normal(0, 0.0005, bars)))
        opens  = np.roll(closes, 1)
        opens[0] = closes[0]
        volumes = np.random.randint(100, 10000, bars).astype(float)

        return pd.DataFrame({
            'time':   pd.date_range(end=_utcnow(), periods=bars, freq='1h'),
            'open':   opens, 'high': highs, 'low': lows,
            'close':  closes, 'volume': volumes,
        })

    # ──────────────────────────────────────────
    # BOUCLE PRINCIPALE
    # ──────────────────────────────────────────

    async def trading_loop(self):
        """Boucle asynchrone principale d'analyse et de trading (multi-paires)."""
        logger.info("[Bot] Boucle de trading démarrée")
        interval_map = {
            "M1": 60, "M5": 300, "M15": 900,
            "H1": 3600, "H4": 14400, "D1": 86400,
        }

        while True:
            try:
                if self.running and self.risk_manager.bot_active:
                    pairs = list(self.active_pairs)

                    # 1. Vérifier SL/TP + trailing stop de toutes les paires
                    for pair in pairs:
                        df = self.get_market_data(pair, self.active_timeframe, bars=50)
                        if df is not None and len(df) >= 1:
                            current_price = float(df['close'].iloc[-1])

                            # Mode ALPHA : sortie ultra-rapide + trailing ATR serré
                            if config.ALPHA_MODE:
                                closes = df['close'].values
                                highs  = df['high'].values
                                lows   = df['low'].values
                                if len(closes) >= 15:
                                    tr = np.maximum(
                                        highs[-14:] - lows[-14:],
                                        np.maximum(
                                            np.abs(highs[-14:] - closes[-15:-1]),
                                            np.abs(lows[-14:] - closes[-15:-1]),
                                        )
                                    )
                                    _atr = float(np.mean(tr))
                                else:
                                    _atr = 0.0
                                self._apply_alpha_exit(current_price, pair, _atr)

                            else:
                                # Trailing stop gamma-based / DynamicRiskTrailing hors ALPHA
                                if config.TRAILING_STOP_ENABLED:
                                    self._apply_trailing_stops(pair, current_price, df)

                                # Time exits standards hors ALPHA : ALPHA gère déjà son expiration.
                                self._apply_time_tp(current_price, pair)
                                self._apply_time_sl(current_price, pair)

                            # Mi-chemin SL : déplace le SL au point médian entry→TP
                            self._apply_midpoint_sl(current_price, pair)

                            # DynamicTP : réduit le TP si le trade reste trop longtemps en perte
                            self._apply_dynamic_tp(current_price, pair)

                            closed_trades = self.executor.check_sl_tp(pair, current_price)
                            for trade in closed_trades:
                                _trail_remove_state(trade.id)
                                self.risk_manager.record_trade_result(
                                    trade.pnl, self.executor.get_balance()
                                )
                                self.tracker.record_trade(trade)
                                self._push_event("trade_close", {
                                    "id": str(trade.id),
                                    "pair": trade.pair,
                                    "direction": trade.direction.upper(),
                                    "strategy": trade.strategy or "",
                                    "setupType": trade.setup_type or "",
                                    "entryPrice": trade.entry,
                                    "exitPrice": trade.close_price,
                                    "sl": trade.stop_loss,
                                    "tp": trade.take_profit,
                                    "lot": trade.lot_size,
                                    "openTime": trade.open_time.strftime("%Y-%m-%dT%H:%M:%SZ") if trade.open_time else "",
                                    "closeTime": trade.close_time.strftime("%Y-%m-%dT%H:%M:%SZ") if trade.close_time else "",
                                    "pnl": trade.pnl,
                                    "closeReason": trade.close_reason or "",
                                })

                            # Livermore : vérifier les tranches 2/3 en attente
                            if config.LIVERMORE_ENABLED and pair in self._livermore_positions:
                                await self._check_livermore_tranches(pair, current_price)

                    # 2. Analyser et trader toutes les paires
                    if self.engine.active_strategy == "pairs" and len(pairs) >= 2:
                        # Pairs trading : stratégie inter-paires
                        await self._analyze_pairs_trade(pairs)
                    else:
                        # Stratégies mono-paire en parallèle
                        await asyncio.gather(
                            *[self._analyze_and_trade(pair) for pair in pairs],
                            return_exceptions=True,
                        )

                    # 3. Walk-Forward auto-optimisation TP/SL (périodique)
                    if config.QUANT_MODE:
                        try:
                            await self._run_wfa_sltp_scheduler()
                        except Exception as e:
                            logger.warning(f"[WFA SLTP] Scheduler ignoré : {e}")

                    # 4. Reset compteurs journaliers à minuit UTC
                    now = _utcnow()
                    if now.hour == 0 and now.minute < 1:
                        self.risk_manager.reset_daily()
                        await self.discord.send_stats(
                            self.tracker.format_daily_summary()
                        )

                    # 5. Push status SSE toutes les itérations (≤ 60 s en M1)
                    self._push_event("status", self._status_dict())

            except Exception as e:
                logger.error(f"[Bot] Erreur boucle : {e}", exc_info=True)

            if config.ALPHA_MODE:
                await asyncio.sleep(config.ALPHA_LOOP_INTERVAL)
            elif config.QUANT_MODE:
                await asyncio.sleep(config.QUANT_LOOP_INTERVAL)
            else:
                interval = interval_map.get(self.active_timeframe, 3600)
                await asyncio.sleep(interval)

    def _apply_trailing_stops(self, pair: str, current_price: float, df) -> None:
        """
        Ajuste dynamiquement le SL des trades ouverts.

        Priorité des chemins (premier qui s'applique) :
          0 — PRICE_LOCK_TRAIL_ENABLED : ratchet universel optionnel, désactivé
              par défaut pour ne pas court-circuiter les chemins 1/2
          1 — ATR_TRAIL_ENHANCED_ENABLED : DynamicRiskTrailing v15.0
              (multi-mode : ATR / Structural / MA / Composite)
          2 — Trail ATR inline + gamma (comportement historique)
        """
        open_trades = [t for t in self.executor.get_open_trades() if t.pair == pair]
        if not open_trades:
            return

        # ATR commun aux deux chemins
        closes = df['close'].values
        highs  = df['high'].values
        lows   = df['low'].values
        if len(closes) >= 15:
            tr = np.maximum(
                highs[-14:] - lows[-14:],
                np.maximum(
                    np.abs(highs[-14:] - closes[-15:-1]),
                    np.abs(lows[-14:] - closes[-15:-1]),
                )
            )
            atr = float(np.mean(tr))
        else:
            atr = 0.0

        # ── Chemin 0 : Price-lock ratchet universel ─────────────────────────
        # SL = current_price - buffer (BUY) / current_price + buffer (SELL)
        # Le buffer (ATR × PRICE_LOCK_TRAIL_BUFFER_ATR) évite une sortie
        # immédiate sur spread ou mèche de microstructure.
        # Ratchet : le SL ne peut que progresser vers le profit, jamais reculer.
        if getattr(config, "PRICE_LOCK_TRAIL_ENABLED", False):
            buf_mult = getattr(config, "PRICE_LOCK_TRAIL_BUFFER_ATR", 0.2)
            buffer   = atr * buf_mult if atr > 0 else 0.0
            for trade in open_trades:
                if trade.direction == "buy" and current_price > trade.entry:
                    new_sl = max(trade.stop_loss, current_price - buffer)
                    if new_sl > trade.stop_loss:
                        trade.stop_loss = new_sl
                        self.executor.update_sl_on_broker(trade, new_sl)
                        logger.info(
                            f"[PriceLock] {pair} BUY — SL {trade.stop_loss:.5f} → {new_sl:.5f}"
                            f" (prix={current_price:.5f} buf={buffer:.5f})"
                        )
                elif trade.direction == "sell" and current_price < trade.entry:
                    new_sl = min(trade.stop_loss, current_price + buffer)
                    if new_sl < trade.stop_loss:
                        trade.stop_loss = new_sl
                        self.executor.update_sl_on_broker(trade, new_sl)
                        logger.info(
                            f"[PriceLock] {pair} SELL — SL {trade.stop_loss:.5f} → {new_sl:.5f}"
                            f" (prix={current_price:.5f} buf={buffer:.5f})"
                        )
            return

        # ── Chemin 1 : DynamicRiskTrailing v15.0 ────────────────────────────
        if getattr(config, "ATR_TRAIL_ENHANCED_ENABLED", False):
            candle_range = float(highs[-1] - lows[-1]) if len(highs) >= 1 else 0.0
            for trade in open_trades:
                new_sl = self._dyn_trail.update(
                    trade_id=trade.id,
                    pair=pair,
                    current_price=current_price,
                    entry=trade.entry,
                    direction=trade.direction,
                    df=df,
                    current_sl=trade.stop_loss,
                    candle_close=True,
                    candle_range=candle_range,
                )
                if trade.direction == "buy" and new_sl > trade.stop_loss:
                    trade.stop_loss = new_sl
                    self.executor.update_sl_on_broker(trade, new_sl)
                elif trade.direction == "sell" and new_sl < trade.stop_loss:
                    trade.stop_loss = new_sl
                    self.executor.update_sl_on_broker(trade, new_sl)
            return

        # ── Chemin 2 : Trail inline historique ──────────────────────────────
        min_profit_pct  = config.TRAILING_STOP_MIN_PROFIT_PCT / 100
        trail_dist_mult = config.TRAILING_STOP_ATR_MULT
        be_rr           = config.TRAILING_BREAKEVEN_RR

        vol_regime = None
        try:
            vol_regime = self.engine.options_model.analyze_vol_regime(df, cache_key=f"{pair}_ts")
        except Exception:
            pass

        for trade in open_trades:
            if trade.direction == "buy":
                profit_pct = (current_price - trade.entry) / trade.entry
            else:
                profit_pct = (trade.entry - current_price) / trade.entry

            if profit_pct < min_profit_pct:
                continue

            sl_dist = abs(trade.entry - trade.stop_loss)
            if sl_dist == 0:
                continue

            # ── Phase 1 : Breakeven ─────────────────────────────────────────
            if profit_pct >= be_rr * (sl_dist / trade.entry):
                be_buffer = atr * 0.4 if atr > 0 else sl_dist * 0.05
                if trade.direction == "buy":
                    new_sl_be = trade.entry + be_buffer
                    if new_sl_be > trade.stop_loss:
                        trade.stop_loss = new_sl_be
                        self.executor.update_sl_on_broker(trade, new_sl_be)
                        logger.info(f"[Trailing] {pair} BUY — SL breakeven → {new_sl_be:.5f}")
                else:
                    new_sl_be = trade.entry - be_buffer
                    if new_sl_be < trade.stop_loss:
                        trade.stop_loss = new_sl_be
                        self.executor.update_sl_on_broker(trade, new_sl_be)
                        logger.info(f"[Trailing] {pair} SELL — SL breakeven → {new_sl_be:.5f}")

            # ── Phase 2 : ATR Trail (ou gamma trail si options_model disponible) ──
            trail_dist = atr * trail_dist_mult if atr > 0 else sl_dist * 0.5

            if vol_regime is not None:
                try:
                    new_sl = self.engine.options_model.gamma_trailing_stop(
                        entry=trade.entry,
                        current=current_price,
                        direction=trade.direction,
                        vol_regime=vol_regime,
                        base_atr=atr if atr > 0 else sl_dist * 0.5,
                    )
                except Exception:
                    new_sl = None
            else:
                new_sl = None

            if new_sl is None:
                if trade.direction == "buy":
                    new_sl = current_price - trail_dist
                else:
                    new_sl = current_price + trail_dist

            if trade.direction == "buy" and new_sl > trade.stop_loss:
                trade.stop_loss = new_sl
                self.executor.update_sl_on_broker(trade, new_sl)
                logger.debug(f"[Trailing] {pair} BUY trail — SL → {new_sl:.5f}")
            elif trade.direction == "sell" and new_sl < trade.stop_loss:
                trade.stop_loss = new_sl
                self.executor.update_sl_on_broker(trade, new_sl)
                logger.debug(f"[Trailing] {pair} SELL trail — SL → {new_sl:.5f}")

    def _apply_alpha_exit(self, current_price: float, pair: str, atr: float) -> None:
        """
        Mode ALPHA — Gestionnaire de sortie ultra-rapide (< ALPHA_MAX_DURATION_SEC s).

        Pour chaque trade ALPHA ouvert sur cette paire :
          1. Expiration  : elapsed >= max_dur → fermeture forcée immédiate
          2. Breakeven   : profit >= ATR × be_mult → SL = entry
                           (seuil plus haut pour paires volatiles afin d'éviter les
                            faux reculs de microstructure)
          3. Trail progressif (3 phases selon elapsed / max_dur) :
               Phase 1 (0–40%)  : ATR × 0.80 → le trade respire, on laisse partir
               Phase 2 (40–75%) : ATR × 0.35 → serrage progressif
               Phase 3 (75–100%): ATR × 0.12 → verrouillage max avant l'expiration
             La phase avance avec le temps pour minimiser l'exposition résiduelle.
        """
        if not config.ALPHA_MODE:
            return

        now       = _utcnow()
        max_dur   = float(config.ALPHA_MAX_DURATION_SEC)
        is_volatile = pair.upper() in getattr(config, "ALPHA_VOLATILE_PAIRS", set())

        # Seuil BE : plus large pour les paires volatiles (micro-retracements normaux)
        be_mult = (
            getattr(config, "ALPHA_VOLATILE_BE_ATR_MULT", 0.20)
            if is_volatile else
            config.ALPHA_BREAKEVEN_ATR_MULT
        )
        be_dist_thr = atr * be_mult if atr > 0 else 0.0

        phase1_pct = getattr(config, "ALPHA_TRAIL_PHASE_1_PCT", 0.40)
        phase2_pct = getattr(config, "ALPHA_TRAIL_PHASE_2_PCT", 0.75)
        mult_early = getattr(config, "ALPHA_TRAIL_EARLY_MULT",  0.80)
        mult_mid   = getattr(config, "ALPHA_TRAIL_MID_MULT",    0.35)
        mult_late  = getattr(config, "ALPHA_TRAIL_LATE_MULT",   0.12)

        for trade in list(self.executor.get_open_trades()):
            if trade.pair != pair:
                continue

            elapsed     = (now - trade.open_time).total_seconds()
            elapsed_pct = elapsed / max_dur if max_dur > 0 else 1.0

            # ── Sortie forcée à expiration ──────────────────────────────────
            if elapsed >= max_dur:
                logger.info(
                    f"[Alpha] {pair} {trade.id} — expiration {elapsed:.1f}s "
                    f"→ fermeture forcée @ {current_price}"
                )
                self.executor.close_trade(trade.id, current_price, reason="alpha_expire")
                continue

            # ── Trail progressif : multiplicateur dépend de la phase temporelle ──
            if elapsed_pct < phase1_pct:
                trail_mult = mult_early    # Laisse respirer
            elif elapsed_pct < phase2_pct:
                trail_mult = mult_mid      # Serrage intermédiaire
            else:
                trail_mult = mult_late     # Verrouillage agressif
            trail_dist = atr * trail_mult if atr > 0 else 0.0

            # ── Profit courant ──────────────────────────────────────────────
            if trade.direction == "buy":
                profit_dist = current_price - trade.entry
            else:
                profit_dist = trade.entry - current_price

            # ── Breakeven ──────────────────────────────────────────────────
            if be_dist_thr > 0 and profit_dist >= be_dist_thr:
                new_be = trade.entry
                if trade.direction == "buy" and new_be > trade.stop_loss:
                    trade.stop_loss = new_be
                    self.executor.update_sl_on_broker(trade, new_be)
                    logger.info(
                        f"[Alpha] {pair} {trade.id} BUY — BE @ {new_be:.5f} "
                        f"({elapsed:.1f}s / {max_dur:.0f}s, "
                        f"phase={'early' if elapsed_pct < phase1_pct else 'mid' if elapsed_pct < phase2_pct else 'late'})"
                    )
                elif trade.direction == "sell" and new_be < trade.stop_loss:
                    trade.stop_loss = new_be
                    self.executor.update_sl_on_broker(trade, new_be)
                    logger.info(
                        f"[Alpha] {pair} {trade.id} SELL — BE @ {new_be:.5f} "
                        f"({elapsed:.1f}s / {max_dur:.0f}s)"
                    )

            # ── Trail actif (uniquement si le trade avance dans la bonne direction) ──
            if trail_dist > 0 and profit_dist > 0:
                if trade.direction == "buy":
                    new_sl = current_price - trail_dist
                    if new_sl > trade.stop_loss:
                        trade.stop_loss = new_sl
                        self.executor.update_sl_on_broker(trade, new_sl)
                        logger.debug(
                            f"[Alpha] {pair} {trade.id} BUY trail×{trail_mult} "
                            f"→ SL={new_sl:.5f} ({elapsed:.1f}s)"
                        )
                else:
                    new_sl = current_price + trail_dist
                    if new_sl < trade.stop_loss:
                        trade.stop_loss = new_sl
                        self.executor.update_sl_on_broker(trade, new_sl)
                        logger.debug(
                            f"[Alpha] {pair} {trade.id} SELL trail×{trail_mult} "
                            f"→ SL={new_sl:.5f} ({elapsed:.1f}s)"
                        )

    def _apply_time_tp(self, current_price: float, pair: str) -> None:
        """
        Applique la logique Time-TP sur les trades ouverts d'une paire.
        Déclenché si le trade dépasse `timetp_seconds` secondes sans atteindre son TP.

        Actions :
          reduce_to_price — Déplace le TP au prix actuel
          halve           — Coupe le TP de 50% (distance entry→TP)
          reduce_to_pct   — Réduit à timetp_tp_cible % de la distance entry→TP
          close           — Force la fermeture du trade
        """
        if not self.timetp_enabled:
            return

        now = _utcnow()
        for trade in list(self.executor.get_open_trades()):
            if trade.pair != pair:
                continue
            elapsed = (now - trade.open_time).total_seconds()
            if elapsed < self.timetp_seconds:
                continue

            # Filtre retrace : ne déclencher que si le prix a reculé de X% depuis le TP
            if self.timetp_retrace is not None:
                max_tp = trade.take_profit
                if trade.direction == "buy":
                    pct_retrace = (max_tp - current_price) / max_tp * 100 if max_tp > 0 else 0
                else:
                    pct_retrace = (current_price - max_tp) / abs(max_tp) * 100 if max_tp != 0 else 0
                if pct_retrace < self.timetp_retrace:
                    continue

            old_tp = trade.take_profit
            action = self.timetp_action

            if action == "close":
                trade.close_reason = "timetp"
                self.executor.close_trade(trade.id, current_price, reason="timetp")
                logger.info(f"[TimeTP] {pair} {trade.id} — fermé après {elapsed:.0f}s (close)")
                continue

            if action == "reduce_to_price":
                new_tp = current_price
            elif action == "halve":
                full_dist = abs(old_tp - trade.entry)
                new_dist  = full_dist * 0.5
                new_tp = (
                    trade.entry + new_dist if trade.direction == "buy"
                    else trade.entry - new_dist
                )
            elif action == "reduce_to_pct":
                full_dist = abs(old_tp - trade.entry)
                new_dist  = full_dist * self.timetp_tp_cible
                new_tp = (
                    trade.entry + new_dist if trade.direction == "buy"
                    else trade.entry - new_dist
                )
            else:
                continue

            # N'appliquer que si le nouveau TP se rapproche du prix (protection des gains)
            if trade.direction == "buy" and new_tp < old_tp:
                trade.take_profit = new_tp
                trade.timetp_triggered = True
                self.executor.update_sltp_on_broker(trade, trade.stop_loss, new_tp)
                logger.info(
                    f"[TimeTP] {pair} {trade.id} — TP {old_tp:.5f} → {new_tp:.5f}"
                    f" ({action}, {elapsed:.0f}s)"
                )
            elif trade.direction == "sell" and new_tp > old_tp:
                trade.take_profit = new_tp
                trade.timetp_triggered = True
                self.executor.update_sltp_on_broker(trade, trade.stop_loss, new_tp)
                logger.info(
                    f"[TimeTP] {pair} {trade.id} — TP {old_tp:.5f} → {new_tp:.5f}"
                    f" ({action}, {elapsed:.0f}s)"
                )

    def _apply_time_sl(self, current_price: float, pair: str) -> None:
        """
        Applique la logique Time-SL sur les trades ouverts d'une paire.
        Déclenché si le trade dépasse `timesl_seconds` secondes sans atteindre son SL ou TP.

        Actions :
          breakeven       — Déplace le SL au prix d'entrée
          reduce_to_price — Déplace le SL au prix actuel (dans le sens favorable)
          halve           — Coupe la distance entry→SL de 50% (SL se rapproche de l'entry)
          reduce_to_pct   — Réduit à timesl_sl_cible % de la distance entry→SL
          close           — Force la fermeture du trade

        Filtre `advance` : ne se déclenche que si le prix a avancé d'au moins X%
        de la distance entry→TP dans la bonne direction.
        """
        if not self.timesl_enabled:
            return

        now = _utcnow()
        for trade in list(self.executor.get_open_trades()):
            if trade.pair != pair:
                continue
            elapsed = (now - trade.open_time).total_seconds()
            if elapsed < self.timesl_seconds:
                continue

            # Filtre advance : ne déclencher que si le prix a progressé de X% vers le TP
            if self.timesl_advance is not None:
                entry = trade.entry
                tp    = trade.take_profit
                full_dist = abs(tp - entry) if tp and tp != 0 else None
                if full_dist and full_dist > 0:
                    if trade.direction == "buy":
                        pct_advance = (current_price - entry) / full_dist * 100
                    else:
                        pct_advance = (entry - current_price) / full_dist * 100
                    if pct_advance < self.timesl_advance:
                        continue

            old_sl = trade.stop_loss
            action = self.timesl_action

            if action == "close":
                trade.close_reason = "timesl"
                self.executor.close_trade(trade.id, current_price, reason="timesl")
                logger.info(f"[TimeSL] {pair} {trade.id} — fermé après {elapsed:.0f}s (close)")
                continue

            if action == "breakeven":
                new_sl = trade.entry
            elif action == "reduce_to_price":
                new_sl = current_price
            elif action == "halve":
                full_dist = abs(trade.entry - old_sl)
                new_dist  = full_dist * 0.5
                new_sl = (
                    trade.entry - new_dist if trade.direction == "buy"
                    else trade.entry + new_dist
                )
            elif action == "reduce_to_pct":
                full_dist = abs(trade.entry - old_sl)
                new_dist  = full_dist * self.timesl_sl_cible
                new_sl = (
                    trade.entry - new_dist if trade.direction == "buy"
                    else trade.entry + new_dist
                )
            else:
                continue

            # N'appliquer que si le nouveau SL est plus favorable (se rapproche de l'entry ou au-delà)
            if trade.direction == "buy" and new_sl > old_sl:
                trade.stop_loss = new_sl
                trade.timesl_triggered = True
                self.executor.update_sltp_on_broker(trade, new_sl, trade.take_profit)
                logger.info(
                    f"[TimeSL] {pair} {trade.id} — SL {old_sl:.5f} → {new_sl:.5f}"
                    f" ({action}, {elapsed:.0f}s)"
                )
            elif trade.direction == "sell" and new_sl < old_sl:
                trade.stop_loss = new_sl
                trade.timesl_triggered = True
                self.executor.update_sltp_on_broker(trade, new_sl, trade.take_profit)
                logger.info(
                    f"[TimeSL] {pair} {trade.id} — SL {old_sl:.5f} → {new_sl:.5f}"
                    f" ({action}, {elapsed:.0f}s)"
                )

    def _apply_midpoint_sl(self, current_price: float, pair: str) -> None:
        """
        Sécurité mi-chemin : quand le prix atteint le point médian entry→TP,
        déplace le SL à ce même niveau pour verrouiller 50% du gain potentiel.

        Formule :
          midpoint = entry + (TP - entry) / 2   (BUY)
          midpoint = entry - (entry - TP) / 2   (SELL)

        Le déclenchement est unique par trade (midpoint_sl_triggered).
        """
        if not config.MIDPOINT_SL_ENABLED:
            return

        for trade in list(self.executor.get_open_trades()):
            if trade.pair != pair or trade.midpoint_sl_triggered:
                continue

            if trade.direction == "buy":
                midpoint = trade.entry + (trade.take_profit - trade.entry) / 2.0
                if current_price >= midpoint and midpoint > trade.stop_loss:
                    trade.stop_loss = midpoint
                    trade.midpoint_sl_triggered = True
                    self.executor.update_sl_on_broker(trade, midpoint)
                    logger.info(
                        f"[MidpointSL] {pair} {trade.id} BUY — prix={current_price:.5f} "
                        f"≥ midpoint={midpoint:.5f} → SL déplacé à {midpoint:.5f}"
                    )
            else:
                midpoint = trade.entry - (trade.entry - trade.take_profit) / 2.0
                if current_price <= midpoint and midpoint < trade.stop_loss:
                    trade.stop_loss = midpoint
                    trade.midpoint_sl_triggered = True
                    self.executor.update_sl_on_broker(trade, midpoint)
                    logger.info(
                        f"[MidpointSL] {pair} {trade.id} SELL — prix={current_price:.5f} "
                        f"≤ midpoint={midpoint:.5f} → SL déplacé à {midpoint:.5f}"
                    )

    def _apply_dynamic_tp(self, current_price: float, pair: str) -> None:
        """
        DynamicTP : réduit progressivement le TP d'un trade en perte
        selon la durée et la profondeur de la perte.

        Tiers (config.DYNAMIC_TP_TIERS) :
          Tier 1 (depth 0–25%)  → TP = entry + 60% du TP original
          Tier 2 (depth 25–50%) → TP = entry + 20% du TP original
          Tier 3 (depth 50–75%) → TP = entry − 10% de sl_dist  (mini-loss exit)
          Tier 4 (depth 75–100%)→ TP = entry − 20% de sl_dist  (sortie rapide)

        Conditions :
          - N secondes continues en perte (config.DYNAMIC_TP_SECONDS[timeframe])
          - Timer reset si prix revient en profit
          - Tiers s'escaladent uniquement (jamais en arrière)
        """
        if not config.DYNAMIC_TP_ENABLED:
            return

        now = time.time()
        loss_threshold = config.DYNAMIC_TP_SECONDS.get(self.active_timeframe, 60)

        for trade in list(self.executor.get_open_trades()):
            if trade.pair != pair or trade.status != "open":
                continue

            entry   = trade.entry
            sl_dist = abs(entry - trade.stop_loss)
            if sl_dist == 0:
                continue

            # Référence TP originale (sécurité pour les trades pré-feature)
            if trade.take_profit_original == 0.0:
                trade.take_profit_original = trade.take_profit
            tp_dist_original = abs(trade.take_profit_original - entry)
            if tp_dist_original == 0:
                continue

            # Calcul de la profondeur de perte [0 = entry, 1 = SL]
            if trade.direction == "buy":
                in_loss = current_price < entry
                depth   = (entry - current_price) / sl_dist if in_loss else 0.0
            else:
                in_loss = current_price > entry
                depth   = (current_price - entry) / sl_dist if in_loss else 0.0

            # Prix revenu en profit → reset timer (les tiers acquis restent)
            if not in_loss:
                if trade.loss_start_time is not None:
                    trade.loss_start_time = None
                continue

            # Premier tick en perte → démarrer le chrono
            if trade.loss_start_time is None:
                trade.loss_start_time = now
                continue

            time_in_loss = now - trade.loss_start_time
            if time_in_loss < loss_threshold:
                continue  # Pas encore assez de temps en perte

            # Trouver le tier applicable à cette profondeur
            applicable_tier   = 0
            applicable_factor = None
            for i, (depth_max, tp_factor) in enumerate(config.DYNAMIC_TP_TIERS, start=1):
                if depth <= depth_max:
                    applicable_tier   = i
                    applicable_factor = tp_factor
                    break

            if applicable_factor is None:
                continue  # Depth hors limites (> 1.0, déjà au SL)
            if applicable_tier <= trade.dynamic_tp_tier:
                continue  # Tier déjà appliqué ou moins agressif

            # Calcul du nouveau TP
            if applicable_factor >= 0:
                # TP reste du côté profit
                new_tp = (
                    entry + tp_dist_original * applicable_factor
                    if trade.direction == "buy"
                    else entry - tp_dist_original * applicable_factor
                )
            else:
                # TP passe sous l'entrée (sortie mini-perte acceptée)
                new_tp = (
                    entry - sl_dist * abs(applicable_factor)
                    if trade.direction == "buy"
                    else entry + sl_dist * abs(applicable_factor)
                )

            # Sécurité : le TP ne doit que se réduire (jamais s'élargir)
            if trade.direction == "buy"  and new_tp >= trade.take_profit:
                continue
            if trade.direction == "sell" and new_tp <= trade.take_profit:
                continue

            old_tp = trade.take_profit
            trade.take_profit      = new_tp
            trade.dynamic_tp_tier  = applicable_tier
            self.executor.update_sltp_on_broker(trade, trade.stop_loss, new_tp)
            logger.info(
                f"[DynamicTP] {pair} {trade.id} {trade.direction.upper()} "
                f"Tier {applicable_tier} | depth={depth:.0%} | "
                f"en perte depuis {time_in_loss:.0f}s | "
                f"TP {old_tp:.5f} → {new_tp:.5f}"
            )

    async def _run_wfa_sltp_scheduler(self) -> None:
        """
        Walk-Forward auto-optimisation des seuils QUANT_TP_PCT / QUANT_SL_PCT.

        Déclenché périodiquement (WFA_SLTP_INTERVAL_HOURS). Pour chaque paire active,
        lance un backtest sur WFA_SLTP_BARS barres récentes avec toutes les combos
        (tp_pct × sl_pct). Applique le meilleur combo si WFA_AUTO_APPLY = True.
        """
        if not config.WFA_SLTP_ENABLED or config.WFA_SLTP_INTERVAL_HOURS == 0:
            return

        now = _utcnow()
        if self._last_wfa_sltp_time is not None:
            elapsed_h = (now - self._last_wfa_sltp_time).total_seconds() / 3600
            if elapsed_h < config.WFA_SLTP_INTERVAL_HOURS:
                return

        self._last_wfa_sltp_time = now
        strategy = self.engine.active_strategy
        logger.info(f"[WFA SLTP] Démarrage auto-opt TP/SL | stratégie={strategy}")

        # Agréger les résultats sur toutes les paires actives
        # (exécution en thread pour ne pas bloquer la boucle asyncio)
        tp_sl_scores: dict = {}  # (tp_pct, sl_pct) → liste de scores
        loop = asyncio.get_event_loop()
        for pair in list(self.active_pairs):
            df = self.get_market_data(pair, self.active_timeframe, bars=config.WFA_SLTP_BARS)
            if df is None or len(df) < 150:
                continue
            try:
                result = await loop.run_in_executor(
                    None,
                    lambda p=pair, d=df: self.optimizer.run_wfa_quant_sltp(
                        d, self.engine, p, strategy,
                        tp_values=config.WFA_SLTP_TP_VALUES,
                        sl_values=config.WFA_SLTP_SL_VALUES,
                    )
                )
            except Exception as e:
                logger.warning(f"[WFA SLTP] Erreur paire {pair} : {e}")
                continue
            if result:
                key = (result["tp_pct"], result["sl_pct"])
                tp_sl_scores.setdefault(key, []).append(result["score"])

        if not tp_sl_scores:
            logger.warning("[WFA SLTP] Aucun résultat — seuils inchangés")
            return

        # Meilleur combo = score moyen maximal sur toutes les paires
        best_key = max(tp_sl_scores, key=lambda k: sum(tp_sl_scores[k]) / len(tp_sl_scores[k]))
        best_tp, best_sl = best_key
        avg_score = sum(tp_sl_scores[best_key]) / len(tp_sl_scores[best_key])

        logger.info(
            f"[WFA SLTP] Meilleur combo global → TP={best_tp}% SL={best_sl}% "
            f"(score moyen={avg_score:.4f} sur {len(self.active_pairs)} paires)"
        )

        if config.WFA_AUTO_APPLY:
            old_tp = config.QUANT_TP_PCT
            old_sl = config.QUANT_SL_PCT
            config.QUANT_TP_PCT = best_tp
            config.QUANT_SL_PCT = best_sl
            logger.info(
                f"[WFA SLTP] Paramètres appliqués : TP {old_tp}% → {best_tp}% | "
                f"SL {old_sl}% → {best_sl}%"
            )
            msg = (
                f"🔄 *WFA SLTP auto-opt*\n"
                f"TP : `{old_tp}%` → `{best_tp}%`\n"
                f"SL : `{old_sl}%` → `{best_sl}%`\n"
                f"Score moyen : `{avg_score:.4f}`"
            )
            await self.discord.send_stats(msg)

    def _get_news_items(self, pair: str) -> list:
        """
        Récupère les news items pour une paire (scraper en priorité, fallback NewsFilter).
        Retourne une liste de NewsItem avec timestamps pour la pondération temporelle.
        """
        if _HAS_SCRAPER and _news_scraper is not None:
            try:
                return _news_scraper.fetch(pair, hours_ahead=6)
            except Exception as exc:
                logger.debug(f"[Bot] NewsScraper échoué pour {pair}: {exc}")

        # Fallback : titres du calendrier économique (sans timestamps précis)
        try:
            from news_scraper import NewsItem as _NI
            from datetime import timezone as _tz
            events = self.news_filter.get_upcoming_events(hours=24, pair=pair)
            now = datetime.now(timezone.utc)
            return [
                _NI(headline=e.title, source="news_filter",
                    timestamp=now, impact="medium")
                for e in events if getattr(e, "title", None)
            ]
        except Exception:
            return []

    async def _analyze_and_trade(self, pair: str):
        """Analyse le marché pour une paire et exécute un trade si signal valide."""
        tf = self.active_timeframe
        pair = pair.upper()

        _silver_exec_pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
        _silver_source_pair = getattr(config, "SILVER_SIGNAL_SOURCE_PAIR", "XAUUSD").upper()
        _silver_follow_gold = bool(
            getattr(config, "SILVER_MODE_ENABLED", False)
            and pair == _silver_exec_pair
        )
        analysis_pair = _silver_source_pair if _silver_follow_gold else pair
        _silver_strategy_restore = None

        if _silver_follow_gold:
            _silver_strategy_restore = self.engine.active_strategy
            self.engine.active_strategy = "fractal_smc"
            config.ACTIVE_STRATEGY = "fractal_smc"
            config.SMC_FRACTAL_ENABLED = True
            logger.info(f"[SilverMode] {pair} suit les signaux {analysis_pair} via fractal_smc")

        # Vérifier le nombre de trades déjà ouverts sur cette paire
        pair_trades = [t for t in self.executor.get_open_trades() if t.pair == pair]
        max_per_pair = config.MAX_TRADES_PER_PAIR
        if max_per_pair > 0 and len(pair_trades) >= max_per_pair:
            logger.info(f"[Bot] {pair} — {len(pair_trades)}/{max_per_pair} trades ouverts, skip")
            return

        # Filtre news
        _news_strat_override = False
        allowed, reason = self.news_filter.is_trading_allowed(pair)
        if not allowed:
            if (
                config.NEWS_VOLATILITY_FALLBACK
                and self.engine.active_strategy != "volatility"
                and not _silver_follow_gold
            ):
                logger.info(f"[Bot] {pair} news blackout → switch volatility (raison: {reason})")
                _prev_news_strat    = self.engine.active_strategy
                _news_strat_override = True
                self.engine.active_strategy = "volatility"
            else:
                logger.info(f"[Bot] {pair} — trading bloqué : {reason}")
                return

        # Filtre spread Bid-Ask (Strauss microstructure — SOR)
        # En mode quant les cibles sont petites : un spread trop large annule le profit
        if config.QUANT_MAX_SPREAD_PCT > 0:
            spread_pct = self.executor.get_spread_pct(pair)
            _spread_limit = config.QUANT_MAX_SPREAD_PCT_PAIRS.get(
                pair.upper(), config.QUANT_MAX_SPREAD_PCT
            )
            if spread_pct > _spread_limit:
                logger.info(
                    f"[Bot] {pair} — spread trop large "
                    f"({spread_pct*100:.4f}% > {_spread_limit*100:.4f}%), skip"
                )
                return

        # Données marché LTF
        df = self.get_market_data(analysis_pair, tf, bars=200)
        if df is None or len(df) < 50:
            logger.warning(f"[Bot] {pair} — données insuffisantes")
            return

        # ── MTF-SMC : charger tous les timeframes requis ──
        _MTF_TF_SECONDS = {
            "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
            "H1": 3600, "H4": 14400, "D1": 86400,
        }

        dfs_by_tf: dict = {}
        _needs_multi_tf = (
            (config.MTF_SMC_ENABLED     and self.engine.active_strategy in ("mtfsmc", "auto"))
            or (self.engine.active_strategy == "fractal_smc")
            or (config.SMC_FRACTAL_ENABLED and self.engine.active_strategy == "auto")
        )
        if _needs_multi_tf:
            all_tfs = list(dict.fromkeys(
                config.MTF_SMC_LAYERS + config.MTF_SMC_EXEC_TFS
            ))
            for _tf in all_tfs:
                _bars = config.MTF_SMC_BARS.get(_tf, 200)
                _df   = self.get_market_data(analysis_pair, _tf, bars=_bars)
                if _df is not None and len(_df) >= 20:
                    # Vérification de fraîcheur : rejeter les TFs dont la dernière
                    # bougie est trop ancienne (> 2 × durée de la bougie) pour éviter
                    # que les niveaux structurels H4/H1 calculés sur données périmées
                    # faussent les décisions d'exécution sur M1.
                    _stale = False
                    try:
                        # Lire depuis la colonne 'time' si présente, sinon depuis l'index
                        if 'time' in _df.columns:
                            _raw_idx = _df['time'].iloc[-1]
                        else:
                            _raw_idx = _df.index[-1]
                        if isinstance(_raw_idx, pd.Timestamp):
                            _last_ts = _raw_idx
                            if _last_ts.tzinfo is None:
                                _last_ts = _last_ts.tz_localize("UTC")
                        else:
                            # Entier Python ou numpy (int64, float64…) — Unix timestamp en secondes
                            _last_ts = pd.Timestamp(int(_raw_idx), unit='s', tz='UTC')
                        _tf_sec  = _MTF_TF_SECONDS.get(_tf.upper(), 3600)
                        _age_sec = (pd.Timestamp.now(tz="UTC") - _last_ts).total_seconds()
                        _stale   = _age_sec > _tf_sec * 2
                    except Exception:
                        pass  # impossible de vérifier → accepter par défaut
                    if _stale:
                        logger.warning(
                            f"[Bot] {pair} MTF-SMC — {_tf} données périmées "
                            f"(dernière bougie {_age_sec:.0f}s), TF ignoré"
                        )
                        continue
                    dfs_by_tf[_tf] = _df
                    logger.debug(f"[Bot] {pair} MTF-SMC — {_tf} chargé ({len(_df)} barres)")

        # Données HTF pour Price Action / Stalking multi-timeframe (H1/H4 → M1/M5)
        htf_df = None
        _need_pa_htf = (
            config.PA_HTF_ENABLED
            and self.engine.active_strategy == "priceaction"
        )
        _need_stalking_htf = (
            self.engine.active_strategy in ("stalking", "auto")
        )
        _need_smc_htf = (
            getattr(config, "SMC_HTF_BIAS_ENABLED", False)
            and self.engine.active_strategy in ("smc", "ict")
        )
        if (_need_pa_htf or _need_stalking_htf or _need_smc_htf) and config.PA_HTF_TIMEFRAME != tf:
            htf_bars = max(config.PA_HTF_BARS, config.STALKING_HTF_BARS)
            htf_df = self.get_market_data(analysis_pair, config.PA_HTF_TIMEFRAME, bars=htf_bars)
            if htf_df is not None:
                logger.debug(
                    f"[Bot] {pair} — HTF {config.PA_HTF_TIMEFRAME} chargé "
                    f"({len(htf_df)} barres)"
                )

        # News items pour le filtre sentiment (avec timestamps → pondération temporelle)
        news_items = self._get_news_items(analysis_pair) if config.SENTIMENT_ENABLED else None

        # ── Détection panique ──
        if config.PANIC_MODE != "off":
            _sent = None
            if news_items:
                scores = [getattr(n, "sentiment", 0) for n in news_items if hasattr(n, "sentiment")]
                if scores:
                    _sent = sum(scores) / len(scores)
            panic_state = self.panic_detector.check(df, sentiment_score=_sent)
            if panic_state.is_panic:
                if config.PANIC_MODE == "circuit_breaker" and not self._panic_circuit_open:
                    self._panic_circuit_open = True
                    self.running = False
                    await self.discord.send_alert(
                        f"🚨 CIRCUIT BREAKER — {pair} | RSI={panic_state.rsi:.1f} "
                        f"| Vol={panic_state.vol_ratio:.2f}x | /panic off pour réactiver"
                    )
                    self._push_event("panic", {
                        "triggered": True,
                        "mode": "circuit_breaker",
                        "reason": f"RSI={panic_state.rsi:.1f} Vol={panic_state.vol_ratio:.2f}x",
                    })
                    return
                elif config.PANIC_MODE == "contrarian" and not config.SIGNAL_INVERT:
                    self.panic_detector.activate_contrarian()
                    await self.discord.send_alert(
                        f"⚠️ PANIC CONTRARIAN actif sur {pair} ({config.PANIC_CONTRARIAN_BARS} barres)"
                    )
                    self._push_event("panic", {
                        "triggered": True,
                        "mode": "contrarian",
                        "reason": f"RSI={panic_state.rsi:.1f} Vol={panic_state.vol_ratio:.2f}x",
                    })
            else:
                if self.panic_detector.contrarian_bars_remaining > 0:
                    expired = self.panic_detector.tick_contrarian()
                    if expired:
                        await self.discord.send_alert("ℹ️ Panic contrarian expiré — reset auto.")

        # ── Détection du régime de marché (Dow Theory + E. Chan) ──
        regime_state: Optional[RegimeState] = None
        if config.REGIME_DETECTION_ENABLED:
            regime_state = self.regime_detector.detect(df, analysis_pair)
            logger.info(self.regime_detector.report(regime_state, analysis_pair))

            # Circuit breaker : régime de capitulation/panique
            if regime_state.name == "panic" and config.REGIME_CIRCUIT_BREAKER:
                logger.info(
                    f"[Regime] {pair} — trade bloqué (regime PANIC, "
                    f"conf={regime_state.confidence:.0%})"
                )
                return

            # Override stratégie selon régime (si activé ET override défini)
            if (
                config.REGIME_AUTO_STRATEGY
                and regime_state.strategy_override
                and regime_state.confidence >= config.REGIME_CONFIDENCE_MIN
                and not _silver_follow_gold
            ):
                prev = self.engine.active_strategy
                self.engine.active_strategy = regime_state.strategy_override
                if prev != regime_state.strategy_override:
                    logger.info(
                        f"[Regime] {pair} strategie override : "
                        f"{prev} -> {regime_state.strategy_override} "
                        f"(regime={regime_state.name})"
                    )

        # Signal stratégie (+ filtre sentiment multicouche intégré)
        signal = self.engine.run(df, analysis_pair, news_items=news_items, htf_df=htf_df, dfs_by_tf=dfs_by_tf or None)
        if _news_strat_override:
            self.engine.active_strategy = _prev_news_strat
        if regime_state is not None and config.REGIME_AUTO_STRATEGY and regime_state.strategy_override:
            self.engine.active_strategy = prev
        elif _silver_follow_gold and _silver_strategy_restore is not None:
            self.engine.active_strategy = _silver_strategy_restore
        logger.info(
            f"[Bot] {pair} {tf} | Signal={signal.valid} "
            f"| dir={signal.direction} | conf={signal.confidence:.2f}"
        )

        if not signal.valid:
            logger.info(f"[Bot] {pair} — pas de signal : {signal.reason}")
            return

        # ── Filtre Timing Strauss (Kill Zone + RSI50 gate + biais intraday + MTF) ──
        if _silver_follow_gold:
            stat_bars = max(getattr(config, "SILVER_STAT_WINDOW", 120) + 20, 160)
            silver_df = self.get_market_data(pair, tf, bars=stat_bars)
            if silver_df is None or len(silver_df) < 2:
                logger.warning(f"[SilverMode] {pair} donnees silver insuffisantes pour executer le signal or")
                return

            if getattr(config, "SILVER_CORRELATION_ENABLED", True):
                corr_decision = self.silver_correlation.evaluate(
                    gold_df=df,
                    silver_df=silver_df,
                    gold_signal_direction=signal.direction,
                )
                if not corr_decision.tradable:
                    logger.info(f"[SilverCorr v18] {pair} bloque: {corr_decision.reason}")
                    return
                signal.confluence.extend(corr_decision.confluence)
                signal.confidence = min(
                    1.0,
                    signal.confidence
                    * (1.0 + min(abs(corr_decision.z_score), 3.0) * 0.05)
                )
                signal.reason = (
                    f"{getattr(signal, 'reason', '')} | SilverCorr v18: "
                    f"{corr_decision.reason}"
                ).strip(" |")
                logger.info(
                    f"[SilverCorr v18] {analysis_pair}->{pair} OK | "
                    f"r={corr_decision.pearson:.2f} "
                    f"coint={corr_decision.coint_pvalue:.3f} "
                    f"adf={corr_decision.adf_pvalue:.3f} "
                    f"z={corr_decision.z_score:.2f} "
                    f"bias={corr_decision.direction_bias}"
                )

            silver_entry = float(silver_df["close"].iloc[-1])
            gold_entry = float(getattr(signal, "entry", 0.0) or df["close"].iloc[-1])
            gold_sl = float(getattr(signal, "stop_loss", gold_entry))
            gold_tp = float(getattr(signal, "take_profit", gold_entry))
            if gold_entry <= 0 or silver_entry <= 0:
                logger.warning(f"[SilverMode] {pair} prix source/execution invalide")
                return

            sl_pct = abs(gold_entry - gold_sl) / gold_entry
            tp_pct = abs(gold_tp - gold_entry) / gold_entry
            signal.entry = silver_entry
            if signal.direction == "buy":
                signal.stop_loss = silver_entry * (1.0 - sl_pct)
                signal.take_profit = silver_entry * (1.0 + tp_pct)
            else:
                signal.stop_loss = silver_entry * (1.0 + sl_pct)
                signal.take_profit = silver_entry * (1.0 - tp_pct)

            signal.setup_type = f"{getattr(signal, 'setup_type', '') or 'fractal_smc'}_GOLD_LEAD"
            logger.info(
                f"[SilverMode] Signal {analysis_pair} converti sur {pair} | "
                f"entry={signal.entry:.5f} SL={signal.stop_loss:.5f} TP={signal.take_profit:.5f}"
            )

        rsi_series = None
        try:
            rsi_series = self._market_analyzer.calculate_rsi(df["close"])
        except Exception:
            pass

        ltf_df = None
        if config.MTF_CONFIRMATION_ENABLED:
            ltf_tf = config.MTF_LTF_MAP.get(tf)
            if ltf_tf and ltf_tf != tf:
                ltf_df = self.get_market_data(pair, ltf_tf, bars=config.MTF_LTF_BARS)

        _mkt_structure = ""
        try:
            if signal.market_condition is not None:
                _mkt_structure = str(getattr(signal.market_condition, "structure", "")).lower()
        except Exception:
            pass

        timing_ok, timing_factor = self.timing_filter.allow_trade(
            pair                       = pair,
            direction                  = signal.direction,
            rsi_series                 = rsi_series,
            ltf_df                     = ltf_df,
            df                         = df,
            mtf_enabled                = config.MTF_CONFIRMATION_ENABLED,
            ema50_pullback_enabled     = config.EMA50_PULLBACK_ENABLED,
            ema50_period               = config.EMA50_PULLBACK_PERIOD,
            ema50_proximity_pct        = config.EMA50_PULLBACK_PCT,
            candle_confirm_enabled     = config.CANDLE_CONFIRM_ENABLED,
            candle_confirm_bars        = config.CANDLE_CONFIRM_BARS,
            seasonal_enabled           = config.SEASONAL_ENABLED,
            seasonal_hard_block        = config.SEASONAL_HARD_BLOCK,
            seasonal_hard_block_thr    = config.SEASONAL_HARD_BLOCK_THR,
            seasonal_decompose_enabled = config.SEASONAL_DECOMPOSE_ENABLED,
            dead_zone_enabled          = config.DEAD_ZONE_ENABLED,
            pair_schedule_enabled      = config.PAIR_SCHEDULE_ENABLED and bool(config.PAIR_SCHEDULE),
            market_structure           = _mkt_structure,
        )
        if not timing_ok:
            logger.info(f"[Bot] {pair} {signal.direction} — rejeté par TimingFilter")
            return

        # Appliquer le multiplicateur de confiance intraday au signal
        if timing_factor != 1.0:
            signal.confidence = min(1.0, signal.confidence * timing_factor)

        # ── Dead Zone → VirginPOC override ─────────────────────────────
        if (
            config.DEAD_ZONE_VIRGINPOC
            and config.DEAD_ZONE_ENABLED
            and TimingFilter.is_dead_zone(pair)
            and self.engine.active_strategy != "virginpoc"
        ):
            _prev_strat = self.engine.active_strategy
            self.engine.active_strategy = "virginpoc"
            signal = self.engine.run(df, pair, news_items=news_items, htf_df=htf_df, dfs_by_tf=dfs_by_tf or None)
            self.engine.active_strategy = _prev_strat
            logger.info(
                f"[Bot] {pair} dead zone → VirginPOC override "
                f"(signal={'OK' if signal.valid else 'KO'})"
            )
            if not signal.valid:
                return
        # ── Fin Dead Zone override ──────────────────────────────────────

        # ── Inversion de signal (Contrarian mode) ──
        _pair_should_invert = (
            config.SIGNAL_INVERT
            or (config.INVERT_PAIRS_ENABLED and pair.upper() in config.SIGNAL_INVERT_PAIRS)
        )
        if _pair_should_invert:
            _orig_dir_inv = signal.direction
            signal.direction  = "sell" if _orig_dir_inv == "buy" else "buy"
            _risk_inv   = abs(signal.entry - signal.stop_loss)
            _reward_inv = abs(signal.take_profit - signal.entry)
            if _orig_dir_inv == "buy":
                signal.stop_loss   = signal.entry + _risk_inv
                signal.take_profit = signal.entry - _reward_inv
            else:
                signal.stop_loss   = signal.entry - _risk_inv
                signal.take_profit = signal.entry + _reward_inv
            _scope = "global" if config.SIGNAL_INVERT else pair.upper()
            logger.info(f"[Invert] {pair} signal inversé ({_scope}) → {signal.direction}")
            signal.inverted = True
            if not signal.invert_reason:
                signal.invert_reason = f"pair:{pair.upper()}"
            elif "pair:" not in signal.invert_reason:
                signal.invert_reason += f"|pair:{pair.upper()}"

        # ── Filtre Meta-Labeling (PoP) ──
        if config.METALABELING_ENABLED and self.meta_labeler._trained:
            pop = self.meta_labeler.predict_pop(
                direction   = signal.direction,
                confidence  = signal.confidence,
                entry       = signal.entry,
                stop_loss   = signal.stop_loss,
                take_profit = signal.take_profit,
                strategy    = signal.strategy,
                pair        = pair,
                df          = df,
            )
            if not self.meta_labeler.should_trade(pop):
                # ── Alpha Recycler H-SMC : PoP très bas → chasse aux stops ──
                # Si le Meta-Labeler prédit une PoP < SMC_RECYCLER_INVERT_POP sur un
                # signal SMC hyper, le signal apparent est "piégeur" — on l'inverse
                # pour capturer le Liquidity Sweep dans la direction institutionnelle réelle.
                if (
                    config.SMC_HYPER_MODE
                    and signal.strategy == "smc"
                    and pop < config.SMC_RECYCLER_INVERT_POP
                    and not config.SIGNAL_INVERT
                    and not signal.inverted
                ):
                    _orig_dir_ar = signal.direction
                    inv_dir      = "sell" if _orig_dir_ar == "buy" else "buy"
                    signal.direction = inv_dir
                    _risk_ar   = abs(signal.entry - signal.stop_loss)
                    _reward_ar = abs(signal.take_profit - signal.entry)
                    if _orig_dir_ar == "buy":
                        signal.stop_loss   = signal.entry + _risk_ar
                        signal.take_profit = signal.entry - _reward_ar
                    else:
                        signal.stop_loss   = signal.entry - _risk_ar
                        signal.take_profit = signal.entry + _reward_ar
                    signal.setup_type = signal.setup_type + "_SWEEP_HUNT"
                    logger.info(
                        f"[Alpha Recycler] {pair} — PoP={pop:.2f} < {config.SMC_RECYCLER_INVERT_POP} "
                        f"→ sweep hunt {inv_dir.upper()}"
                    )

                # ── Rejection Recycler ──────────────────────────────────
                elif (
                    config.REJECTION_RECYCLER_ENABLED
                    and pop < config.REJECTION_RECYCLER_POP_MAX
                    and not signal.inverted
                ):
                    sl_dist = abs(signal.entry - signal.stop_loss)
                    tp_dist = abs(signal.take_profit - signal.entry)
                    # RR du signal inversé avec distances préservées = tp_dist / sl_dist
                    rr_inv  = tp_dist / sl_dist if sl_dist else 0
                    if rr_inv >= config.REJECTION_RECYCLER_MIN_RR:
                        _orig_dir_rj = signal.direction
                        inv_dir = "sell" if _orig_dir_rj == "buy" else "buy"
                        signal.direction = inv_dir
                        if _orig_dir_rj == "buy":
                            signal.stop_loss   = signal.entry + sl_dist
                            signal.take_profit = signal.entry - tp_dist
                        else:
                            signal.stop_loss   = signal.entry - sl_dist
                            signal.take_profit = signal.entry + tp_dist
                        signal.setup_type = signal.setup_type + "_RECYCLED"
                        logger.info(
                            f"[Bot] {pair} — Rejection Recycler activé "
                            f"(PoP={pop:.2f}, RR={rr_inv:.2f}) → {inv_dir.upper()}"
                        )
                    else:
                        logger.info(
                            f"[Bot] {pair} — Recycler bloqué RR insuffisant "
                            f"(rr_inv={rr_inv:.2f} < {config.REJECTION_RECYCLER_MIN_RR})"
                        )
                        return
                else:
                    logger.info(
                        f"[Bot] {pair} — signal rejeté par meta-labeler "
                        f"(PoP={pop:.2f} < {self.meta_labeler.threshold})"
                    )
                    return
                # ── Fin Rejection Recycler ───────────────────────────────
            else:
                logger.info(f"[Bot] {pair} — meta-labeler OK (PoP={pop:.2f})")

        # ── Circuit Breaker Fractal SMC (remplace SL technique désactivé) ──────
        # Quand sl_mode="no_sl_fractal" : le bot ne coupe pas sur le SL structurel,
        # il est censé scale in. La seule protection réelle est le drawdown total.
        # Si le drawdown dépasse SMC_FRACTAL_MAX_DD_PCT → fermer tout et alerter.
        if (
            config.SMC_FRACTAL_ENABLED
            and signal.strategy == "fractal_smc"
            and config.SMC_FRACTAL_MAX_DD_PCT < 100.0
        ):
            try:
                _balance_now = self.executor.get_balance()
                _peak        = getattr(self.risk_manager, "peak_balance", _balance_now)
                if _peak > 0:
                    _dd_pct = (_peak - _balance_now) / _peak * 100.0
                    if _dd_pct >= config.SMC_FRACTAL_MAX_DD_PCT:
                        logger.warning(
                            f"[FractalSMC] Circuit Breaker déclenché — "
                            f"drawdown {_dd_pct:.1f}% ≥ {config.SMC_FRACTAL_MAX_DD_PCT}% | "
                            f"Fermeture de toutes les positions Fractal"
                        )
                        await self.discord.send_alert(
                            f"🚨 **FRACTAL CIRCUIT BREAKER** — {pair}\n"
                            f"Drawdown total : **{_dd_pct:.1f}%** ≥ limite **{config.SMC_FRACTAL_MAX_DD_PCT}%**\n"
                            f"Aucun nouveau trade Fractal autorisé. `/smcfractal off` pour désactiver."
                        )
                        config.SMC_FRACTAL_ENABLED = False
                        return
            except Exception as _cb_err:
                logger.debug(f"[FractalSMC] Circuit Breaker check échoué : {_cb_err}")

        # ── Garde ALPHA : limite trades simultanés ───────────────────────────
        if config.ALPHA_MODE:
            open_count = len(list(self.executor.get_open_trades()))
            if open_count >= config.ALPHA_MAX_CONCURRENT:
                logger.debug(
                    f"[Alpha] {pair} — {open_count} trades ouverts "
                    f"≥ ALPHA_MAX_CONCURRENT={config.ALPHA_MAX_CONCURRENT}, skip"
                )
                return

        # Validation risque (stratégie + ATR transmis pour le sizing adaptatif)
        balance = self.executor.get_balance()
        params = self.risk_manager.validate_trade(
            balance=balance,
            entry=signal.entry,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            direction=signal.direction,
            pair=pair,
            strategy=signal.strategy,
            atr=signal.atr,
            regime=regime_state.name if regime_state is not None else "",
        )

        if not params.valid:
            logger.info(f"[Bot] {pair} — trade rejeté : {params.reason}")
            return

        # ── CPO : ajustement dynamique du TP (si activé et modèle entraîné) ──
        if config.CPO_ENABLED and self.cpo._trained:
            cpo_tp_pct = self.cpo.predict_tp(
                df        = df,
                entry     = params.entry,
                stop_loss = params.stop_loss,
                pair      = pair,
            )
            # Recalculer le TP à partir du % prédit sur le prix d'entrée
            dist_cpo = params.entry * (cpo_tp_pct / 100)
            new_tp = (
                params.entry + dist_cpo if params.direction == "buy"
                else params.entry - dist_cpo
            )
            logger.info(
                f"[CPO] {pair} TP ajusté : {params.take_profit:.5f} → {new_tp:.5f} "
                f"({cpo_tp_pct:.3f}%)"
            )
            params.take_profit = new_tp
            params.risk_reward = abs(new_tp - params.entry) / (
                abs(params.entry - params.stop_loss) + 1e-10
            )

        # ── Multiplicateurs de régime (TP / SL / taille de position) ──
        if (
            regime_state is not None
            and regime_state.confidence >= config.REGIME_CONFIDENCE_MIN
        ):
            entry = params.entry
            if regime_state.tp_mult != 1.0:
                dist_tp = abs(params.take_profit - entry)
                params.take_profit = (
                    entry + dist_tp * regime_state.tp_mult
                    if params.direction == "buy"
                    else entry - dist_tp * regime_state.tp_mult
                )
            if regime_state.sl_mult != 1.0:
                dist_sl = abs(entry - params.stop_loss)
                params.stop_loss = (
                    entry - dist_sl * regime_state.sl_mult
                    if params.direction == "buy"
                    else entry + dist_sl * regime_state.sl_mult
                )
            if regime_state.size_mult != 1.0:
                min_lot = config.ASSET_CONFIG.get(pair, {}).get("min_lot", 0.01)
                params.lot_size = max(
                    min_lot,
                    round(params.lot_size * regime_state.size_mult, 2),
                )
            if regime_state.tp_mult != 1.0 or regime_state.sl_mult != 1.0:
                params.risk_reward = abs(params.take_profit - entry) / (
                    abs(entry - params.stop_loss) + 1e-10
                )
            logger.info(
                f"[Regime] {pair} {regime_state.name} — "
                f"TP={params.take_profit:.5f} SL={params.stop_loss:.5f} "
                f"lot={params.lot_size:.3f} (x{regime_state.size_mult})"
            )

        # ── Override SL/TP en % du prix d'entrée (commande /sltp) ──
        if self.override_sl_pct is not None or self.override_tp_pct is not None:
            if self.override_sl_pct is not None:
                dist_sl = params.entry * (self.override_sl_pct / 100)
                params.stop_loss = (
                    params.entry - dist_sl if params.direction == "buy"
                    else params.entry + dist_sl
                )
            if self.override_tp_pct is not None:
                dist_tp = params.entry * (self.override_tp_pct / 100)
                params.take_profit = (
                    params.entry + dist_tp if params.direction == "buy"
                    else params.entry - dist_tp
                )
            logger.info(
                f"[SlTP Override] {pair} SL={params.stop_loss:.5f}"
                f" TP={params.take_profit:.5f}"
            )

        # Contexte d'entrée — journalisé dans le CSV
        _session   = _get_session(_utcnow().hour)
        _regime    = regime_state.name if regime_state is not None else ""
        _atr_entry = float(getattr(signal, "atr", 0.0) or 0.0)

        # ── No-SL directionnel Fractal : SL structurel pour lot-sizing uniquement ──
        # Le broker reçoit le SL structurel H1 (safety net flash-crash).
        # Le bot NE clôture PAS la position si ce niveau est touché — il scale in.
        # La fermeture réelle est assurée uniquement par le Circuit Breaker (MAX_DD_PCT).
        _fractal_no_sl = (
            config.SMC_FRACTAL_ENABLED
            and signal.strategy == "fractal_smc"
            and getattr(signal, "sl_mode", "") == "no_sl_fractal"
        )
        if _fractal_no_sl:
            logger.info(
                f"[FractalSMC] {pair} — no_sl_fractal actif : SL={params.stop_loss:.5f} "
                f"(structurel H1, lot-sizing uniquement — pas de clôture auto sur ce niveau)"
            )

        # Exécution
        trade = self.executor.open_trade(
            pair=pair,
            direction=signal.direction,
            entry=params.entry,
            stop_loss=params.stop_loss,
            take_profit=params.take_profit,
            lot_size=params.lot_size,
            strategy=signal.strategy,
            setup_type=signal.setup_type,
            session=_session,
            regime=_regime,
            atr_entry=_atr_entry,
            inverted=getattr(signal, "inverted", False),
            invert_reason=getattr(signal, "invert_reason", ""),
        )

        if trade:
            # ── Livermore : enregistrer la position pour les tranches 2/3 ──
            if (
                config.LIVERMORE_ENABLED
                and signal.strategy in ("smc", "ict", "supplydemand", "priceaction", "abcd", "trap", "nr7", "virginpoc", "hl2", "alwaysin")
                and pair not in self._livermore_positions
            ):
                atr_val = getattr(signal, "atr", 0.0) or 0.0
                scaling_pos = self.risk_manager.create_scaling_position(
                    balance     = self.executor.get_balance(),
                    entry       = params.entry,
                    stop_loss   = params.stop_loss,
                    take_profit = params.take_profit,
                    pair        = pair,
                    direction   = signal.direction,
                    strategy    = signal.strategy,
                    atr         = atr_val,
                )
                scaling_pos.fill_tranche()  # Tranche 1 déjà ouverte
                self._livermore_positions[pair] = scaling_pos
                logger.info(
                    f"[Livermore] {pair} — tranche 1/{config.LIVERMORE_TRANCHES} ouverte"
                    f" ({params.lot_size}L) | ScalingPos={scaling_pos.id}"
                )

            sizing     = self.risk_manager.sizing_summary(pair, signal.strategy)
            sent_line  = ""
            if signal.sentiment:
                sent       = signal.sentiment
                engine_tag = f" [{sent.engine.split('+')[0].strip()}]" if sent.engine else ""
                sent_line  = (
                    f"Sentiment{engine_tag} : {sent.signal} "
                    f"(score={sent.score:+.2f}, conf={sent.confidence:.0%})"
                )
                if sent.bias_flags:
                    sent_line += f" — ⚠️ {sent.bias_flags[0]}"
            await self.discord.send_trade_open(
                pair=pair,
                direction=signal.direction,
                entry=params.entry,
                sl=params.stop_loss,
                tp=params.take_profit,
                lot=params.lot_size,
                strategy=signal.strategy,
                rr=params.risk_reward,
                risk_usd=params.risk_amount,
                risk_pct=params.risk_percent,
                sizing_info=sizing,
                confluences=signal.confluence,
                sentiment_line=sent_line,
                trade_id=str(trade.id),
            )
            self._push_event("trade_open", {
                "id": str(trade.id),
                "pair": pair,
                "direction": signal.direction.upper(),
                "strategy": signal.strategy,
                "setupType": getattr(signal, "setup_type", "") or "",
                "entryPrice": params.entry,
                "sl": params.stop_loss,
                "tp": params.take_profit,
                "lot": params.lot_size,
                "openTime": trade.open_time.strftime("%Y-%m-%dT%H:%M:%SZ") if trade.open_time else "",
                "floatingPnl": 0.0,
                "rr": params.risk_reward,
            })

    async def _check_livermore_tranches(self, pair: str, current_price: float) -> None:
        """
        Vérifie si les tranches 2 et 3 Livermore doivent être ouvertes.

        Seuils (depuis config) :
          Tranche 2 : prix avancé de ≥ LIVERMORE_TRANCHE2_ATR × ATR dans le sens du trade
          Tranche 3 : prix avancé de ≥ LIVERMORE_TRANCHE3_ATR × ATR dans le sens du trade

        Si le trade de référence est fermé, la position est abandonnée.
        """
        pos = self._livermore_positions.get(pair)
        if pos is None or pos.is_complete:
            return

        # Vérifier que le trade original est encore ouvert
        open_pairs = {t.pair for t in self.executor.get_open_trades()}
        if pair not in open_pairs:
            logger.info(
                f"[Livermore] {pair} — trade fermé, ScalingPos {pos.id} abandonnée"
            )
            self._livermore_positions.pop(pair, None)
            self.risk_manager.close_scaling_position(pos.id)
            return

        if pos.atr_at_entry <= 0:
            return

        # Mouvement favorable depuis l'entrée (positif = dans le sens du trade)
        if pos.direction == "buy":
            favorable_move = current_price - pos.entry_price
        else:
            favorable_move = pos.entry_price - current_price

        # Seuil de la prochaine tranche (filled=1 → tranche 2, filled=2 → tranche 3)
        atr_thresholds = [
            config.LIVERMORE_TRANCHE2_ATR,  # pour filled=1 → tranche 2
            config.LIVERMORE_TRANCHE3_ATR,  # pour filled=2 → tranche 3
        ]
        idx = pos.filled - 1  # filled commence à 1 après la tranche 1
        if idx < 0 or idx >= len(atr_thresholds):
            return

        threshold = pos.atr_at_entry * atr_thresholds[idx]
        if favorable_move < threshold:
            return

        # Ouvrir la prochaine tranche
        lot = pos.next_lot
        if lot <= 0:
            return

        tranche_num = pos.filled + 1
        trade = self.executor.open_trade(
            pair       = pair,
            direction  = pos.direction,
            entry      = current_price,
            stop_loss  = pos.stop_loss,
            take_profit= pos.take_profit,
            lot_size   = lot,
            strategy   = pos.strategy,
            setup_type = f"livermore_t{tranche_num}",
            inverted   = False,
            invert_reason = "",
        )

        if trade:
            pos.fill_tranche()
            logger.info(
                f"[Livermore] {pair} — tranche {tranche_num}/{config.LIVERMORE_TRANCHES}"
                f" ouverte ({lot}L @ {current_price:.5f})"
                f" | avance={favorable_move:.5f} ≥ seuil={threshold:.5f}"
            )
            await self.discord.send_trade_open(
                pair       = pair,
                direction  = pos.direction,
                entry      = current_price,
                sl         = pos.stop_loss,
                tp         = pos.take_profit,
                lot        = lot,
                strategy   = pos.strategy,
                rr         = 0.0,
                risk_usd   = 0.0,
                risk_pct   = 0.0,
                sizing_info= f"Livermore tranche {tranche_num}/{config.LIVERMORE_TRANCHES}",
                confluences= [],
                sentiment_line="",
                trade_id   = str(trade.id),
            )
            if pos.is_complete:
                self._livermore_positions.pop(pair, None)
                self.risk_manager.close_scaling_position(pos.id)

    async def _analyze_pairs_trade(self, pairs: list):
        """
        Stratégie de pairs trading : analyse toutes les combinaisons de paires
        et exécute des trades opposés sur les deux actifs si le spread est anormal.
        """
        from itertools import combinations
        for pair1, pair2 in combinations(pairs, 2):
            await self._run_one_pairs_trade(pair1, pair2)

    async def _run_one_pairs_trade(self, pair1: str, pair2: str):
        """Exécute un trade de paires sur pair1 et pair2."""
        tf = self.active_timeframe
        open_pairs = {t.pair for t in self.executor.get_open_trades()}

        # Vérification positions existantes
        if pair1 in open_pairs or pair2 in open_pairs:
            logger.info(f"[Bot] Pairs {pair1}/{pair2} — position déjà ouverte, skip")
            return

        # Filtre news pour les deux paires
        for pair in (pair1, pair2):
            allowed, reason = self.news_filter.is_trading_allowed(pair)
            if not allowed:
                logger.info(f"[Bot] Pairs {pair1}/{pair2} — bloqué news {pair}: {reason}")
                return

        # Données marché
        df1 = self.get_market_data(pair1, tf, bars=200)
        df2 = self.get_market_data(pair2, tf, bars=200)
        if df1 is None or df2 is None or len(df1) < 70 or len(df2) < 70:
            logger.warning(f"[Bot] Pairs {pair1}/{pair2} — données insuffisantes")
            return

        # Signaux pairs trading
        sig1, sig2 = self.engine.run_pairs(df1, pair1, df2, pair2)
        logger.info(
            f"[Bot] Pairs {pair1}/{pair2} | "
            f"sig1={sig1.valid}/{sig1.direction} | sig2={sig2.valid}/{sig2.direction}"
        )

        if not sig1.valid or not sig2.valid:
            logger.info(f"[Bot] Pairs {pair1}/{pair2} — {sig1.reason}")
            return

        balance = self.executor.get_balance()

        # Exécuter les deux trades
        for pair, signal in ((pair1, sig1), (pair2, sig2)):
            params = self.risk_manager.validate_trade(
                balance=balance,
                entry=signal.entry,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
                direction=signal.direction,
                pair=pair,
            )
            if not params.valid:
                logger.info(f"[Bot] Pairs {pair} — trade rejeté : {params.reason}")
                continue

            trade = self.executor.open_trade(
                pair=pair,
                direction=signal.direction,
                entry=params.entry,
                stop_loss=params.stop_loss,
                take_profit=params.take_profit,
                lot_size=params.lot_size,
                strategy="pairs",
                setup_type=signal.setup_type,
                inverted=getattr(signal, "inverted", False),
                invert_reason=getattr(signal, "invert_reason", ""),
            )
            if trade:
                sizing = self.risk_manager.sizing_summary(pair, "pairs")
                await self.discord.send_trade_open(
                    pair=pair,
                    direction=signal.direction,
                    entry=params.entry,
                    sl=params.stop_loss,
                    tp=params.take_profit,
                    lot=params.lot_size,
                    strategy="pairs",
                    rr=params.risk_reward,
                    risk_usd=params.risk_amount,
                    risk_pct=params.risk_percent,
                    sizing_info=sizing,
                    confluences=signal.confluence,
                    trade_id=str(trade.id),
                )

    # ──────────────────────────────────────────
    # API REST — EVENT BUS
    # ──────────────────────────────────────────

    def _push_event(self, event_type: str, data: dict) -> None:
        """Diffuse un événement vers tous les clients SSE connectés."""
        if not self._api_ready:
            return
        try:
            import api_server
            api_server.push_event(event_type, data)
        except Exception:
            pass

    def _status_dict(self) -> dict:
        """Construit le dict BotStatus pour le stream SSE."""
        rm = self.risk_manager
        peak = rm.peak_balance or 1.0
        bal = self.executor.get_balance()
        return {
            "active": rm.bot_active,
            "running": self.running,
            "mode": config.ACTIVE_MODE,
            "strategy": self.engine.active_strategy,
            "broker": config.BROKER,
            "balance": bal,
            "dailyPnl": rm.daily_pnl,
            "dailyTrades": rm.daily_trades,
            "consecutiveLosses": rm.consecutive_losses,
            "peakBalance": peak,
            "panicMode": config.PANIC_MODE,
            "signalInvert": config.SIGNAL_INVERT,
            "activePairs": list(self.active_pairs),
            "dailyDrawdownPct": round(rm.daily_pnl / peak * 100, 4),
            "totalDrawdownPct": round((peak - bal) / peak * -100, 4),
            "lastUpdate": _utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    # ──────────────────────────────────────────
    # LANCEMENT
    # ──────────────────────────────────────────

    def run_optimization(
        self,
        pair:     Optional[str] = None,
        strategy: Optional[str] = None,
        method:   str = "random",
        n_iter:   int = 50,
        bars:     int = 500,
    ) -> str:
        """
        Lance l'optimisation des paramètres d'une stratégie.
        Retourne le rapport formaté pour Telegram.
        """
        from optimizer import OPTIMIZABLE_STRATEGIES, StrategyOptimizer

        pair     = pair     or (self.active_pairs[0] if self.active_pairs else "XAUUSD")
        strategy = strategy or self.engine.active_strategy

        if strategy not in OPTIMIZABLE_STRATEGIES:
            return (
                f"❌ Stratégie `{strategy}` non optimisable.\n"
                f"Stratégies supportées : `{'`, `'.join(OPTIMIZABLE_STRATEGIES)}`"
            )

        logger.info(
            f"[Optimizer] {pair} | {strategy} | méthode={method} | "
            f"n_iter={n_iter} | bars={bars}"
        )
        df = self.get_market_data(pair, self.active_timeframe, bars=bars)
        if df is None or len(df) < 150:
            return "❌ Données insuffisantes pour l'optimisation (min 150 barres)."

        result = self.optimizer.run(
            df            = df,
            engine        = self.engine,
            pair          = pair,
            strategy_name = strategy,
            method        = method,
            n_iter        = n_iter,
            pop_size      = config.OPTIMIZER_GA_POP_SIZE,
            n_gen         = config.OPTIMIZER_GA_GENERATIONS,
        )
        if result is None:
            return "❌ Optimisation sans résultat — aucune combinaison n'a généré de trades."

        return StrategyOptimizer.format_result(result)

    def run_backtest_global(
        self,
        bars: int = 300,
        max_pairs: int = 8,
    ) -> str:
        """
        Backtest global : toutes les paires actives × toutes les stratégies individuelles.
        Retourne un rapport classé par Profit Factor pour Telegram.
        """
        strategies = [s for s in self.engine.VALID_STRATEGIES if s not in ("pairs", "auto")]
        pairs = self.active_pairs[:max_pairs]

        if not pairs:
            return "❌ Aucune paire active. Utilisez `/pairs` pour en ajouter."

        total_combinations = len(pairs) * len(strategies)
        logger.info(
            f"[GlobalBacktest] Démarrage : {len(pairs)} paires × {len(strategies)} strats "
            f"= {total_combinations} combinaisons | {bars} barres | {self.active_timeframe}"
        )

        results = []
        for pair in pairs:
            df = self.get_market_data(pair, self.active_timeframe, bars=bars)
            if df is None or len(df) < 120:
                logger.warning(f"[GlobalBacktest] {pair} — données insuffisantes, ignoré")
                continue
            for strat in strategies:
                try:
                    r = self.backtester.run(df, self.engine, pair, strat)
                    if r and r.total_trades > 0:
                        results.append({
                            "pair":     pair,
                            "strategy": strat,
                            "win_rate": r.win_rate,
                            "pf":       r.profit_factor,
                            "pnl":      r.total_pnl_usd,
                            "sharpe":   r.sharpe_ratio,
                            "dd":       r.max_drawdown_pct,
                            "trades":   r.total_trades,
                        })
                except Exception as e:
                    logger.debug(f"[GlobalBacktest] {pair}×{strat} échoué : {e}")

        if not results:
            return "❌ Backtest global : aucun résultat (données insuffisantes)."

        sorted_results = sorted(results, key=lambda x: x["pf"], reverse=True)

        # ── Top 10 ──
        lines_top = []
        for idx, r in enumerate(sorted_results[:10], 1):
            pnl_icon = "📈" if r["pnl"] >= 0 else "📉"
            lines_top.append(
                f"{idx}\\. `{r['pair']}` × `{r['strategy']}`\n"
                f"   {pnl_icon} PF=`{r['pf']}` WR=`{r['win_rate']}%` "
                f"PnL=`{r['pnl']:+.0f}$` T=`{r['trades']}`"
            )

        # ── Agrégat par stratégie ──
        strat_stats: dict = {}
        for r in results:
            s = r["strategy"]
            if s not in strat_stats:
                strat_stats[s] = {"pf": [], "wr": [], "trades": 0}
            strat_stats[s]["pf"].append(r["pf"])
            strat_stats[s]["wr"].append(r["win_rate"])
            strat_stats[s]["trades"] += r["trades"]

        strat_sorted = sorted(
            strat_stats.items(),
            key=lambda x: float(np.mean(x[1]["pf"])),
            reverse=True,
        )
        lines_strat = []
        for s, v in strat_sorted:
            avg_pf = float(np.mean(v["pf"]))
            avg_wr = float(np.mean(v["wr"]))
            lines_strat.append(
                f"  `{s:<14}` PF=`{avg_pf:.2f}` WR=`{avg_wr:.0f}%` T=`{v['trades']}`"
            )

        # ── Agrégat par paire ──
        pair_stats: dict = {}
        for r in results:
            p = r["pair"]
            if p not in pair_stats:
                pair_stats[p] = {"pf": []}
            pair_stats[p]["pf"].append(r["pf"])

        best_pair  = max(pair_stats, key=lambda p: float(np.mean(pair_stats[p]["pf"])))
        best_strat = strat_sorted[0][0] if strat_sorted else "N/A"
        best_pair_pf  = float(np.mean(pair_stats[best_pair]["pf"]))
        best_strat_pf = float(np.mean(strat_stats[best_strat]["pf"]))

        sep = "─" * 32
        return (
            f"🌍 *Backtest Global*\n{sep}\n"
            f"📦 `{len(pairs)}` paires × `{len(strategies)}` strats = `{len(results)}` résultats\n"
            f"⏱ Barres : `{bars}` | TF : `{self.active_timeframe}`\n"
            f"{sep}\n"
            f"🏆 *Top 10 — Profit Factor :*\n"
            + "\n".join(lines_top) + "\n"
            + f"{sep}\n"
            f"📊 *Par stratégie (moy.) :*\n"
            + "\n".join(lines_strat) + "\n"
            + f"{sep}\n"
            f"💡 Meilleure paire  : `{best_pair}` \\(PF moy\\. `{best_pair_pf:.2f}`\\)\n"
            f"🎯 Meilleure strat\\. : `{best_strat}` \\(PF moy\\. `{best_strat_pf:.2f}`\\)\n"
            f"{sep}\n"
            f"⚠️ _Résultats passés ≠ performances futures_"
        )

    def run_backtest(
        self,
        pair: Optional[str] = None,
        strategy: Optional[str] = None,
        bars: int = 500,
    ) -> str:
        """
        Lance un backtest sur la paire et stratégie demandées.
        Retourne le rapport formaté pour Telegram.
        """
        pair     = pair or (self.active_pairs[0] if self.active_pairs else "XAUUSD")
        strategy = strategy or self.engine.active_strategy

        if strategy not in self.engine.VALID_STRATEGIES:
            return f"❌ Stratégie inconnue : `{strategy}`"
        if strategy == "pairs":
            return "❌ Utilisez `/backtest pair1 pair2 pairs` pour le pairs trading."

        logger.info(f"[Backtest] {pair} | {self.active_timeframe} | {strategy} | {bars} barres")
        df = self.get_market_data(pair, self.active_timeframe, bars=bars)
        if df is None or len(df) < 120:
            return "❌ Données insuffisantes pour le backtest (min 120 barres)."

        result = self.backtester.run(df, self.engine, pair, strategy)
        if result is None:
            return "❌ Backtest échoué — vérifiez les données."

        return Backtester.format_result(result)

    # ──────────────────────────────────────────
    # AUTO-OPTIMISATION PÉRIODIQUE (Strauss WFA)
    # ──────────────────────────────────────────

    async def _auto_optimize_loop(self):
        """
        Relance automatiquement la WFA Strauss (GA sur IS + test OOS) toutes les
        WFA_INTERVAL_HOURS heures pour chaque stratégie listée dans WFA_STRATEGIES.

        Si WFA_AUTO_APPLY = True, les meilleurs params sont injectés directement
        dans l'engine sans redémarrage.
        """
        if config.WFA_INTERVAL_HOURS <= 0:
            return

        interval_secs = config.WFA_INTERVAL_HOURS * 3600
        # Décalage initial : attendre 1 cycle complet avant le premier run
        await asyncio.sleep(interval_secs)

        while True:
            try:
                if not self.running:
                    await asyncio.sleep(60)
                    continue

                pair = self.active_pairs[0] if self.active_pairs else "XAUUSD"
                logger.info(
                    f"[AutoOpt] Démarrage WFA auto — paire={pair} | "
                    f"strats={config.WFA_STRATEGIES}"
                )

                for strat_name in config.WFA_STRATEGIES:
                    try:
                        df = self.get_market_data(
                            pair, self.active_timeframe, bars=config.WFA_BARS
                        )
                        if df is None or len(df) < 200:
                            logger.warning(f"[AutoOpt] Données insuffisantes pour {strat_name}")
                            continue

                        report = self.backtester.walk_forward(
                            df             = df,
                            strategy_engine = self.engine,
                            pair           = pair,
                            strategy_name  = strat_name,
                            n_splits       = config.WFA_N_SPLITS,
                            train_pct      = config.WFA_TRAIN_PCT,
                            optimizer      = self.optimizer,
                            apply_best     = config.WFA_AUTO_APPLY,
                        )

                        logger.info(f"[AutoOpt] WFA {strat_name} terminée")

                        # Notification Discord
                        await self.discord.send_stats(
                            f"🔄 **Auto-optimisation WFA** — `{strat_name}` × `{pair}`\n\n"
                            + report
                        )

                    except Exception as e:
                        logger.error(f"[AutoOpt] Erreur WFA {strat_name}: {e}", exc_info=True)

            except Exception as e:
                logger.error(f"[AutoOpt] Erreur boucle: {e}", exc_info=True)

            await asyncio.sleep(interval_secs)

    # ──────────────────────────────────────────
    # PLANIFICATION AUTOMATIQUE
    # ──────────────────────────────────────────

    @staticmethod
    @staticmethod
    def _in_schedule(h: int, periods: list) -> bool:
        """Retourne True si l'heure h (UTC) est dans au moins une des plages."""
        for s, e in periods:
            if s <= e:
                if s <= h < e:
                    return True
            else:               # plage franchissant minuit (ex: 22-06)
                if h >= s or h < e:
                    return True
        return False

    @staticmethod
    def _is_weekend_blocked(dt: datetime) -> tuple[bool, str]:
        """
        Retourne (bloqué, raison) selon la protection week-end.

        Règles :
          • Samedi (weekday=5)                        → toujours bloqué
          • Vendredi (weekday=4) ET heure ≥ FRIDAY_CLOSE_UTC → bloqué
          • Dimanche (weekday=6) ET heure < SUNDAY_RESUME_UTC → bloqué (gap)
        """
        if not config.FRIDAY_CLOSE_ENABLED:
            return False, ""
        dow = dt.weekday()   # 0=lun … 6=dim
        h   = dt.hour
        if dow == 5:
            return True, "Samedi — marché forex fermé"
        if dow == 4 and h >= config.FRIDAY_CLOSE_UTC:
            return True, f"Vendredi {h:02d}h UTC — protection clôture week-end"
        if dow == 6 and h < config.SUNDAY_RESUME_UTC:
            return True, f"Dimanche {h:02d}h UTC — gap week-end non résorbé"
        return False, ""

    @staticmethod
    def _next_start(h: int, periods: list) -> str:
        """Retourne l'heure de la prochaine plage active (chaîne 'HH:00 UTC')."""
        starts = sorted(s for s, _ in periods)
        for s in starts:
            if s > h:
                return f"{s:02d}:00 UTC"
        return f"{starts[0]:02d}:00 UTC" if starts else "?"

    async def _schedule_loop(self):
        """
        Démarre ou arrête le bot selon les plages horaires UTC définies dans
        self.schedule_periods. Vérifie toutes les 60 secondes.
        Inactif si self.schedule_enabled = False.

        Intègre :
          • Protection week-end (vendredi soir, samedi, dimanche gap)
          • Awareness jour de la semaine (ne démarre pas un samedi)
        """
        while True:
            await asyncio.sleep(60)
            if not self.schedule_enabled or not self.schedule_periods:
                continue

            now = _utcnow()
            h   = now.hour

            # ── Protection week-end ──────────────────────────────────────
            blocked, block_reason = self._is_weekend_blocked(now)
            if blocked:
                if self.running:
                    self.stop()
                    logger.info(f"[Schedule] Arrêt week-end : {block_reason}")
                    await self.discord.send_stats(
                        f"⏰ **Schedule** — Arrêt week-end\n`{block_reason}`"
                    )
                continue   # Ne pas évaluer les plages horaires ce jour-là

            in_window   = self._in_schedule(h, self.schedule_periods)
            periods_str = "  ".join(
                f"`{s:02d}h-{e:02d}h`" for s, e in self.schedule_periods
            )

            if in_window and not self.running:
                self.start()
                logger.info(f"[Schedule] Demarrage automatique — plages : {periods_str}")
                await self.discord.send_stats(
                    f"⏰ **Schedule** — Bot démarré automatiquement\n"
                    f"Plages actives : {periods_str}"
                )
            elif not in_window and self.running:
                next_s = self._next_start(h, self.schedule_periods)
                self.stop()
                logger.info(f"[Schedule] Arret automatique — prochain demarrage : {next_s}")
                await self.discord.send_stats(
                    f"⏰ **Schedule** — Bot arrêté automatiquement\n"
                    f"Prochain démarrage : `{next_s}`"
                )

    def run(self):
        """Lance le bot complet (Discord + FastAPI + boucle de trading)."""
        import api_server as _api
        _api.init_api(self)
        self._api_ready = True

        extra = []
        if config.WFA_INTERVAL_HOURS > 0:
            extra.append(self._auto_optimize_loop)
        extra.append(self._schedule_loop)
        extra.append(_api.start_api_server)

        self.discord.setup(
            token=config.DISCORD_BOT_TOKEN,
            trading_loop_coro=self.trading_loop,
            extra_loops=extra,
        )
        # discord.Client.run() gère son propre event loop
        self.discord.run()


if __name__ == "__main__":
    # ── Preset de démarrage ──────────────────────────────────────────────────
    # Si ACTIVE_PRESET est défini dans config.py, applique les paramètres
    # compatibles AVANT d'instancier les modules (StrategyEngine lit config à l'init).
    # Exemple dans config.py : ACTIVE_PRESET = "scalping_quant"
    if config.ACTIVE_PRESET:
        from presets import apply_preset
        _result = apply_preset(config.ACTIVE_PRESET)
        logger.info(
            f"[Startup] Preset '{_result['label']}' chargé — "
            f"{len(_result['applied'])} paramètre(s) modifié(s)"
        )
        for _w in _result["warnings"]:
            logger.warning(f"[Startup] {_w}")

    bot = TradingBot()
    bot.run()
