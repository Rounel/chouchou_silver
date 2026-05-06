# Récap des fonctionnalités — Personnalisation, Dynamisation & Commandes

> Dernière mise à jour : 18 avril 2026

---

## 1. Personnalisation

### Configuration centrale (`config.py`)

| Paramètre | Valeur par défaut | Description |
|-----------|-------------------|-------------|
| `BROKER` | `"demo"` | Broker actif : `demo`, `mt5`, `binance`, `oanda` |
| `DEFAULT_RISK_PERCENT` | `0.04%` | Risque par trade |
| `MAX_RISK_PERCENT` | `2.0%` | Plafond absolu du risque |
| `MIN_RISK_REWARD` | `2.0` | RR minimum requis pour entrer |
| `MAX_CONSECUTIVE_LOSSES` | `3` | Arrêt auto après N pertes consécutives |
| `MAX_DAILY_DRAWDOWN_PCT` | `3.0%` | Drawdown journalier max |
| `MAX_TOTAL_DRAWDOWN_PCT` | `10.0%` | Drawdown total max |
| `ACTIVE_STRATEGY` | `"auto"` | Stratégie : `auto`, `smc`, `ict`, `supplydemand`, `priceaction`, … |

#### Anti-surtrading (`config.py`)

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `VOLUME_SPIKE_FILTER_ENABLED` | `True` | Active le filtre de spike de volume |
| `VOLUME_SPIKE_MIN_MULT` | `1.5` | Volume courant doit être ≥ N × moyenne 20 barres |
| `VOLUME_SPIKE_AVG_PERIOD` | `20` | Fenêtre de calcul de la moyenne de volume |
| `MIN_SIGNAL_CONFLUENCES` | `2` | Nombre minimum de confluences (0 en mode QUANT) |
| `VWAP_FILTER_ENABLED` | `True` | Buy > VWAP / Sell < VWAP |
| `KAMA_PERIOD` | `10` | Période du KAMA |
| `KAMA_FAST_SC` | `2` | Smoothing constant rapide du KAMA |
| `KAMA_SLOW_SC` | `30` | Smoothing constant lente du KAMA |
| `ICT_SWEEP_LOOKBACK` | `10` | Barres pour chercher un sweep préalable |
| `ICT_OTE_REQUIRES_SWEEP` | `True` | OTE conditionné à un sweep préalable |
| `SMC_OB_FRESH_ONLY` | `False` | `True` → ignore les Order Blocks déjà testés (liquidité épuisée) |
| `SMC_BOS_VOL_MULT` | `0.0` | `> 0` → volume spike minimum requis pour valider un BOS/CHOCH (ex: `2.0` = 2×) |

#### Panic Detection (`config.py`)

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `PANIC_MODE` | `"circuit_breaker"` | `circuit_breaker` \| `contrarian` \| `off` |
| `PANIC_RSI_THRESHOLD` | `22` | RSI < seuil → critère panique |
| `PANIC_VOL_MULT` | `2.5` | Volume ≥ N×avg → critère panique |
| `PANIC_SENTIMENT_THRESHOLD` | `-0.8` | Sentiment < seuil → critère panique |
| `PANIC_MIN_CRITERIA` | `2` | Nb de critères vrais pour déclencher la panique |
| `PANIC_CONTRARIAN_BARS` | `20` | Durée du mode contrarian (en barres) |

### Modes de trading

| Mode | Timeframes | Max trades | RR min |
|------|-----------|------------|--------|
| Scalping | M1 / M5 | 8 | 1.5 |
| Intraday | M15 / H1 | 4 | 2.0 |
| Swing | H4 / D1 | 2 | 3.0 |

