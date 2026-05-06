"""
mtf_smc_strategy.py
Multi-Timeframe SMC Strategy Engine (Analyse Top-Down)

Architecture Top-Down :
  H4  (Confirmation)  — BOS majeur, biais directionnel long terme
  H1  (Tendance)      — Pivot : définit la SL mode et le TP structurel
  M30 (Exploitation)  — Entrées CHOCH + OB/FVG dans la tendance H1
  M15 / M5 / M1      — Exécution fine (cascade si M30 sans signal)

Logique SL dynamique :
  BUY  aligné H1 haussier → SL = dernier bas structurel H1 (très large)
  SELL aligné H1 baissier → SL = dernier haut structurel H1 (très large)
  H4 + H1 alignés         → SL = niveau structurel H4 ("no-SL pratique")
  Contre-tendance         → SL = ATR × 1.5 (protecteur normal)

Logique TP :
  H4 confirmé → TP = zone de liquidité H4 opposée (swing extreme H4)
  H1 seul     → TP = prochain swing structurel H1
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import config
from market_analysis import MarketAnalyzer
from smc_strategy import SMCStrategy, OrderBlock, FairValueGap

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
# DATACLASSES
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class LayerAnalysis:
    """Résultat de l'analyse SMC pour un timeframe donné."""
    timeframe:    str
    trend:        str          # "bullish" | "bearish" | "neutral"
    bos_type:     Optional[str]   # "BOS_BULLISH" | "BOS_BEARISH" | "CHOCH_BULLISH" | "CHOCH_BEARISH"
    bos_level:    float
    swing_high:   float        # dernier swing high structurel
    swing_low:    float        # dernier swing low structurel
    atr:          float
    order_blocks: List[OrderBlock] = field(default_factory=list)
    fvgs:         List[FairValueGap] = field(default_factory=list)
    bias:         str = "neutral"   # "long" | "short" | "neutral"


@dataclass
class MTFSMCSignal:
    """Signal unifié produit par le moteur Multi-Timeframe SMC."""
    valid:          bool
    direction:      str          # "buy" | "sell"
    entry:          float
    stop_loss:      float
    take_profit:    float
    sl_mode:        str          # "structural_h4" | "structural_h1" | "tight_atr"
    setup_type:     str          # ex: "MTF_BOS_H4+H1+M30_CHOCH"
    confluence:     List[str] = field(default_factory=list)
    confidence:     float = 0.0
    timeframe_bias: Dict[str, str] = field(default_factory=dict)  # {"H4":"bullish", …}
    exec_tf:        str = ""     # TF d'exécution ayant fourni le signal
    reason:         str = ""

    # ── Compatibilité StrategySignal (used by _normalize) ──
    @property
    def confluences(self):
        return self.confluence


# ──────────────────────────────────────────────────────────────────────────────
# MOTEUR PRINCIPAL
# ──────────────────────────────────────────────────────────────────────────────

