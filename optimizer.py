"""
optimizer.py
Optimisation dynamique des paramètres de stratégie.

Méthodes :
  grid   — Grid Search   : exploration exhaustive (toutes les combinaisons)
  random — Random Search : N combinaisons aléatoires (rapide, grand espace)
  ga     — Algorithme Génétique : évolution des paramètres

Architecture :
  Les stratégies du bot ont des paramètres en attributs d'instance.
  L'optimiseur injecte temporairement des valeurs sur ces attributs,
  lance un backtest, restaure les valeurs originales, et répète.

Utilisation :
  opt    = StrategyOptimizer(backtester)
  result = opt.run(df, engine, pair, "momentum", method="random", n_iter=50)
  print(StrategyOptimizer.format_result(result))
"""

import random
import logging
import numpy as np
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from itertools import product

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────
# ESPACES DE PARAMÈTRES PAR STRATÉGIE
# ─────────────────────────────────────────────────────────────────
# Format : { attr_name : [val1, val2, ...] }
# attr_name correspond à un attribut de l'instance stratégie dans le StrategyEngine

PARAM_SPACES: Dict[str, Dict[str, List[Any]]] = {
    "momentum": {
        "short_window": [20, 30, 50, 80],
        "long_window":  [100, 150, 200],
        "rr":           [2.0, 2.5, 3.0],
        "use_alma":     [True, False],
        "use_hma":      [True, False],   # HMA (Hull) — lag minimal
    },
    "meanreversion": {
        "window":   [15, 20, 25, 30],
        "num_std":  [1.5, 2.0, 2.5],
        "rsi_os":   [30, 35, 40],
        "rsi_ob":   [60, 65, 70],
    },
    "rsimomentum": {
        "period":              [10, 14, 21],
        "oversold":            [25.0, 30.0, 35.0],
        "overbought":          [65.0, 70.0, 75.0],
        "rr":                  [1.5, 2.0, 2.5],
        "green_rsi_period":    [9, 13, 21],        # Green indicator — RSI court terme
        "green_slope_period":  [3, 5, 8],          # Fenêtre de pente
        "green_rsi_buy_max":   [30.0, 35.0, 40.0],
        "green_rsi_sell_min":  [60.0, 65.0, 70.0],
    },
    "rocmomentum": {
        "window_short": [3, 5, 8],
        "window_mid":   [8, 10, 15],
        "window_long":  [15, 20, 30],
        "pct_buy":      [75.0, 80.0, 85.0],
        "pct_sell":     [15.0, 20.0, 25.0],
    },
    "abcd": {
        "swing_lookback": [8, 10, 14],
        "rr":             [2.0, 2.5, 3.0],
    },
    "gap": {
        "min_size_mult": [0.5, 1.0, 1.5],
        "rr":            [2.0, 2.5, 3.0],
    },
    "ict": {
        "atr_sl_mult":    [1.0, 1.5, 2.0],
        "rr":             [2.0, 2.5, 3.0],
        "swing_lookback": [3, 5, 8],
        "ote_fib_low":    [0.5, 0.618, 0.65],
        "ote_fib_high":   [0.705, 0.786, 0.85],
    },
    "priceaction": {
        "tolerance_pct": [0.0005, 0.001, 0.002, 0.003],
        "atr_buffer":    [0.2, 0.3, 0.5, 0.8],
        "atr_fallback":  [1.0, 1.5, 2.0],
        "rr":            [2.0, 2.5, 3.0],
        "adaptive":      [True, False],
    },
}

# Mapping : nom stratégie → attribut dans StrategyEngine
_ENGINE_ATTR: Dict[str, str] = {
    "momentum":      "momentum",
    "meanreversion": "mean_rev",
    "rsimomentum":   "rsi_mom",
    "rocmomentum":   "roc_mom",
    "abcd":          "abcd_strat",
    "gap":           "gap_strat",
    "ict":           "ict",
    "priceaction":   "pa",       # PriceActionStrategy (CPO Strauss)
}

OPTIMIZABLE_STRATEGIES = list(PARAM_SPACES.keys())