#### Mode ALPHA (`config.py`)

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `ALPHA_MODE` | `False` | Active le mode micro-scalping sub-20s |
| `ALPHA_TARGET_USD` | `7.5` | Profit cible en $ par trade (TP calculé à partir du lot) |
| `ALPHA_MAX_DURATION_SEC` | `20` | Durée de vie max d'un trade — clôture forcée au-delà |
| `ALPHA_TRAILING_ATR_MULT` | `0.10` | Multiplicateur ATR pour le trailing en mode standard |
| `ALPHA_BREAKEVEN_ATR_MULT` | `0.05` | Seuil de profit (en ATR) pour passer en breakeven |
| `ALPHA_MAX_CONCURRENT` | `3` | Trades ALPHA simultanés max |
| `ALPHA_MAX_DAILY_DD_PCT` | `2.0` | DD journalier max avant suspension ALPHA |
| `ALPHA_MAX_CONSEC_LOSSES` | `4` | Pertes consécutives avant suspension ALPHA |
| `ALPHA_MAX_SPREAD_PCT` | `0.0004` | Spread max accepté (en % du prix) |
| `ALPHA_LOOP_INTERVAL` | `1` | Fréquence de boucle en secondes (1s vs 3s normal) |
| `ALPHA_VOLATILE_PAIRS` | `{"XAUUSD","XAGUSD","GBPNZD","BTCUSD"}` | Paires à SL élargi ATR |
| `ALPHA_VOLATILE_SL_ATR_MULT` | `1.5` | SL = ATR × 1.5 pour les paires volatiles |
| `ALPHA_VOLATILE_BE_ATR_MULT` | `0.20` | Seuil breakeven (ATR) pour paires volatiles |
| `ALPHA_TRAIL_PHASE_1_PCT` | `0.40` | Seuil de phase 1 du trail progressif (0–40% de la durée max) |
| `ALPHA_TRAIL_PHASE_2_PCT` | `0.75` | Seuil de phase 2 du trail progressif (40–75% de la durée max) |
| `ALPHA_TRAIL_EARLY_MULT` | `0.80` | ATR mult trail phase Early (large, marché respire) |
| `ALPHA_TRAIL_MID_MULT` | `0.35` | ATR mult trail phase Mid (resserrement progressif) |
| `ALPHA_TRAIL_LATE_MULT` | `0.12` | ATR mult trail phase Late (capture max du profit) |

#### Preset Crypto-Flow (`crypto_flow`)

Route chaque crypto vers sa stratégie optimale, ignore le Session Router (marchés 24/7) :

| Paire | Stratégie primaire | Fallback |
|-------|--------------------|---------|
| BTCUSD, ETHUSD | `smc` | `rocmomentum` |
| SOLUSD, AVAXUSD | `rocmomentum` | `alwaysin` |
| DOGEUSD | `rocmomentum` (×1.5 sentiment) | `rsimomentum` |
| ADAUSD, DOTUSD, MATICUSD | `hft` (market_making) | `meanreversion` |

`CRYPTO_FLOW_MM_ATR_MAX = 0.55` — si ATR% > seuil, ADA/DOT/MATIC dégradent vers `meanreversion`.

#### Preset Omega (`omega`)

Fusion ICT × SMC centrée sur les relais de liquidité institutionnelle :

| Paramètre | Valeur Omega | Rôle |
|-----------|-------------|------|
| `SMC_OB_FRESH_ONLY` | `True` | Seuls les Order Blocks non encore testés sont valides |
| `SMC_BOS_VOL_MULT` | `2.0` | BOS/CHOCH exige un volume spike ≥ 2× la moyenne |
| `ICT_OTE_REQUIRES_SWEEP` | `True` | Entrée OTE (Fibonacci 62-79%) conditionnée à un sweep préalable |
| `TIMING_KILL_ZONE_ENABLED` | `True` | Kill Zones ICT actives (Londres 07-10h / New York 13-16h UTC) |
| `REJECTION_RECYCLER_ENABLED` | `True` | Si PoP < 0.30 → signal inversé pour trader le stop hunt (`SIGNAL_INVERT_IA`) |
| `REJECTION_RECYCLER_POP_MAX` | `0.30` | Seuil de PoP sous lequel le Recycler s'active |
| `LIVERMORE_ENABLED` | `True` | Scaling progressif 33% / 33% / 34% |
| `CPO_ENABLED` | `True` | TP adaptatif prédit par GradientBoosting |
| `DEFAULT_RISK_PERCENT` | `1.0` | Risque de base : 1% du capital |
| `MAX_RISK_PERCENT` | `2.0` | Plafond 2% sur setups haute confluence |
| `MEASURED_MOVE_ENABLED` | `True` | TP institutionnel via projection AB=CD (Fibonacci) |
| `MIN_RISK_REWARD` | `2.0` | RR minimum exigé |