class MTFSMCEngine:
    """
    Moteur d'analyse SMC multi-timeframe (Top-Down).

    Paramètres attendus dans config :
      MTF_SMC_LAYERS         — liste ordonnée des TF de confirmation (ex: ["H4","H1"])
      MTF_SMC_EXEC_TFS       — liste ordonnée des TF d'exécution (ex: ["M30","M15","M5"])
      MTF_SMC_NO_SL_TREND    — True = SL structurel large pour trades alignés tendance
      MTF_SMC_H4_BARS, …     — nombre de barres à charger par TF
    """

    def __init__(self):
        self.analyzer = MarketAnalyzer()
        self.smc      = SMCStrategy()

    # ──────────────────────────────────────────
    # ANALYSE COUCHE
    # ──────────────────────────────────────────

    def analyze_layer(self, df: pd.DataFrame, timeframe: str) -> LayerAnalysis:
        """
        Analyse SMC complète pour un timeframe.
        Retourne biais, BOS/CHOCH, niveaux structurels, OBs, FVGs.
        """
        if df is None or len(df) < 20:
            return LayerAnalysis(
                timeframe=timeframe, trend="neutral", bos_type=None,
                bos_level=0.0, swing_high=0.0, swing_low=0.0, atr=0.0,
            )

        bos_type, bos_level = self.analyzer.detect_bos_choch(df)
        bos_level = bos_level or 0.0

        # Niveaux structurels (dernier swing haut/bas)
        swing_highs = self.analyzer.find_swing_highs(df, lookback=5)
        swing_lows  = self.analyzer.find_swing_lows(df, lookback=5)
        swing_high  = swing_highs[-1][1] if swing_highs else float(df['high'].max())
        swing_low   = swing_lows[-1][1]  if swing_lows  else float(df['low'].min())

        # ATR
        atr = self._atr(df)

        # Tendance basée sur BOS/CHOCH
        if bos_type in ("BOS_BULLISH", "CHOCH_BULLISH"):
            trend = "bullish"
            bias  = "long"
        elif bos_type in ("BOS_BEARISH", "CHOCH_BEARISH"):
            trend = "bearish"
            bias  = "short"
        else:
            # Heuristique secondaire : EMA slope
            trend = self._trend_from_ema(df)
            bias  = "long" if trend == "bullish" else "short" if trend == "bearish" else "neutral"

        # OBs et FVGs
        obs  = self.smc.find_order_blocks(df)
        fvgs = self.smc.find_fair_value_gaps(df)

        return LayerAnalysis(
            timeframe=timeframe,
            trend=trend,
            bos_type=bos_type,
            bos_level=bos_level,
            swing_high=swing_high,
            swing_low=swing_low,
            atr=atr,
            order_blocks=obs,
            fvgs=fvgs,
            bias=bias,
        )

    # ──────────────────────────────────────────
    # GÉNÉRATION SIGNAL
    # ──────────────────────────────────────────

    def generate_signal(
        self,
        dfs_by_tf: Dict[str, pd.DataFrame],
        pair: str,
    ) -> MTFSMCSignal:
        """
        Produit un signal top-down à partir d'un dict {timeframe: DataFrame}.

        Logique de cascade :
          1. Analyser chaque couche de confirmation (H4, H1, …)
          2. Vérifier l'alignement top-down
          3. Chercher l'entrée sur les TF d'exécution (M30, M15, …)
          4. Calculer SL/TP dynamiques selon les couches validées
        """
        layers    = config.MTF_SMC_LAYERS      # ex: ["H4", "H1"]
        exec_tfs  = config.MTF_SMC_EXEC_TFS    # ex: ["M30", "M15", "M5", "M1"]

        # ── Analyser toutes les couches de confirmation ──
        conf_analyses: Dict[str, LayerAnalysis] = {}
        for tf in layers:
            df = dfs_by_tf.get(tf)
            if df is not None and len(df) >= 20:
                conf_analyses[tf] = self.analyze_layer(df, tf)
            else:
                logger.debug(f"[MTF-SMC] {pair} — données manquantes pour TF={tf}")

        if not conf_analyses:
            return self._no_signal("Aucune donnée de confirmation disponible")

        # ── Déterminer le biais consensus des couches de confirmation ──
        direction, layers_aligned, bias_map = self._consensus_bias(conf_analyses, layers)
        if direction is None:
            return self._no_signal(
                f"Pas de consensus top-down ({', '.join(f'{tf}:{a.trend}' for tf,a in conf_analyses.items())})"
            )

        # ── Chercher l'entrée sur les TF d'exécution ──
        signal = None
        exec_tf_used = None
        for etf in exec_tfs:
            df_exec = dfs_by_tf.get(etf)
            if df_exec is None or len(df_exec) < 30:
                continue
            exec_layer = self.analyze_layer(df_exec, etf)
            sig = self._find_exec_entry(
                df_exec, exec_layer, direction, conf_analyses, pair
            )
            if sig is not None:
                signal      = sig
                exec_tf_used = etf
                break

        if signal is None:
            return self._no_signal(
                f"Biais {direction.upper()} confirmé ({'+'.join(layers_aligned)}) "
                f"mais aucun setup d'entrée sur {'/'.join(exec_tfs)}"
            )

        entry, confluences, exec_layer = signal
        close = entry

        # ── SL / TP dynamiques ──
        sl, tp, sl_mode = self._compute_sl_tp(
            direction    = direction,
            entry        = close,
            conf_analyses = conf_analyses,
            layers_aligned = layers_aligned,
            exec_layer   = exec_layer,
        )

        if sl == tp or abs(sl - entry) < 1e-8:
            return self._no_signal("SL/TP invalides — structure insuffisante")

        # ── Confiance ──
        confidence = min(1.0, (len(layers_aligned) * 0.3) + (len(confluences) * 0.1))

        setup_parts = [f"{tf}_BOS" for tf in layers_aligned] + [f"{exec_tf_used}_EXEC"]
        setup_type  = "MTF_" + "+".join(setup_parts)

        return MTFSMCSignal(
            valid          = True,
            direction      = direction,
            entry          = round(entry, 5),
            stop_loss      = round(sl, 5),
            take_profit    = round(tp, 5),
            sl_mode        = sl_mode,
            setup_type     = setup_type,
            confluence     = confluences,
            confidence     = confidence,
            timeframe_bias = bias_map,
            exec_tf        = exec_tf_used or "",
            reason         = (
                f"MTF-SMC {direction.upper()} | "
                f"Alignement: {'+'.join(layers_aligned)} | "
                f"Entrée: {exec_tf_used} | SL: {sl_mode}"
            ),
        )

    # ──────────────────────────────────────────
    # CONSENSUS TOP-DOWN
    # ──────────────────────────────────────────

    def _consensus_bias(
        self,
        analyses: Dict[str, LayerAnalysis],
        layer_order: List[str],
    ) -> Tuple[Optional[str], List[str], Dict[str, str]]:
        """
        Détermine le biais consensus en parcourant les couches dans l'ordre.
        Retourne (direction, layers_aligned, bias_map).

        Règle :
          - Le TF le plus haut (layers[0]) donne la direction primaire
          - Chaque TF suivant doit confirmer ou être neutre
          - Si un TF s'oppose activement → pas de signal
        """
        bias_map: Dict[str, str] = {}
        layers_aligned: List[str] = []
        primary_trend: Optional[str] = None

        for tf in layer_order:
            layer = analyses.get(tf)
            if layer is None:
                continue

            bias_map[tf] = layer.trend

            if primary_trend is None:
                if layer.trend in ("bullish", "bearish"):
                    primary_trend = layer.trend
                    layers_aligned.append(tf)
                # neutral au premier TF → pas assez d'info
                continue

            # TF suivant : doit confirmer ou être neutre
            if layer.trend == primary_trend:
                layers_aligned.append(tf)
            elif layer.trend == "neutral":
                pass   # neutre = pas de blocage, pas de bonus
            else:
                # Conflit explicite → pas de signal
                return None, [], bias_map

        if primary_trend is None:
            return None, [], bias_map

        direction = "buy" if primary_trend == "bullish" else "sell"
        return direction, layers_aligned, bias_map

    # ──────────────────────────────────────────
    # RECHERCHE D'ENTRÉE (TF EXÉCUTION)
    # ──────────────────────────────────────────

    def _find_exec_entry(
        self,
        df: pd.DataFrame,
        exec_layer: LayerAnalysis,
        direction: str,
        conf_analyses: Dict[str, LayerAnalysis],
        pair: str,
    ) -> Optional[Tuple[float, List[str], LayerAnalysis]]:
        """
        Cherche une entrée sur le TF d'exécution.
        Priorité :
          1. CHOCH local aligné + OB vierge
          2. CHOCH local aligné + FVG
          3. CHOCH local aligné seul (confluence faible)
        Retourne (entry_price, confluences, exec_layer) ou None.
        """
        close  = df['close'].iloc[-1]
        atr    = exec_layer.atr or 1e-5
        confl: List[str] = []

        # ── CHOCH local aligné avec la direction ──
        choch_ok = False
        if direction == "buy" and exec_layer.bos_type in ("CHOCH_BULLISH", "BOS_BULLISH"):
            choch_ok = True
            confl.append(f"CHOCH haussier {exec_layer.timeframe}")
        elif direction == "sell" and exec_layer.bos_type in ("CHOCH_BEARISH", "BOS_BEARISH"):
            choch_ok = True
            confl.append(f"CHOCH baissier {exec_layer.timeframe}")

        # ── Order Block d'entrée ──
        obs = exec_layer.order_blocks
        if config.SMC_OB_FRESH_ONLY:
            fresh = [o for o in obs if not o.tested]
            obs   = fresh if fresh else obs

        ob_entry = None
        if direction == "buy":
            candidates = [o for o in obs if o.direction == "bullish" and o.high < close]
            if candidates:
                ob = max(candidates, key=lambda x: x.high)
                if close - ob.high < atr * 2.0:
                    ob_entry = ob.high
                    confl.append(f"OB bullish @ {ob.high:.5f}{' (vierge)' if not ob.tested else ''}")
        else:
            candidates = [o for o in obs if o.direction == "bearish" and o.low > close]
            if candidates:
                ob = min(candidates, key=lambda x: x.low)
                if ob.low - close < atr * 2.0:
                    ob_entry = ob.low
                    confl.append(f"OB bearish @ {ob.low:.5f}{' (vierge)' if not ob.tested else ''}")

        # ── Fair Value Gap ──
        fvg_entry = None
        for fvg in reversed(exec_layer.fvgs):
            if direction == "buy" and fvg.direction == "bullish" and fvg.low < close < fvg.high:
                fvg_entry = close
                confl.append(f"FVG bullish {fvg.low:.5f}–{fvg.high:.5f}")
                break
            elif direction == "sell" and fvg.direction == "bearish" and fvg.low < close < fvg.high:
                fvg_entry = close
                confl.append(f"FVG bearish {fvg.low:.5f}–{fvg.high:.5f}")
                break

        # ── Volume spike (optionnel) ──
        if self._volume_ok(df):
            confl.append("Volume spike ≥2×")

        # Exiger au minimum : CHOCH local OU (OB/FVG + biais aligné)
        has_entry = ob_entry is not None or fvg_entry is not None
        if not choch_ok and not has_entry:
            return None

        entry = ob_entry or fvg_entry or close
        if not confl:
            return None

        return entry, confl, exec_layer

    # ──────────────────────────────────────────
    # SL / TP DYNAMIQUES
    # ──────────────────────────────────────────

    def _compute_sl_tp(
        self,
        direction:      str,
        entry:          float,
        conf_analyses:  Dict[str, LayerAnalysis],
        layers_aligned: List[str],
        exec_layer:     LayerAnalysis,
    ) -> Tuple[float, float, str]:
        """
        Calcule SL et TP selon les couches validées.

        SL logic :
          2+ couches alignées (H4+H1) → SL = niveau structurel H4 (très large)
          1 couche alignée (H1 seul)  → SL = niveau structurel H1
          fallback                    → SL = ATR × 1.5

        TP logic :
          H4 aligné → TP = swing H4 opposé (liquidité long terme)
          H1 seul   → TP = swing H1 opposé
          fallback  → SL_dist × 2.5
        """
        layers  = config.MTF_SMC_LAYERS   # ex: ["H4", "H1"]
        n_conf  = len(layers_aligned)

        # ── SL ──
        sl_mode = "tight_atr"
        sl      = entry + exec_layer.atr * 1.5 if direction == "sell" else entry - exec_layer.atr * 1.5

        if n_conf >= 2 and config.MTF_SMC_NO_SL_TREND:
            # SL structurel H4 (niveau invalidation macro)
            h4_layer = conf_analyses.get(layers[0])  # layer[0] = TF le plus haut
            if h4_layer:
                if direction == "buy":
                    sl = h4_layer.swing_low - h4_layer.atr * 0.3
                else:
                    sl = h4_layer.swing_high + h4_layer.atr * 0.3
                sl_mode = "structural_h4"

        elif n_conf == 1 and config.MTF_SMC_NO_SL_TREND:
            # SL structurel H1 (niveau invalidation intraday)
            tf1      = layers_aligned[0]
            layer1   = conf_analyses.get(tf1)
            if layer1:
                if direction == "buy":
                    sl = layer1.swing_low - layer1.atr * 0.3
                else:
                    sl = layer1.swing_high + layer1.atr * 0.3
                sl_mode = "structural_h1"

        # Sécurité : SL ne peut pas être pire que ATR × MTF_SMC_MAX_SL_ATR
        atr_ref    = exec_layer.atr or 1e-5
        max_sl_dist = atr_ref * config.MTF_SMC_MAX_SL_ATR
        actual_dist = abs(entry - sl)
        if actual_dist > max_sl_dist and sl_mode in ("structural_h4", "structural_h1"):
            # Replier au SL ATR max (protection flash crash)
            sl = entry - max_sl_dist if direction == "buy" else entry + max_sl_dist
            sl_mode += "_capped"

        sl_dist = abs(entry - sl)

        # ── TP ──
        tp = None

        # Chercher le swing opposé sur H4 en priorité
        h4_layer = conf_analyses.get(layers[0]) if layers else None
        h1_layer = conf_analyses.get(layers[1]) if len(layers) > 1 else None

        if h4_layer and n_conf >= 2:
            if direction == "buy":
                # TP = prochain swing high H4 au-dessus de l'entrée
                tp = h4_layer.swing_high if h4_layer.swing_high > entry + sl_dist * 0.5 else None
            else:
                tp = h4_layer.swing_low if h4_layer.swing_low < entry - sl_dist * 0.5 else None

        if tp is None and h1_layer:
            if direction == "buy":
                tp = h1_layer.swing_high if h1_layer.swing_high > entry + sl_dist * 0.3 else None
            else:
                tp = h1_layer.swing_low if h1_layer.swing_low < entry - sl_dist * 0.3 else None

        if tp is None:
            # Fallback : RR 2.5
            tp = entry + sl_dist * 2.5 if direction == "buy" else entry - sl_dist * 2.5

        return sl, tp, sl_mode

    # ──────────────────────────────────────────
    # UTILITAIRES
    # ──────────────────────────────────────────

    @staticmethod
    def _atr(df: pd.DataFrame, period: int = 14) -> float:
        try:
            if len(df) < period + 1:
                return 0.0
            high  = df['high'].astype(float)
            low   = df['low'].astype(float)
            close = df['close'].astype(float)
            tr = pd.concat([
                high - low,
                (high - close.shift()).abs(),
                (low  - close.shift()).abs(),
            ], axis=1).max(axis=1)
            return float(tr.rolling(period).mean().iloc[-1])
        except Exception:
            return 0.0

    def _trend_from_ema(self, df: pd.DataFrame, fast: int = 21, slow: int = 50) -> str:
        """Heuristique secondaire : croisement EMA si BOS/CHOCH indisponible."""
        try:
            if len(df) < slow + 1:
                return "neutral"
            close      = df['close'].astype(float)
            ema_fast   = float(close.ewm(span=fast, adjust=False).mean().iloc[-1])
            ema_slow   = float(close.ewm(span=slow, adjust=False).mean().iloc[-1])
            cur        = float(close.iloc[-1])
            if cur > ema_fast > ema_slow:
                return "bullish"
            if cur < ema_fast < ema_slow:
                return "bearish"
        except Exception:
            pass
        return "neutral"

    @staticmethod
    def _volume_ok(df: pd.DataFrame, mult: float = 2.0, window: int = 20) -> bool:
        """Vérifie que le volume courant est ≥ mult × moyenne glissante."""
        try:
            if 'volume' not in df.columns or df['volume'].iloc[-1] <= 0:
                return False
            avg = float(df['volume'].rolling(window).mean().iloc[-1])
            return float(df['volume'].iloc[-1]) >= avg * mult
        except Exception:
            return False

    @staticmethod
    def _no_signal(reason: str) -> MTFSMCSignal:
        return MTFSMCSignal(
            valid=False, direction="", entry=0.0,
            stop_loss=0.0, take_profit=0.0,
            sl_mode="", setup_type="", reason=reason,
        )
