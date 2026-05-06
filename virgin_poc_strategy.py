"""
virgin_poc_strategy.py
Virgin Point of Control (VPOC) — zones institutionnelles non-revisitées.

Théorie (Market Profile / Jardine Range) :
  Le POC d'une session = niveau de prix concentrant le plus grand volume échangé.
  Un VPOC (Virgin POC) = POC qui n'a jamais été revisité après la clôture
  de la session qui l'a créé.

  Les VPOCs agissent comme des zones de liquidité institutionnelle :
    • Support/Résistance fort : les institutions défendent leurs positions
      construites autour de ce niveau.
    • Aimant de prix : le marché tend à combler ces zones, surtout en range.

Logique de signal :
  BUY  : le prix approche d'un VPOC situé sous lui → support institutionnel vierge
  SELL : le prix approche d'un VPOC situé au-dessus → résistance institutionnelle vierge

  La distance d'approche est bornée par [min_distance_atr, proximity_atr] × ATR
  pour éviter les entrées trop loin ou déjà sur le niveau.

Volume Profile :
  Si la colonne "volume" est disponible et non nulle, le profil est calculé
  par volume. Sinon, un compte de barres (time-at-price) est utilisé.

Cluster institutionnel :
  Plusieurs VPOCs dans un rayon de 0.5 × ATR → zone de haute confluence.
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import logging

import config
from market_analysis import calc_atr

logger = logging.getLogger(__name__)


@dataclass
class VirginPOCSignal:
    valid:       bool
    direction:   str
    entry:       float
    stop_loss:   float
    take_profit: float
    setup_type:  str
    confidence:  float
    confluence:  List[str] = field(default_factory=list)
    reason:      str = ""
    poc_level:   float = 0.0    # Niveau du VPOC déclencheur
    poc_distance: float = 0.0   # Distance prix actuel ↔ VPOC


class VirginPOCStrategy:
    """
    Détecte les Virgin Points of Control sur les sessions passées et génère
    un signal de support/résistance lorsque le prix s'en approche.

    Paramètres :
        session_bars      : barres par session (24 = une journée H1, 6 = une journée H4)
        sessions          : nombre de sessions historiques à scanner
        price_bins        : résolution du volume profile (bins de prix)
        proximity_atr     : distance max prix ↔ VPOC pour déclencher (× ATR)
        min_distance_atr  : distance min prix ↔ VPOC (évite d'être déjà dessus)
        sl_atr_mult       : SL au-delà du VPOC (× ATR)
        rr                : Risk/Reward cible
    """

    def __init__(
        self,
        session_bars:      int   = 24,
        sessions:          int   = 10,
        price_bins:        int   = 100,
        proximity_atr:     float = 0.5,
        min_distance_atr:  float = 0.05,
        sl_atr_mult:       float = 0.8,
        rr:                float = 2.0,
    ):
        self.session_bars      = session_bars
        self.sessions          = sessions
        self.price_bins        = price_bins
        self.proximity_atr     = proximity_atr
        self.min_distance_atr  = min_distance_atr
        self.sl_atr_mult       = sl_atr_mult
        self.rr                = rr

    # ──────────────────────────────────────────
    # HELPERS VOLUME PROFILE
    # ──────────────────────────────────────────

    def _session_poc(
        self, session_df: pd.DataFrame
    ) -> Optional[Tuple[float, Optional[float], Optional[float]]]:
        """
        Calcule le POC d'une session via volume profile.
        Retourne (poc_price, vah, val) ou None.
        vah/val calculés si VPOC_VAH_VAL_ENABLED (Value Area = 70% du volume).
        """
        if len(session_df) < 2:
            return None

        highs = session_df["high"].astype(float).values
        lows  = session_df["low"].astype(float).values

        has_vol = (
            "volume" in session_df.columns
            and float(session_df["volume"].astype(float).sum()) > 0
        )
        volumes = (
            session_df["volume"].astype(float).values
            if has_vol
            else np.ones(len(session_df))
        )

        price_min = float(lows.min())
        price_max = float(highs.max())
        if price_max <= price_min:
            return None

        bins    = np.linspace(price_min, price_max, self.price_bins + 1)
        profile = np.zeros(self.price_bins)

        for lo, hi, vol in zip(lows, highs, volumes):
            lo_idx = max(0, int(np.searchsorted(bins, lo, side="left")) - 1)
            hi_idx = min(self.price_bins - 1, int(np.searchsorted(bins, hi, side="right")))
            n_bins = hi_idx - lo_idx + 1
            if n_bins > 0:
                profile[lo_idx : hi_idx + 1] += vol / n_bins

        poc_idx   = int(np.argmax(profile))
        poc_price = float((bins[poc_idx] + bins[poc_idx + 1]) / 2)

        vah = val = None
        if getattr(config, "VPOC_VAH_VAL_ENABLED", True):
            total_vol   = float(profile.sum())
            target      = total_vol * 0.70
            upper_idx   = poc_idx
            lower_idx   = poc_idx
            accumulated = float(profile[poc_idx])
            while accumulated < target and (upper_idx < len(profile) - 1 or lower_idx > 0):
                up_vol   = float(profile[upper_idx + 1]) if upper_idx < len(profile) - 1 else 0.0
                down_vol = float(profile[lower_idx - 1]) if lower_idx > 0 else 0.0
                if up_vol >= down_vol and upper_idx < len(profile) - 1:
                    upper_idx += 1
                    accumulated += up_vol
                elif lower_idx > 0:
                    lower_idx -= 1
                    accumulated += down_vol
                else:
                    break
            vah = float((bins[upper_idx] + bins[upper_idx + 1]) / 2)
            val = float((bins[lower_idx] + bins[lower_idx + 1]) / 2)

        return poc_price, vah, val

    def _is_virgin(
        self, poc: float, after_df: pd.DataFrame, tolerance: float
    ) -> bool:
        """
        Vérifie qu'aucune barre après la session n'a touché le POC.
        Touché = [low − tolerance, high + tolerance] contient poc.
        """
        if len(after_df) == 0:
            return True
        highs = after_df["high"].astype(float).values
        lows  = after_df["low"].astype(float).values
        for lo, hi in zip(lows, highs):
            if lo <= poc + tolerance and hi >= poc - tolerance:
                return False
        return True

    def _collect_virgin_pocs(
        self, df: pd.DataFrame, atr: float
    ) -> List[Tuple[float, str, Optional[float], Optional[float]]]:
        """
        Retourne tous les VPOCs actifs dans les `sessions` dernières sessions,
        sous la forme [(poc_price, "above"|"below", vah, val), ...].
        """
        current_price = float(df["close"].iloc[-1])
        touch_tol     = atr * 0.10
        total         = len(df) - 1

        vpocs: List[Tuple[float, str, Optional[float], Optional[float]]] = []

        for s in range(self.sessions):
            start = total - (s + 1) * self.session_bars
            end   = total - s * self.session_bars
            if start < 0:
                break

            session_df = df.iloc[start:end]
            after_df   = df.iloc[end:]

            result = self._session_poc(session_df)
            if result is None:
                continue
            poc, vah, val = result

            if self._is_virgin(poc, after_df, touch_tol):
                side = "above" if poc > current_price else "below"
                vpocs.append((poc, side, vah, val))

        return vpocs

    # ──────────────────────────────────────────
    # SIGNAL PRINCIPAL
    # ──────────────────────────────────────────

    def generate_signal(self, df: pd.DataFrame, pair: str) -> VirginPOCSignal:
        needed = self.sessions * self.session_bars + 5
        if len(df) < needed:
            return VirginPOCSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="VPOC", confidence=0,
                reason=f"Données insuffisantes ({len(df)} < {needed})",
            )

        atr = calc_atr(df)
        if atr <= 0:
            return VirginPOCSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="VPOC", confidence=0, reason="ATR invalide",
            )

        current_price = float(df["close"].iloc[-1])
        vpocs         = self._collect_virgin_pocs(df, atr)

        if not vpocs:
            return VirginPOCSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="VPOC", confidence=0,
                reason=f"Aucun VPOC actif trouvé sur {self.sessions} sessions",
            )

        prox_max = atr * self.proximity_atr
        prox_min = atr * self.min_distance_atr

        # ── Sélectionner le VPOC le plus proche dans la fenêtre de proximité ──
        best_poc  = None
        best_dist = float("inf")
        best_side = ""
        best_vah  = None
        best_val  = None

        for poc, side, vah, val in vpocs:
            dist = abs(current_price - poc)
            if prox_min <= dist <= prox_max and dist < best_dist:
                best_poc  = poc
                best_dist = dist
                best_side = side
                best_vah  = vah
                best_val  = val

        if best_poc is None:
            dists = sorted((abs(current_price - p), p, s) for p, s, vah, val in vpocs)
            d0, p0, _ = dists[0]
            return VirginPOCSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="VPOC", confidence=0,
                reason=(
                    f"{len(vpocs)} VPOC(s) actif(s) — plus proche={p0:.5f} "
                    f"à {d0:.5f} (fenêtre=[{prox_min:.5f}, {prox_max:.5f}])"
                ),
            )

        # ── Direction ──
        direction = "buy" if best_side == "below" else "sell"

        # ── SL / TP ──
        entry = current_price
        if direction == "buy":
            # SL : au bord de la Value Area Low si activé et disponible
            if getattr(config, "VPOC_SL_VALUE_AREA", False) and best_val is not None:
                sl = best_val - atr * 0.3
            else:
                sl = best_poc - atr * self.sl_atr_mult
            sl_dist = entry - sl
        else:
            if getattr(config, "VPOC_SL_VALUE_AREA", False) and best_vah is not None:
                sl = best_vah + atr * 0.3
            else:
                sl = best_poc + atr * self.sl_atr_mult
            sl_dist = sl - entry

        if sl_dist <= 0:
            return VirginPOCSignal(
                valid=False, direction="", entry=0, stop_loss=0, take_profit=0,
                setup_type="VPOC", confidence=0,
                reason="Géométrie SL invalide",
            )

        tp = (
            entry + sl_dist * self.rr if direction == "buy"
            else entry - sl_dist * self.rr
        )

        # ── Confluences et confiance ──
        pct_dist   = best_dist / atr * 100
        confluence = [
            f"Virgin POC à {best_poc:.5f} — "
            f"{'support' if direction == 'buy' else 'résistance'} institutionnel vierge",
            f"Distance={best_dist:.5f} ({pct_dist:.0f}% ATR) — jamais revisité",
            f"{len(vpocs)} VPOC(s) actif(s) sur {self.sessions} sessions scannées",
        ]

        confidence = 0.55
        # Proximité très serrée → qualité accrue
        if best_dist < prox_max * 0.35:
            confluence.append(f"Très proche du VPOC ({pct_dist:.0f}% ATR < 35% du seuil)")
            confidence += 0.10
        # VAH/VAL dans les confluences
        if best_vah is not None and best_val is not None:
            confluence.append(f"Value Area: VAH={best_vah:.5f} / VAL={best_val:.5f} (70% vol)")

        # Cluster : plusieurs VPOCs dans un rayon 0.5 × ATR autour du meilleur
        cluster = [
            p for p, s, _, __ in vpocs
            if s == best_side and abs(p - best_poc) < atr * 0.5 and p != best_poc
        ]
        if cluster:
            confluence.append(
                f"Cluster institutionnel — {len(cluster) + 1} VPOCs dans un rayon 0.5 × ATR"
            )
            confidence += 0.15

        return VirginPOCSignal(
            valid=True,
            direction=direction,
            entry=round(entry, 5),
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            setup_type=f"VPOC_{'SUPPORT' if direction == 'buy' else 'RESIST'}",
            confidence=round(min(confidence, 0.95), 3),
            confluence=confluence,
            reason=(
                f"Virgin POC {direction.upper()} | "
                f"POC={best_poc:.5f} | dist={best_dist:.5f}"
            ),
            poc_level=round(best_poc, 5),
            poc_distance=round(best_dist, 5),
        )