Activation : `/preset omega` (Discord) ou `sendCommand({ action: "apply_preset", params: { preset: "omega" } })` (API).

### Actifs configurables (`ASSET_CONFIG`)
Chaque actif a ses propres paramètres : `pip_size`, `contract_size`, `min_lot`, `fixed_lot` (override optionnel).

---

## 2. Dynamisation (logique adaptative temps réel)

### Sélection automatique de stratégie (`strategy_engine.py`)
En mode `auto`, la stratégie s'adapte au régime de marché :
- Marché en range → **Supply & Demand**
- Momentum fort → **SMC**
- Sinon → **Price Action**

### Analyse de marché dynamique (`market_analysis.py`)
- **Tendance** : croisement EMA 50/200 + higher highs / lower lows
- **Volatilité** : ATR > 0.8% → volatile | distance EMA < 0.1% → ranging
- **Momentum** : RSI > 60 en bullish → "strong" | < 40 → "weak"
- **Biais directionnel** : long/short calculé dynamiquement à chaque barre
- **MACD** : confirmation momentum (histogramme + ligne signal)
- **HMA** : Hull Moving Average rapide pour scalping sans lag
- **KAMA** : Kaufman Adaptive Moving Average — réduit le bruit en M1
- **VWAP** : Volume Weighted Average Price — référence institutionnelle intraday

### Anti-surtrading — 3 gates universels (`strategy_engine.py`)
Appliqués dans `_normalize()` avant toute validation finale (désactivés en `QUANT_MODE`) :

1. **Volume Spike Gate** : volume courant ≥ `VOLUME_SPIKE_MIN_MULT` × moyenne `VOLUME_SPIKE_AVG_PERIOD` barres
2. **VWAP Filter** : Buy → prix > VWAP ; Sell → prix < VWAP
3. **Confluences minimum** : le signal doit avoir ≥ `MIN_SIGNAL_CONFLUENCES` confluences

### ICT — Sweep→OTE séquentiel (`ict_strategy.py`)
Quand `ICT_OTE_REQUIRES_SWEEP = True`, une entrée OTE est conditionnée à un sweep de liquidité préalable détecté dans les `ICT_SWEEP_LOOKBACK` dernières barres :
- Sweep haussier préalable → OTE long autorisé
- Sweep baissier préalable → OTE short autorisé

### SMC — Order Blocks & BOS institutionnel (`smc_strategy.py`)

**`SMC_OB_FRESH_ONLY`** — quand `True`, `find_order_blocks()` marque chaque OB comme `tested=True` si le prix est revenu dans sa zone [low, high] après sa formation. Seuls les OBs `tested=False` sont conservés dans `generate_signal()`. Évite d'entrer sur un bloc dont la liquidité est déjà épuisée.

**`SMC_BOS_VOL_MULT`** — si > 0, `generate_signal()` invalide le BOS/CHOCH quand le volume de la bougie de cassure est inférieur à `SMC_BOS_VOL_MULT × moyenne(20 barres)`. Valeur Omega : `2.0` (volume spike ≥ 2× requis pour confirmer la structure).

**`SIGNAL_INVERT_IA`** — implémenté via `REJECTION_RECYCLER_ENABLED=True` + `REJECTION_RECYCLER_POP_MAX=0.30` : si le meta-labeler retourne un PoP < 0.30 (signal faible → probable stop hunt retail), le signal est **inversé** pour capter le mouvement institutionnel dans l'autre direction.

