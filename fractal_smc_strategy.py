"""
fractal_smc_strategy.py
Architecture SMC Fractale à Biais Directionnel Illimité

Cascade fractale H4 → H1 → M30 → M5/M1 :

  H4 (Ancrage)      — BOS/CHOCH macro ; si H4 contredit H1, réinitialise le biais global.
  H1 (Cerveau)      — Phase de participation Dow. Verrouille la direction.
                      SL = niveau structurel H1 (large). Si H4+H1 alignés → sl_mode=no_sl_fractal :
                      le bot ne coupe pas la position sur le SL technique, il scale in.
  M30 (Scout)       — CHOCH interne. H1 haussier + M30 CHOCH baissier :
                        • conserver les longs (structure H1 intacte)
                        • émettre un SELL court-terme jusqu'au prochain OB H1 (TP=OB H1)
  M5 / M1 (Lame)    — Entrée sur FVG retest ou Liquidity Sweep.

Innovations vs MTF-SMC classique :
  1. Equal Highs/Lows → TP ciblé sur zones de liquidité institutionnelle HTF
  2. No-SL directionnel + Circuit Breaker capital (SMC_FRACTAL_MAX_DD_PCT)
  3. M30 CHOCH exploitation (court-terme contre-tendance dans la tendance H1)
  4. Scaling-In Livermore sur OB H1 retesté (pyramidage à des prix meilleurs)
  5. H4 BOS override du biais H1 (réinitialisation de cycle)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import pandas as pd

import config
from mtf_smc_strategy import MTFSMCEngine, LayerAnalysis

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
# SIGNAL
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class FractalSMCSignal:
    """Signal produit par l'Architecture Fractale SMC."""
    valid:          bool
    direction:      str
    entry:          float
    stop_loss:      float    # SL structurel H1 (lot-sizing) — pas forcément envoyé au broker
    take_profit:    float
    sl_mode:        str      # "no_sl_fractal" | "structural_h1" | "structural_h4" | "tight_atr"
    setup_type:     str
    confluence:     List[str]       = field(default_factory=list)
    confidence:     float           = 0.0
    timeframe_bias: Dict[str, str]  = field(default_factory=dict)
    exec_tf:        str             = ""
    reason:         str             = ""
    no_sl:          bool            = False  # True = bot ne coupe pas, il scale in
    scale_in:       bool            = False  # True = pyramidage Livermore
    scale_level:    int             = 1
    m30_exploit:    bool            = False  # True = exploit CHOCH M30 court-terme
    eq_tp_used:     bool            = False  # True = TP sur Equal Highs/Lows

    @property
    def confluences(self):
        return self.confluence


# ──────────────────────────────────────────────────────────────────────────────
# MOTEUR
# ──────────────────────────────────────────────────────────────────────────────