# ─────────────────────────────────────────────────────────────────
# RÉSULTAT
# ─────────────────────────────────────────────────────────────────

@dataclass
class OptimizationResult:
    strategy:     str
    pair:         str
    method:       str
    n_evaluated:  int
    best_params:  Dict[str, Any]
    best_pf:      float
    best_wr:      float
    best_pnl:     float
    best_sharpe:  float
    best_dd:      float
    best_sortino: float = 0.0
    top_results:  List[Dict[str, Any]] = field(default_factory=list)


# ─────────────────────────────────────────────────────────────────
# OPTIMISEUR
# ─────────────────────────────────────────────────────────────────

class StrategyOptimizer:
    """
    Optimise les paramètres d'une stratégie via Grid Search,
    Random Search ou Algorithme Génétique.

    Critère de fitness : Profit Factor (principal) pondéré par le Win Rate.
    Les combinaisons sans trades sont ignorées.
    """

    def __init__(self, backtester):
        self.backtester = backtester

    # ──────────────────────────────────────────
    # INJECTION / RESTAURATION DES PARAMÈTRES
    # ──────────────────────────────────────────

    @staticmethod
    def _get_instance(engine, strategy_name: str):
        attr = _ENGINE_ATTR.get(strategy_name)
        return getattr(engine, attr, None) if attr else None

    @staticmethod
    def _save(instance, keys: List[str]) -> Dict[str, Any]:
        return {k: getattr(instance, k) for k in keys if hasattr(instance, k)}

    @staticmethod
    def _inject(instance, params: Dict[str, Any]) -> None:
        for k, v in params.items():
            if hasattr(instance, k):
                setattr(instance, k, v)

    @staticmethod
    def _restore(instance, original: Dict[str, Any]) -> None:
        for k, v in original.items():
            setattr(instance, k, v)

    # ──────────────────────────────────────────
    # ÉVALUATION D'UNE COMBINAISON
    # ──────────────────────────────────────────

    @staticmethod
    def _sortino(pnl_list: list, periods_per_year: int = 252) -> float:
        """
        Sortino ratio annualisé — pénalise uniquement la volatilité négative.
        Strauss (Green Book) : critère de fitness préféré au Sharpe car il ne
        pénalise pas les fortes hausses.

        Sortino = (μ / σ_downside) × √T
        σ_downside = écart-type des retours négatifs seulement.
        """
        if len(pnl_list) < 2:
            return 0.0
        arr = [x for x in pnl_list if x is not None]
        mu  = sum(arr) / len(arr)
        neg = [x for x in arr if x < 0]
        if not neg:
            return 10.0   # Aucune perte → score maximum plafonné
        downside_std = (sum(x ** 2 for x in neg) / len(neg)) ** 0.5
        if downside_std == 0:
            return 0.0
        return (mu / downside_std) * (periods_per_year ** 0.5)

    def _evaluate(
        self,
        df,
        engine,
        pair:          str,
        strategy_name: str,
        params:        Dict[str, Any],
    ) -> Optional[Dict]:
        """Injecte les params, lance un backtest, restaure, retourne les métriques."""
        instance = self._get_instance(engine, strategy_name)
        if instance is None:
            return None

        original = self._save(instance, list(params.keys()))
        try:
            self._inject(instance, params)
            r = self.backtester.run(df, engine, pair, strategy_name)
            if r is None or r.total_trades == 0:
                return None

            # Sortino comme critère principal (Strauss CPO)
            pnl_list = [t.pnl_usd for t in r.trades if t.result in ("win", "loss")]
            sortino  = self._sortino(pnl_list)

            # Score composite : Sortino pondéré par PF, pénalisé par DD excessif
            dd_penalty = max(0.1, 1 + r.max_drawdown_pct / 100)
            score = sortino * (r.profit_factor ** 0.5) * dd_penalty

            return {
                "params":  dict(params),
                "pf":      r.profit_factor,
                "wr":      r.win_rate,
                "pnl":     r.total_pnl_usd,
                "sharpe":  r.sharpe_ratio,
                "sortino": round(sortino, 3),
                "dd":      r.max_drawdown_pct,
                "trades":  r.total_trades,
                "score":   round(score, 4),
            }
        except Exception as e:
            logger.debug(f"[Optimizer] Erreur {strategy_name} {params}: {e}")
            return None
        finally:
            self._restore(instance, original)

    # ──────────────────────────────────────────
    # GRID SEARCH
    # ──────────────────────────────────────────

    def grid_search(
        self, df, engine, pair: str, strategy_name: str
    ) -> List[Dict]:
        space  = PARAM_SPACES.get(strategy_name, {})
        keys   = list(space.keys())
        combos = list(product(*[space[k] for k in keys]))
        logger.info(f"[Optimizer] Grid Search — {len(combos)} combinaisons")

        results = []
        for combo in combos:
            r = self._evaluate(df, engine, pair, strategy_name, dict(zip(keys, combo)))
            if r:
                results.append(r)
        return sorted(results, key=lambda x: x["score"], reverse=True)

    # ──────────────────────────────────────────
    # RANDOM SEARCH
    # ──────────────────────────────────────────

    def random_search(
        self, df, engine, pair: str, strategy_name: str, n_iter: int = 50
    ) -> List[Dict]:
        space   = PARAM_SPACES.get(strategy_name, {})
        keys    = list(space.keys())
        seen: set = set()
        results   = []
        logger.info(f"[Optimizer] Random Search — {n_iter} itérations")

        for _ in range(n_iter):
            params = {k: random.choice(space[k]) for k in keys}
            sig    = str(sorted(params.items()))
            if sig in seen:
                continue
            seen.add(sig)
            r = self._evaluate(df, engine, pair, strategy_name, params)
            if r:
                results.append(r)
        return sorted(results, key=lambda x: x["score"], reverse=True)

    # ──────────────────────────────────────────
    # ALGORITHME GÉNÉTIQUE
    # ──────────────────────────────────────────

    def genetic_algorithm(
        self,
        df,
        engine,
        pair:           str,
        strategy_name:  str,
        pop_size:       int   = 20,
        n_gen:          int   = 15,
        crossover_rate: float = 0.8,
        mutation_rate:  float = 0.25,
        tournament_k:   int   = 3,
    ) -> List[Dict]:
        """
        Chromosome = liste d'index dans l'espace discret de chaque paramètre.
        Sélection par tournoi, croisement monopoint, mutation aléatoire.
        Élitisme : les 2 meilleurs individus sont conservés sans modification.
        """
        space    = PARAM_SPACES.get(strategy_name, {})
        keys     = list(space.keys())
        spaces   = [space[k] for k in keys]
        n_params = len(keys)

        if n_params == 0:
            return []

        def _decode(ind):
            return {keys[i]: spaces[i][ind[i]] for i in range(n_params)}

        def _rand_ind():
            return [random.randint(0, len(s) - 1) for s in spaces]

        def _fitness(ind):
            r = self._evaluate(df, engine, pair, strategy_name, _decode(ind))
            return r["score"] if r else 0.0

        def _tournament(pop, fits):
            cands = random.sample(range(len(pop)), min(tournament_k, len(pop)))
            return pop[max(cands, key=lambda i: fits[i])][:]

        def _crossover(p1, p2):
            if random.random() > crossover_rate or n_params < 2:
                return p1[:], p2[:]
            pt = random.randint(1, n_params - 1)
            return p1[:pt] + p2[pt:], p2[:pt] + p1[pt:]

        def _mutate(ind):
            ind = ind[:]
            for i in range(n_params):
                if random.random() < mutation_rate:
                    ind[i] = random.randint(0, len(spaces[i]) - 1)
            return ind

        logger.info(f"[Optimizer] GA — pop={pop_size} gen={n_gen}")
        population = [_rand_ind() for _ in range(pop_size)]
        all_results: List[Dict] = []
        seen_sigs: set = set()

        for gen in range(n_gen):
            fitnesses = [_fitness(ind) for ind in population]

            # Stocker les résultats non-nuls uniques
            for ind, fit in zip(population, fitnesses):
                if fit > 0:
                    sig = str(sorted(_decode(ind).items()))
                    if sig not in seen_sigs:
                        seen_sigs.add(sig)
                        r = self._evaluate(df, engine, pair, strategy_name, _decode(ind))
                        if r:
                            all_results.append(r)

            # Élitisme : top 2 passent sans modification
            elite_idxs = sorted(range(len(population)), key=lambda i: fitnesses[i], reverse=True)[:2]
            new_pop = [population[i][:] for i in elite_idxs]

            while len(new_pop) < pop_size:
                p1 = _tournament(population, fitnesses)
                p2 = _tournament(population, fitnesses)
                c1, c2 = _crossover(p1, p2)
                new_pop.append(_mutate(c1))
                if len(new_pop) < pop_size:
                    new_pop.append(_mutate(c2))

            population = new_pop[:pop_size]
            best_fit = max(fitnesses) if fitnesses else 0
            logger.debug(f"[Optimizer] GA gen {gen+1}/{n_gen} — score={best_fit:.4f}")

        return sorted(all_results, key=lambda x: x["score"], reverse=True)

    # ──────────────────────────────────────────
    # POINT D'ENTRÉE
    # ──────────────────────────────────────────

    def run(
        self,
        df,
        engine,
        pair:          str,
        strategy_name: str,
        method:        str = "random",
        n_iter:        int = 50,
        pop_size:      int = 20,
        n_gen:         int = 15,
    ) -> Optional[OptimizationResult]:
        if strategy_name not in PARAM_SPACES:
            logger.warning(f"[Optimizer] Stratégie non optimisable : {strategy_name}")
            return None

        if method == "grid":
            results = self.grid_search(df, engine, pair, strategy_name)
        elif method == "ga":
            results = self.genetic_algorithm(df, engine, pair, strategy_name, pop_size, n_gen)
        else:
            results = self.random_search(df, engine, pair, strategy_name, n_iter)

        if not results:
            return None

        best = results[0]
        return OptimizationResult(
            strategy     = strategy_name,
            pair         = pair,
            method       = method,
            n_evaluated  = len(results),
            best_params  = best["params"],
            best_pf      = best["pf"],
            best_wr      = best["wr"],
            best_pnl     = best["pnl"],
            best_sharpe  = best["sharpe"],
            best_sortino = best.get("sortino", 0.0),
            best_dd      = best["dd"],
            top_results  = results[:5],
        )

    # ──────────────────────────────────────────
    # WALK-FORWARD AUTO-OPT TP/SL (QUANT_MODE)
    # ──────────────────────────────────────────

    def run_wfa_quant_sltp(
        self,
        df,
        engine,
        pair:       str,
        strategy:   str,
        tp_values:  list,
        sl_values:  list,
    ) -> Optional[Dict]:
        """
        Balaye toutes les combinaisons (QUANT_TP_PCT × QUANT_SL_PCT) via backtest
        et retourne la meilleure selon le Sortino ratio.

        Retourne un dict {"tp_pct": ..., "sl_pct": ..., "sortino": ..., "pf": ...,
                          "wr": ..., "trades": ...} ou None si aucun résultat.
        """
        best = None
        best_score = -999.0

        for tp_pct in tp_values:
            for sl_pct in sl_values:
                if sl_pct <= 0 or tp_pct <= 0:
                    continue
                try:
                    r = self.backtester.run(
                        df, engine, pair, strategy,
                        quant_tp_pct=tp_pct,
                        quant_sl_pct=sl_pct,
                    )
                except Exception as e:
                    logger.debug(f"[WFA SLTP] erreur tp={tp_pct} sl={sl_pct}: {e}")
                    continue

                if r is None or r.total_trades < 5:
                    continue

                pnl_list = [t.pnl_usd for t in r.trades if t.result in ("win", "loss")]
                sortino  = self._sortino(pnl_list)
                dd_pen   = max(0.1, 1 + r.max_drawdown_pct / 100)
                score    = sortino * (r.profit_factor ** 0.5) * dd_pen

                logger.debug(
                    f"[WFA SLTP] tp={tp_pct}% sl={sl_pct}% | "
                    f"sor={sortino:.3f} pf={r.profit_factor:.2f} "
                    f"T={r.total_trades} score={score:.4f}"
                )

                if score > best_score:
                    best_score = score
                    best = {
                        "tp_pct":  tp_pct,
                        "sl_pct":  sl_pct,
                        "sortino": round(sortino, 3),
                        "pf":      r.profit_factor,
                        "wr":      r.win_rate,
                        "trades":  r.total_trades,
                        "score":   round(score, 4),
                    }

        if best:
            logger.info(
                f"[WFA SLTP] Meilleur combo → TP={best['tp_pct']}% SL={best['sl_pct']}% "
                f"| Sortino={best['sortino']} PF={best['pf']:.2f} T={best['trades']}"
            )
        return best

    # ──────────────────────────────────────────
    # AUTO-APPLY — injection des meilleurs params
    # ──────────────────────────────────────────

    def apply_best_params(self, engine, strategy_name: str, result: "OptimizationResult") -> bool:
        """
        Injecte directement les meilleurs paramètres trouvés dans l'instance
        de stratégie du StrategyEngine (live — sans redémarrage).

        Retourne True si l'injection a réussi.
        """
        instance = self._get_instance(engine, strategy_name)
        if instance is None:
            logger.warning(f"[Optimizer] apply_best_params : instance introuvable pour {strategy_name}")
            return False
        self._inject(instance, result.best_params)
        logger.info(
            f"[Optimizer] Meilleurs params appliqués → {strategy_name} : {result.best_params}"
        )
        return True

    # ──────────────────────────────────────────
    # FORMATAGE TELEGRAM
    # ──────────────────────────────────────────

    @staticmethod
    def format_result(r: OptimizationResult) -> str:
        method_labels = {
            "grid":   "Grid Search (exhaustif)",
            "random": "Random Search",
            "ga":     "Algorithme Génétique",
        }
        pf_icon  = "✅" if r.best_pf >= 1.5 else ("⚠️" if r.best_pf >= 1.0 else "❌")
        wr_icon  = "✅" if r.best_wr >= 55  else ("⚠️" if r.best_wr >= 45  else "❌")
        pnl_icon = "📈" if r.best_pnl >= 0 else "📉"
        dd_icon  = "✅" if r.best_dd >= -10 else ("⚠️" if r.best_dd >= -20 else "❌")

        params_str = "\n".join(f"  `{k}` : `{v}`" for k, v in r.best_params.items())

        top_str = ""
        for idx, res in enumerate(r.top_results[:5], 1):
            p_str    = " | ".join(f"{k}={v}" for k, v in res["params"].items())
            pi       = "📈" if res["pnl"] >= 0 else "📉"
            sortino  = res.get("sortino", "—")
            top_str += (
                f"\n{idx}\\. PF=`{res['pf']}` WR=`{res['wr']}%` "
                f"Sor=`{sortino}` "
                f"{pi}`{res['pnl']:+.0f}$` T=`{res['trades']}`"
                f"\n   _{p_str}_"
            )

        sep = "─" * 32
        return (
            f"🧬 *Optimisation — {r.pair} × {r.strategy}*\n{sep}\n"
            f"🔬 Méthode : `{method_labels.get(r.method, r.method)}`\n"
            f"🔢 Combinaisons évaluées : `{r.n_evaluated}`\n"
            f"{sep}\n"
            f"🏆 *Meilleurs paramètres :*\n{params_str}\n"
            f"{sep}\n"
            f"*Performances :*\n"
            f"{pf_icon} Profit Factor : `{r.best_pf}`\n"
            f"{wr_icon} Win Rate      : `{r.best_wr}%`\n"
            f"{pnl_icon} PnL           : `{r.best_pnl:+.2f}$`\n"
            f"📐 Sharpe       : `{r.best_sharpe}`\n"
            f"📉 Sortino      : `{getattr(r, 'best_sortino', '—')}`\n"
            f"{dd_icon} Max Drawdown  : `{r.best_dd}%`\n"
            f"{sep}\n"
            f"*Top 5 combinaisons :*{top_str}\n"
            f"{sep}\n"
            f"💡 _Utilisez `/strategy {r.strategy}` puis `/backtest` pour valider_\n"
            f"⚠️ _Résultats passés ≠ performances futures_"
        )