### Détection de panique (`panic_detector.py`)
Critères évalués à chaque barre (≥ `PANIC_MIN_CRITERIA` vrais = panique) :
- RSI < `PANIC_RSI_THRESHOLD`
- Volume ≥ `PANIC_VOL_MULT` × moyenne
- Sentiment < `PANIC_SENTIMENT_THRESHOLD`

Deux modes de réaction :
- **circuit_breaker** : `bot.running = False` + alerte Discord `/panic off` pour réactiver
- **contrarian** : `SIGNAL_INVERT = True` pendant `PANIC_CONTRARIAN_BARS` barres, puis reset auto

### Métriques quantitatives (`performance_tracker.py`)
Trois nouvelles métriques calculées automatiquement :

| Métrique | Formule | Interprétation |
|----------|---------|----------------|
| **IC** (Information Coefficient) | Corrélation Spearman (direction prédite, signe PnL) | > 0.05 ✅ — signaux alignés avec les résultats |
| **IR** (Information Ratio) | `mean(PnL) / std(PnL) × √252` | > 0.5 ✅ — rendement ajusté risque annualisé |
| **VaR 95%** | `\|E(R) − 1.645 × σ(R)\|` | Perte max probable à 95% de confiance |

### Filtrage des signaux
- Rejet des signaux SELL en tendance haussière forte (et inversement)
- Validation par confluence de plusieurs indicateurs techniques
- Volume spike : signal ignoré si volume insuffisant (liquidité trop faible)
- VWAP : signal rejeté si le prix est du mauvais côté du VWAP institutionnel

### Taille de position adaptative (`risk_management.py`)
```
lot = (balance × risk_pct) / (pip_distance × pip_value)
```
La taille s'ajuste automatiquement au solde et à la distance du SL.

### Monitoring des trades en temps réel (`bot.py`)
Deux boucles parallèles :
- **Boucle principale** (par intervalle de timeframe) : analyse + signaux d'entrée + détection panique
- **`_monitor_trades_loop`** (toutes les 15 secondes) : vérification SL/TP + exécution du Time-TP

### Reset journalier automatique
Chaque jour à minuit UTC : reset des compteurs `daily_trades`, `daily_pnl`, pertes consécutives. Le peak balance est tracké pour le calcul du drawdown total.

---

## 3. Commandes Discord (55 commandes)

### Contrôle du bot

| Commande | Description |
|----------|-------------|
| `/start [preset] [mode] [strategie] [risk] [timeframe] [paire] [invert] [drawdown_j] [drawdown_t] [regime] [seasonal] [brooks] [streakstop] [timing] [ml] [quant] [cpo] [panic] [cascade] [trailing] [measuredmove] [livermore]` | Démarre le bot (21 paramètres optionnels avec autocomplétion — le preset est appliqué en premier) |
| `/stop` | Arrête le trading (garde les positions ouvertes) |
| `/resume` | Réactive après un arrêt automatique (reset panic inclus) |
| `/resetdd` | Reset manuel des compteurs drawdown journalier et total |
| `/status` | État complet (pair, mode, stratégie, solde, stats) |
| `/dashboard` | Vue rapide avec stats live |
| `/schedule [on\|off\|add\|remove\|reset\|clear\|status]` | Planification automatique du bot |
| `/invert [on\|off\|status]` | Mode contrarian (inverse BUY↔SELL et SL↔TP) |
| `/preset [nom\|list]` | Applique un preset ou liste les disponibles (`list`) : `scalping_quant`, `hft_sniper`, `stalking_mtf`, `swing_institutional`, `range_mean_reversion`, `crypto_flow`, `alpha_mode`, `trado_velocity`, `omega` |

### Compte & Performance

| Commande | Description |
|----------|-------------|
| `/balance` | Solde actuel du compte |
| `/profit` | PnL journalier |
| `/stats` | Stats globales (win rate, profit factor, max DD, expectancy, Sharpe, PSR) |
| `/perf` | **Métriques quant : IC, IR, VaR 95%** |
| `/weekly` | Résumé des 7 derniers jours |
| `/trades` | Liste des trades ouverts |
| `/modifytrade [id] [sl] [tp]` | Modifier SL/TP d'un trade actif via le broker |