class FractalSMCEngine(MTFSMCEngine):
    """
    Architecture SMC Fractale à Biais Directionnel Illimité.

    Hérite de MTFSMCEngine :  analyze_layer, _atr, _trend_from_ema, _volume_ok,
    _find_exec_entry, _consensus_bias.
    """

    _LAYERS   = ["H4", "H1"]
    _SCOUT_TF = "M30"
    _EXEC_TFS = ["M5", "M1"]

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE
    # ──────────────────────────────────────────

    def generate_signal(
        self,
        dfs_by_tf: Dict[str, pd.DataFrame],
        pair: str,
    ) -> FractalSMCSignal:

        # 1. Analyser les couches structurelles H4 + H1
        conf_analyses: Dict[str, LayerAnalysis] = {}
        for tf in self._LAYERS:
            df = dfs_by_tf.get(tf)
            if df is not None and len(df) >= 20:
                conf_analyses[tf] = self.analyze_layer(df, tf)

        if not conf_analyses:
            return self._no_sig("Données H4/H1 manquantes")

        h4_layer = conf_analyses.get("H4")
        h1_layer = conf_analyses.get("H1")

        # 2. H4 override du biais H1 (réinitialisation de cycle)
        # Preserve original H1 trend before override — M30 exploit uses it to detect
        # counter-trend pullbacks relative to the pre-override structural H1 direction.
        original_h1_trend = h1_layer.trend if h1_layer is not None else None
        override = self._h4_bias_override(h4_layer, h1_layer)
        if override is not None and h1_layer is not None:
            h1_layer.trend = override
            h1_layer.bias  = "long" if override == "bullish" else "short"
            logger.info(f"[FractalSMC] {pair} H4 override H1 → {override}")

        # 3. Consensus directionnel
        direction, layers_aligned, bias_map = self._consensus_bias(conf_analyses, self._LAYERS)

        if direction is None:
            if config.SMC_FRACTAL_M30_EXPLOIT:
                sig = self._try_m30_exploit(conf_analyses, dfs_by_tf, pair, original_h1_trend)
                if sig is not None:
                    return sig
            return self._no_sig(
                f"Pas de consensus ({', '.join(f'{tf}:{a.trend}' for tf, a in conf_analyses.items())})"
            )

        # 4. Exploitation CHOCH M30 (scout contre-tendance dans la tendance H1)
        if config.SMC_FRACTAL_M30_EXPLOIT:
            sig = self._try_m30_exploit(conf_analyses, dfs_by_tf, pair, original_h1_trend)
            if sig is not None:
                return sig

        # 5. Entrée sur TF d'exécution (M5 → M1 → M30 fallback)
        signal      = None
        exec_tf_used = None
        for etf in self._EXEC_TFS:
            df_e = dfs_by_tf.get(etf)
            if df_e is None or len(df_e) < 30:
                continue
            exec_layer = self.analyze_layer(df_e, etf)
            sig = self._find_exec_entry(df_e, exec_layer, direction, conf_analyses, pair)
            if sig is not None:
                signal, exec_tf_used = sig, etf
                break

        if signal is None:
            df_m30 = dfs_by_tf.get(self._SCOUT_TF)
            if df_m30 is not None and len(df_m30) >= 30:
                sl = self.analyze_layer(df_m30, self._SCOUT_TF)
                sig = self._find_exec_entry(df_m30, sl, direction, conf_analyses, pair)
                if sig is not None:
                    signal, exec_tf_used = sig, self._SCOUT_TF

        if signal is None:
            return self._no_sig(
                f"Biais {direction.upper()} ({'+'.join(layers_aligned)}) — "
                f"aucun setup sur {'/'.join(self._EXEC_TFS + [self._SCOUT_TF])}"
            )

        entry, confluences, exec_layer = signal

        # 6. Scaling-in : est-ce un niveau de pyramidage Livermore ?
        is_scale, scale_lvl = self._check_scale_in(direction, entry, h1_layer, layers_aligned)

        # 7. SL / TP fractals
        sl, tp, sl_mode, no_sl, eq_used = self._compute_sl_fractal(
            direction, entry, conf_analyses, layers_aligned, exec_layer, dfs_by_tf
        )

        if tp <= 0 or sl <= 0:
            return self._no_sig("SL/TP invalides — structure insuffisante")

        # 8. Confiance
        confidence = min(1.0, len(layers_aligned) * 0.3 + len(confluences) * 0.08)
        if is_scale:
            confidence = min(confidence + 0.10, 1.0)
        if eq_used:
            confidence = min(confidence + 0.05, 1.0)

        parts = [f"{tf}_BOS" for tf in layers_aligned] + [f"{exec_tf_used}_EXEC"]
        if no_sl:
            parts.append("NO_SL_DIRECTIONAL")
        if is_scale:
            parts.append(f"SCALE_IN_L{scale_lvl}")
        setup_type = "FRACTAL_" + "+".join(parts)

        return FractalSMCSignal(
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
                f"Fractal SMC {direction.upper()} | "
                f"{'+'.join(layers_aligned)} | Exec:{exec_tf_used} | SL:{sl_mode}"
                + (" | SCALE_IN" if is_scale else "")
                + (" | EQ_TP" if eq_used else "")
            ),
            no_sl       = no_sl,
            scale_in    = is_scale,
            scale_level = scale_lvl,
            eq_tp_used  = eq_used,
        )

    # ──────────────────────────────────────────
    # H4 BIAS OVERRIDE
    # ──────────────────────────────────────────

    @staticmethod
    def _h4_bias_override(
        h4: Optional[LayerAnalysis],
        h1: Optional[LayerAnalysis],
    ) -> Optional[str]:
        """
        Si H4 a un BOS/CHOCH frais qui contredit H1 → H4 réinitialise le biais.
        Retourne "bullish" | "bearish" | None.
        """
        if h4 is None or h1 is None or h4.bos_type is None:
            return None
        h4_dir = "bullish" if "BULLISH" in h4.bos_type else "bearish"
        if h4_dir != h1.trend and h1.trend != "neutral":
            return h4_dir
        return None

    # ──────────────────────────────────────────
    # M30 CHOCH EXPLOITATION
    # ──────────────────────────────────────────

    def _try_m30_exploit(
        self,
        conf_analyses: Dict[str, LayerAnalysis],
        dfs_by_tf: Dict[str, pd.DataFrame],
        pair: str,
        original_h1_trend: Optional[str] = None,
    ) -> Optional[FractalSMCSignal]:
        """
        H1 haussier + M30 CHOCH baissier → SELL court-terme jusqu'au prochain OB H1.
        H1 baissier + M30 CHOCH haussier → BUY court-terme jusqu'au prochain OB H1.
        Conserve les positions ouvertes H1 intactes (structure non cassée).

        `original_h1_trend` — tendance H1 AVANT le H4 override. Utilisé pour détecter
        les retracements contre la structure H1 originelle (pas la direction post-override).
        """
        h1_layer = conf_analyses.get("H1")
        df_m30   = dfs_by_tf.get("M30")
        if h1_layer is None or df_m30 is None or len(df_m30) < 30:
            return None

        m30_layer = self.analyze_layer(df_m30, "M30")
        close     = float(df_m30['close'].iloc[-1])
        atr       = m30_layer.atr or h1_layer.atr or 1e-5

        # Use original H1 trend for exploit direction check so H4 override doesn't
        # mask the intra-H1-cycle pullback opportunity.
        h1_trend_for_exploit = original_h1_trend if original_h1_trend is not None else h1_layer.trend

        # H1 bullish + M30 CHOCH bearish → exploit SELL court-terme
        if (h1_trend_for_exploit == "bullish"
                and m30_layer.bos_type in ("CHOCH_BEARISH", "BOS_BEARISH")):
            exploit_dir = "sell"
            obs_h1 = sorted(
                [o for o in h1_layer.order_blocks
                 if o.direction == "bullish" and o.high < close],
                key=lambda x: x.high, reverse=True,
            )
            if not obs_h1:
                return None
            target   = obs_h1[0]
            tp       = target.high
            sl_price = close + atr * 1.0
            if close - tp < atr * 0.5:
                return None
            exploit_bias = {"H1": "bullish", "M30": "bearish"}

        # H1 bearish + M30 CHOCH bullish → exploit BUY court-terme
        elif (h1_trend_for_exploit == "bearish"
              and m30_layer.bos_type in ("CHOCH_BULLISH", "BOS_BULLISH")):
            exploit_dir = "buy"
            obs_h1 = sorted(
                [o for o in h1_layer.order_blocks
                 if o.direction == "bearish" and o.low > close],
                key=lambda x: x.low,
            )
            if not obs_h1:
                return None
            target   = obs_h1[0]
            tp       = target.low
            sl_price = close - atr * 1.0
            if tp - close < atr * 0.5:
                return None
            exploit_bias = {"H1": "bearish", "M30": "bullish"}

        else:
            return None

        conf = [
            f"M30 CHOCH {'baissier' if exploit_dir == 'sell' else 'haussier'} "
            f"(exploitation retracement H1 {'haussier' if exploit_dir == 'sell' else 'baissier'})",
            f"OB H1 cible @ {target.high if exploit_dir == 'sell' else target.low:.5f}"
            + (" (vierge)" if not target.tested else ""),
        ]
        if self._volume_ok(df_m30):
            conf.append("Volume spike M30 ≥2×")

        confidence = 0.55 + (0.08 if not target.tested else 0.0)
        logger.info(
            f"[FractalSMC] {pair} M30 exploit {exploit_dir.upper()} "
            f"entry={close:.5f} tp={tp:.5f}"
        )

        return FractalSMCSignal(
            valid          = True,
            direction      = exploit_dir,
            entry          = round(close, 5),
            stop_loss      = round(sl_price, 5),
            take_profit    = round(tp, 5),
            sl_mode        = "m30_exploit_atr",
            setup_type     = "FRACTAL_M30_EXPLOIT",
            confluence     = conf,
            confidence     = confidence,
            timeframe_bias = exploit_bias,
            exec_tf        = "M30",
            reason         = f"Fractal M30 CHOCH Exploit {exploit_dir.upper()} → OB H1",
            m30_exploit    = True,
        )

    # ──────────────────────────────────────────
    # SCALING-IN DETECTION
    # ──────────────────────────────────────────

    def _check_scale_in(
        self,
        direction:      str,
        entry:          float,
        h1_layer:       Optional[LayerAnalysis],
        layers_aligned: List[str],
    ) -> Tuple[bool, int]:
        """Vérifie si l'entrée coïncide avec un OB H1 → pyramidage Livermore."""
        if not config.SMC_FRACTAL_SCALING_IN:
            return False, 1
        if h1_layer is None or "H1" not in layers_aligned:
            return False, 1
        atr = h1_layer.atr or 1e-5
        for ob in h1_layer.order_blocks:
            if direction == "buy" and ob.direction == "bullish":
                if abs(entry - ob.high) < atr * 0.5:
                    return True, 2
            elif direction == "sell" and ob.direction == "bearish":
                if abs(entry - ob.low) < atr * 0.5:
                    return True, 2
        return False, 1

    # ──────────────────────────────────────────
    # EQUAL HIGHS / LOWS DETECTION
    # ──────────────────────────────────────────

    def _detect_equal_levels(
        self,
        df:        pd.DataFrame,
        direction: str,
        atr:       float,
    ) -> Optional[float]:
        """
        Détecte Equal Highs (BUY → TP cible au-dessus) ou Equal Lows (SELL → TP cible en dessous).
        Deux swing extrêmes à ± (SMC_FRACTAL_EQ_TOLERANCE_ATR × ATR) = zone de liquidité.
        """
        try:
            lookback = getattr(config, "SMC_FRACTAL_EQ_LOOKBACK", 50)
            tol      = getattr(config, "SMC_FRACTAL_EQ_TOLERANCE_ATR", 0.3) * atr
            df_sl    = df.tail(lookback)
            close    = float(df['close'].iloc[-1])

            if direction == "buy":
                vals = df_sl['high'].astype(float).values
                for i in range(len(vals) - 1):
                    for j in range(i + 2, len(vals)):   # gap d'au moins 2 barres
                        if abs(vals[i] - vals[j]) <= tol:
                            level = (vals[i] + vals[j]) / 2
                            if level > close:
                                return level
            else:
                vals = df_sl['low'].astype(float).values
                for i in range(len(vals) - 1):
                    for j in range(i + 2, len(vals)):
                        if abs(vals[i] - vals[j]) <= tol:
                            level = (vals[i] + vals[j]) / 2
                            if level < close:
                                return level
        except Exception:
            pass
        return None

    # ──────────────────────────────────────────
    # SL / TP FRACTALS
    # ──────────────────────────────────────────

    def _compute_sl_fractal(
        self,
        direction:      str,
        entry:          float,
        conf_analyses:  Dict[str, LayerAnalysis],
        layers_aligned: List[str],
        exec_layer:     LayerAnalysis,
        dfs_by_tf:      Dict[str, pd.DataFrame],
    ) -> Tuple[float, float, str, bool, bool]:
        """
        Retourne (sl, tp, sl_mode, no_sl, eq_tp_used).

        SL :
          H4+H1 alignés → sl_mode="no_sl_fractal", SL = structurel H1
                          (bot ne coupe pas sur ce SL, il scale in ; Circuit Breaker global)
          H1 seul        → SL structurel H1
          fallback       → ATR × 1.5

        TP (priorité décroissante) :
          1. Equal Highs/Lows H4
          2. Equal Highs/Lows H1
          3. Swing structurel H4 → H1
          4. Fallback ATR × 2.5
        """
        n_conf   = len(layers_aligned)
        h4_layer = conf_analyses.get("H4")
        h1_layer = conf_analyses.get("H1")
        atr_exec = exec_layer.atr or 1e-5
        no_sl    = False

        # ── SL ──
        sl_mode = "tight_atr"
        sl      = entry - atr_exec * 1.5 if direction == "buy" else entry + atr_exec * 1.5

        if n_conf >= 1 and h1_layer is not None:
            sl = (h1_layer.swing_low - h1_layer.atr * 0.3
                  if direction == "buy"
                  else h1_layer.swing_high + h1_layer.atr * 0.3)
            sl_mode = "structural_h1"

        if n_conf >= 2 and getattr(config, "SMC_FRACTAL_NO_SL_ALIGNED", True):
            # No-SL directionnel : SL structurel H1 sert au lot-sizing uniquement.
            # Le bot ne coupera pas la position sur ce niveau — il scale in.
            # Le Circuit Breaker (SMC_FRACTAL_MAX_DD_PCT) est le seul filet de sécurité.
            no_sl   = True
            sl_mode = "no_sl_fractal"

        # Cap sécurité (flash-crash)
        max_dist = atr_exec * getattr(config, "MTF_SMC_MAX_SL_ATR", 20.0)
        if sl > 0 and abs(entry - sl) > max_dist:
            sl      = entry - max_dist if direction == "buy" else entry + max_dist
            sl_mode += "_capped"

        sl_dist = abs(entry - sl) if sl > 0 else atr_exec * 2.5

        # ── TP : Equal Highs/Lows en priorité ──
        tp      = None
        eq_used = False

        if getattr(config, "SMC_FRACTAL_EQ_HIGHS_TP", True):
            df_h4 = dfs_by_tf.get("H4")
            if df_h4 is not None and h4_layer is not None:
                lvl = self._detect_equal_levels(df_h4, direction, h4_layer.atr)
                if lvl is not None:
                    tp, eq_used = lvl, True

            if tp is None:
                df_h1 = dfs_by_tf.get("H1")
                if df_h1 is not None and h1_layer is not None:
                    lvl = self._detect_equal_levels(df_h1, direction, h1_layer.atr)
                    if lvl is not None:
                        tp, eq_used = lvl, True

        # Swing structurel HTF
        if tp is None and h4_layer and n_conf >= 2:
            cand = h4_layer.swing_high if direction == "buy" else h4_layer.swing_low
            if direction == "buy" and cand > entry:
                tp = cand
            elif direction == "sell" and cand < entry:
                tp = cand

        if tp is None and h1_layer:
            cand = h1_layer.swing_high if direction == "buy" else h1_layer.swing_low
            if direction == "buy" and cand > entry:
                tp = cand
            elif direction == "sell" and cand < entry:
                tp = cand

        if tp is None:
            tp = entry + sl_dist * 2.5 if direction == "buy" else entry - sl_dist * 2.5

        return sl, tp, sl_mode, no_sl, eq_used

    # ──────────────────────────────────────────
    # HELPER
    # ──────────────────────────────────────────

    @staticmethod
    def _no_sig(reason: str) -> FractalSMCSignal:
        return FractalSMCSignal(
            valid=False, direction="", entry=0.0,
            stop_loss=0.0, take_profit=0.0,
            sl_mode="", setup_type="", reason=reason,
        )