### Configuration live

| Commande | Description |
|----------|-------------|
| `/risk [%]` | Modifier le risque par trade en temps réel (0.1 – 2.0%) |
| `/mode scalping\|intraday\|swing` | Changer le mode de trading |
| `/pair [add\|remove] [SYMBOL]` | Gérer les paires actives |
| `/pairs` | Voir toutes les paires actives |
| `/timeframe M1\|M5\|M15\|H1\|H4\|D1` | Forcer un timeframe |
| `/strategy [nom]` | Changer la stratégie active |
| `/stratblock [status\|disable\|enable] [strategie]` | Bloquer/débloquer une stratégie dans les fallbacks auto |
| `/lot [set\|off\|status] [valeur]` | Lot fixe manuel |
| `/quant [sl\|tp\|status] [%]` | SL cap / TP cible du mode quantitatif |
| `/timing [on\|off\|killzone\|rsi50\|mtf\|status]` | Filtre temporel (Kill Zones, RSI 50 gate, MTF) |
| `/streakstop [on\|off\|set\|reset\|status] [seuil]` | Arrêt auto après N pertes consécutives |
| `/drawdown [journalier:X\|on\|off] [total:X\|on\|off]` | Limites drawdown journalier/total |
| `/sltp [sl:X\|off] [tp:X\|off]` | Override SL/TP en % du prix d'entrée (off = auto) |
| `/timetp [etat] [action_tp] [secondes] [retrace] [tp_cible]` | Réduction auto du TP par le temps |
| `/timesl [etat] [action_sl] [secondes] [advance] [sl_cible]` | Réduction auto du SL par le temps |
| `/dynamictp [on\|off\|set\|status] [timeframe] [delai]` | TP dynamique progressif par tiers selon profondeur de drawdown |
| `/trailing [on\|off\|status] [min_profit] [atr_mult]` | Trailing Stop ATR-based avec seuil de breakeven |
| `/cascade [on\|off\|status] [depth] [recycler] [trap] [willtell]` | Cascade fallback + Perpetual Recycler + Rejection Trap + Will-Tell |
| `/livermore [on\|off\|status] [t2_atr] [t3_atr]` | Paramètres du scaling-in Livermore 3 tranches |
| `/session [on\|off\|status] [nexus]` | Session Router — routage stratégie par session UTC + Nexus Matrix pair-spécifique |
| `/panic [status\|off\|mode_circuit_breaker\|mode_contrarian\|mode_off]` | **Circuit breaker / contrarian sur panique** |

#### Détail `/panic`

| Action | Effet |
|--------|-------|
| `status` | Affiche mode, état, seuils, barres contrarian restantes |
| `off` | Reset panic + réactive le bot (`resume_panic()`) |
| `mode_circuit_breaker` | Bascule en mode arrêt automatique à la prochaine panique |
| `mode_contrarian` | Bascule en mode inversion de signal à la prochaine panique |
| `mode_off` | Désactive entièrement la détection de panique |

#### Détail `/timetp`

| Paramètre | Options | Description |
|-----------|---------|-------------|
| `etat` | `on` / `off` | Activer / désactiver |
| `action_tp` | `reduce_to_price` / `halve` / `reduce_to_pct` / `close` | Action à déclencher |
| `secondes` | 10 – 86400 | Délai avant déclenchement (en secondes) |
| `retrace` | `X` ou `off` | Déclencher seulement si le prix a reculé de X% depuis le TP |
| `tp_cible` | float | Cible en % de la distance entry→TP (pour `reduce_to_pct`) |

### News & Info

| Commande | Description |
|----------|-------------|
| `/news [on\|off\|show]` | Calendrier économique / active-désactive le filtre |
| `/help` | Référence complète des 55 commandes (paginée par catégorie) |

### Analyse & Backtesting

| Commande | Description |
|----------|-------------|
| `/volatility [SYMBOL]` | Régime HV + GARCH + straddle ATM |
| `/greeks [SYMBOL]` | Greeks Black-Scholes ATM (Delta, Gamma, Vega, Theta) |
| `/regime [pair]` | Régime de marché actuel (trending / ranging / volatile) |
| `/backtest [paire] [strat] [barres]` | Backtest sur données historiques |
| `/backtestall [barres]` | Backtest global toutes paires × toutes stratégies |
| `/walkforward [paire] [strat] [splits]` | Walk-forward rolling windows |
| `/optimize [paire] [strat] [méthode]` | Optimisation paramètres (random / grid / ga) |
| `/rapport` | Rapport de session : win rate, PnL, breakdown par stratégie |

### Stratégies avancées

| Commande | Description |
|----------|-------------|
| `/brooks [status\|on\|off\|always_in\|h2l2\|signal_bar\|spike\|gap\|measured_move]` | Filtres Al Brooks PA — Always-In direction, H2/L2 counting, signal bar, spike detection, micro-gap (toggle individuel par filtre) |
| `/stalking [status\|on\|off\|killzone\|htf_layers\|fib_ext\|rr_min\|nr_period]` | Stratégie Stalking Ultime H1→M1 — NR7+Brooks, filtre institutionnel 5 couches, sniper RR 1:5+ |
| `/measuredmove [status\|toggle\|fib_ext\|fib_strict\|round\|rr_min]` | Moteur TP par symétrie AB=CD — override TP si le pattern détecté offre un meilleur RR |
| `/emaslope [status\|toggle\|threshold\|lookback]` | Filtre pente EMA — bloque HL2/AlwaysIn si EMA quasi-horizontale (cycle 0.010%→0.015%→0.025%) |
| `/hft [status\|on\|off\|mode\|spread\|reset\|slippage\|ha\|rsi50\|volume]` | HFT Micro-Scalping — 3 modes : momentum_ignition / market_making / statarb |

### IA Corrective

| Commande | Description |
|----------|-------------|
| `/ml [status\|retrain\|on\|off]` | Meta-Labeler PoP (Probabilité de Profit) |
| `/cpo [status\|retrain\|on\|off]` | CPO — TP dynamique prédit par ML (requiert 50+ trades) |
| `/seasonal [status\|report\|on\|off\|hardblock_on\|hardblock_off] [pair]` | Filtre saisonnier Gold (Strauss / Larry Williams) |

---

## 4. Interface interactive (boutons)

Via `/start`, 5 boutons rapides avec réponses éphémères :
- 📊 Dashboard
- ⚖️ Balance
- 📈 Stats
- 📰 News
- ⏹ Stop

---

## 5. Canaux de notification Discord

| Canal             | Contenu |
|-------------------|---------|
| **About > v2**    | Résumés journaliers, alertes, annonces, alertes panic |
| **Scalping > v2** | Notifications de trades, rejections, actions Time-TP |

---

## 6. Journalisation & Performance

| Fichier | Contenu |
|---------|---------|
| `bot.log` | Log complet des décisions et événements |
| `trades_journal.csv` | Historique des trades clôturés (entry, exit, PnL) |
| `performance_stats.json` | Métriques live : win rate, profit factor, drawdown max, expectancy |
| `ml_metalabel_model.pkl` | Modèle MetaLabeler PoP persisté (auto-généré) |
| `cpo_model.pkl` | Modèle CPO de prédiction TP dynamique (auto-généré après 50+ trades) |
| `rapport_journal.md` | Dernier rapport de session généré par `/rapport` |

**Métriques calculées automatiquement :**
- Win rate, Profit Factor, Drawdown max, Expectancy
- Sharpe annualisé, PSR (Probabilistic Sharpe Ratio)
- **IC** (Information Coefficient), **IR** (Information Ratio), **VaR 95%**
- Séquences consécutives de gains/pertes
