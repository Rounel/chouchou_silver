# TRADO — Bot de Trading Algorithmique

Bot de trading professionnel piloté via Discord. Il analyse le marché en temps réel sur 20 paires, sélectionne automatiquement la meilleure stratégie selon les conditions de marché, filtre les signaux par sentiment NLP multicouche et par 3 gates anti-surtrading institutionnels, détecte les paniques de marché, et exécute des trades avec une gestion du risque adaptée à chaque famille de stratégie.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                       DISCORD (interface)                       │
└────────────────────────────┬────────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────────┐
│                     bot.py (contrôleur)                         │
│  Boucle multi-paires · Panic Detection · Reset journalier       │
└───┬──────────────┬──────────────┬──────────────┬───────────────┘
    │              │              │              │
    ▼              ▼              ▼              ▼
strategy_engine  risk_mgmt   trade_executor  performance
    │                                           │
    ├── 17 stratégies                           ├── IC / IR / VaR 95%
    ├── market_analysis (EMA, RSI, ATR,         └── Sharpe / PSR
    │   MACD, HMA, KAMA, VWAP, régime)
    ├── options_model   (GARCH, Black-Scholes)
    ├── panic_detector  (circuit_breaker | contrarian)
    ├── stalking_strategy (H1→M1 Sniper, NR7+Brooks)
    ├── hft_strategy    (Micro-Scalping, 3 modes NumPy)
    ├── measured_move   (AB=CD TP Engine)
    ├── cpo.py          (CPO — TP dynamique ML)
    ├── gold_seasonality (Strauss / Larry Williams)
    ├── presets.py      (8 presets de configuration)
    ├── analyse_journal (rapports /rapport)
    └── sentiment (FinBERT → Grok → ML → VADER → TextBlob → Keywords)
         └── news_scraper (ForexFactory JSON · Grok X · NewsAPI)
```

---

## Fonctionnalités

### Optimisation & IA Corrective

| Module | Description |
|--------|-------------|
| `optimizer.py` | Grid Search, Random Search, Algorithme Génétique sur les paramètres des stratégies |
| `meta_labeling.py` | Filtre PoP : Random Forest secondaire qui prédit la probabilité de succès de chaque signal |

### Anti-surtrading — 3 gates universels

Appliqués à tous les signaux dans `strategy_engine._normalize()` (désactivés en `QUANT_MODE`) :

| Gate | Règle |
|------|-------|
| **Volume Spike** | Volume courant ≥ `VOLUME_SPIKE_MIN_MULT` (1.5×) × moyenne 20 barres |
| **VWAP** | Buy → prix > VWAP ; Sell → prix < VWAP |
| **Confluences min.** | Le signal doit avoir ≥ `MIN_SIGNAL_CONFLUENCES` (2) confluences |

### Détection de panique (`panic_detector.py`)

Évalue 3 critères à chaque barre. Si ≥ `PANIC_MIN_CRITERIA` (2) sont vrais → panique déclenchée :
- RSI < `PANIC_RSI_THRESHOLD` (22)
- Volume ≥ `PANIC_VOL_MULT` (2.5×) moyenne
- Sentiment < `PANIC_SENTIMENT_THRESHOLD` (-0.8)

Deux modes de réaction configurables via `/panic` :

| Mode | Comportement |
|------|--------------|
| `circuit_breaker` | Arrêt immédiat du bot + alerte Discord — `/panic off` pour réactiver |
| `contrarian` | `SIGNAL_INVERT = True` pendant `PANIC_CONTRARIAN_BARS` (20) barres, puis reset automatique |
| `off` | Détection désactivée |

### ICT — Sweep→OTE séquentiel

Quand `ICT_OTE_REQUIRES_SWEEP = True`, une entrée OTE est conditionnée à un sweep de liquidité préalable sur les `ICT_SWEEP_LOOKBACK` (10) dernières barres :
- Sweep haussier détecté → OTE long autorisé + confluence ajoutée
- Sweep baissier détecté → OTE short autorisé + confluence ajoutée

### Indicateurs adaptatifs (`market_analysis.py`)

| Indicateur | Rôle |
|------------|------|
| EMA 50/200 | Tendance structurelle |
| RSI | Momentum + zones extrêmes |
| ATR | Volatilité pour sizing et filtres |
| MACD (12/26/9) | Confirmation momentum |
| HMA | Hull MA scalping sans lag |
| **KAMA** | Kaufman Adaptive MA — réduit le bruit sur M1 |
| **VWAP** | Référence institutionnelle intraday |

### Métriques quantitatives (`performance_tracker.py`)

| Métrique | Formule | Seuil ✅ |
|----------|---------|----------|
| **IC** | Corrélation Spearman (direction→signe PnL) | > 0.05 |
| **IR** | `mean(PnL) / std(PnL) × √252` | > 0.5 |
| **VaR 95%** | `\|E(R) − 1.645 × σ(R)\|` en $ | — |
| Sharpe | Annualisé trade-par-trade | > 1.0 |
| PSR | P(Sharpe_réel > 1.0) | > 95% |

Accessibles via `/perf` Discord.

### Stratégies (17)

| Famille | Stratégie | Description |
|---------|-----------|-------------|
| **Techniques** | `smc` | Smart Money Concepts : BOS/CHOCH, Order Blocks, FVG, Liquidity Sweeps |
| | `ict` | Inner Circle Trader : OTE Fib 0.62–0.79, Kill Zones, Judas Swing, **Sweep préalable** |
| | `supplydemand` | Zones DBR/RBD fraîches, confluence ATR |
| | `priceaction` | Pin Bar, Engulfing, Hammer, breakout avec retest |
| | `abcd` | Pattern harmonique ABCD, retracements Fibonacci 38.2%–78.6% |
| **Quantitatives** | `momentum` | SMA Crossover (ALMA ou SMA classique), EMA50/200 |
| | `meanreversion` | Bollinger Bands 2σ, retour à la moyenne |
| | `rsimomentum` | RSI divergences, sorties de zones extrêmes |
| | `rocmomentum` | Rate of Change multi-fenêtres + percentile (5/10/20 barres) |
| | `gap` | Gap ATR : mode comblement (fill) ou continuation |
| **Avancées** | `volatility` | GARCH(1,1) + Black-Scholes + Grecs Delta/Gamma, trailing stop dynamique |
| | `pairs` | Arbitrage statistique : cointégration Engle-Granger, Z-Score |
| | `nr7` | Narrow Range 7 (Toby Crabel) : compression → expansion imminente |
| | `virginpoc` | Virgin POC : zones institutionnelles de volume vierges (Market Profile) |
| | `hl2` | H2/L2 Brooks : deuxième signal de pullback en tendance |
| | `alwaysin` | Always-In Spike : impulsion institutionnelle M1/M5 |
| | `stalking` | **Stalking Ultime** : sniper H1→M1, filtre 5 couches, NR7+Brooks, RR 1:5+ |
| | `trap` | Bull/Bear Trap : contre-tendance sur faux breakout |
| **HFT** | `hft` | **Micro-Scalping HFT** : 3 modes NumPy — Momentum Ignition / Market Making / StatArb |
| | `auto` | Sélection automatique selon régime de marché + vol GARCH |

### Sélection automatique (`auto`)

```
Vol Spike                               → volatility (signal contrarian)
High vol + expansion + backwardation    → volatility (breakout momentum)
Low vol + contraction                   → nr7 (expansion imminente)
Ranging calme                           → meanreversion (Bollinger)
Ranging volatile                        → rsimomentum
Scalping + trending + fort + H1 data    → stalking (H1→M1 sniper)
Scalping + trending + fort              → alwaysin (spike M1)
Scalping + trending + faible            → rocmomentum
Intraday + trending + fort              → alwaysin
Intraday + trending + faible            → hl2 (pullback H2/L2)
Swing + trending + fort (métaux)        → momentum
Swing + trending + fort                 → smc
Volatile + fort                         → smc / ict
Cas général                             → priceaction / trap
```

### HFT Micro-Scalping (`hft`)

Trois modes sélectionnables via `/hft mode` :

| Mode | Concept | Signal |
|------|---------|--------|
| `momentum_ignition` | Micro-impulsion institutionnelle | HA 3× + RSI50 Gate + Volume spike + Velocity |
| `market_making` | Capture du spread en basse volatilité | Range étroit + Déviation vs mid-range |
| `statarb` | Retour à la moyenne court terme | Z-Score > 1.8σ sur les 20 derniers closes |

**Kill switches automatiques** : DD journalier `>1%` ou `≥5` pertes consécutives → HFT suspendu. `/hft reset` pour réactiver.

**Slippage modeling** : chaque signal intègre le coût estimé (spread × factor) pour vérifier la rentabilité avant d'entrer.

### Sentiment multicouche (5 couches)

| Couche | Moteur | Poids |
|--------|--------|-------|
| 1 | FinBERT (TF → PyTorch) ou Grok xAI | 45% |
| 2 | ML — RandomForest + TF-IDF | 25% |
| 3 | VADER (NLTK) | 15% |
| 4 | TextBlob | 10% |
| 5 | Keywords financiers | 5% |

- Pondération temporelle exponentielle (demi-vie 6h configurable)
- Modificateur de confiance : signal aligné ×1.25, opposé ×0.45
- Détection de biais (confirmation bias, recency bias)

### Sources d'actualités

| Source | Type | Notes |
|--------|------|-------|
| ForexFactory JSON | Calendrier économique | Via miroir `faireconomy.media` — pas de blocage |
| Grok xAI | Posts X/Twitter live | Accès natif sans API Twitter payante |
| NewsAPI | Titres financiers | Clé API optionnelle |

### Gestion du risque — Sizing adaptatif

| Famille | Méthode | Règle |
|---------|---------|-------|
| SMC / ICT / SD / PA / ABCD | **Livermore Scaling In** | 3 tranches 33%/33%/34% — entrée progressive sur confirmation |
| Momentum / ROC / RSI / Gap | **ATR-based SL** | Pip-distance = ATR × 2.0 pour calculer le lot |
| Mean Reversion | **Fraction fixe** | Plafond 5% du capital par trade |
| Volatility / Options | **Capital dédié** | Plafond 3% du capital |
| Pairs Trading | **Hedge Ratio** | Jambes équilibrées par le coefficient de corrélation |

### Risque par classe d'actif

| Classe | Paires | Risque / trade |
|--------|--------|---------------|
| Forex Majeures | EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD, NZDUSD, USDCAD | 1.5% |
| Forex Croisées | EURJPY, EURGBP, GBPJPY, EURCAD, AUDCAD | 1.5% |
| Matières premières | XAUUSD, XAGUSD | 1.5% |
| Énergie | USOIL, UKOIL | 1.5% |
| Indices | US30, US500, NAS100 | 1.0% (valeur du point élevée) |
| Crypto | BTCUSD, ETHUSD, SOLUSD, DOGEUSD, DOTUSD, ADAUSD, AVAXUSD, MATICUSD | 2.0% (volatilité historique) |

### Mode ALPHA (micro-scalping sub-20s)

Objectif : capturer 5–10 $ de profit net par trade en moins de 20 secondes.

- **TP absolu** : calculé en $ (`ALPHA_TARGET_USD`) converti en distance prix selon le lot
- **SL élargi pour paires volatiles** : XAUUSD / XAGUSD / GBPNZD / BTCUSD → SL = ATR × 1.5 + recalcul du lot
- **Trailing progressif 3 phases** : Early 0.80×ATR (0–40% du temps) → Mid 0.35×ATR (40–75%) → Late 0.12×ATR (75–100%)
- **Expiration forcée** : tout trade ouvert depuis `ALPHA_MAX_DURATION_SEC` secondes est clôturé immédiatement
- **Boucle 1s** : le monitor tourne toutes les secondes (vs 3s en mode normal)

### Preset Crypto-Flow (8 paires 24/7)

Route chaque crypto vers sa stratégie optimale, sans Session Router :

| Paires | Stratégie | Fallback |
|--------|-----------|---------|
| BTCUSD, ETHUSD | SMC | rocmomentum |
| SOLUSD, AVAXUSD | rocmomentum (percentile) | alwaysin |
| DOGEUSD | rocmomentum + sentiment ×1.5 | rsimomentum |
| ADAUSD, DOTUSD, MATICUSD | HFT market_making | meanreversion (si ATR > 0.55%) |

Bias H1 TrendValidatorHTF requis (≥ 3 layers sur 5) avant toute entrée.

### Circuit breakers

- **Drawdown total > 10%** → bot arrêté automatiquement
- **N pertes consécutives** → bot arrêté (configurable via `/streakstop`)
- **Drawdown journalier > 3%** → pause jusqu'à minuit
- **Panique marché** → circuit breaker (arrêt) ou contrarian (inversion) selon `PANIC_MODE`
- `/resume` ou `/panic off` pour réactiver manuellement

---

## Installation

### 1. Prérequis

- Python 3.10+
- Bot Discord créé via le [Discord Developer Portal](https://discord.com/developers/applications)
- MetaTrader 5 installé si `BROKER=mt5` (Windows uniquement)

### 2. Environnement virtuel

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # Linux/Mac
```

### 3. Dépendances

```bash
pip install -r requirements.txt
```

Post-install NLTK (données VADER) :
```bash
python -c "import nltk; nltk.download('vader_lexicon')"
```

Pour MetaTrader 5 (Windows uniquement) :
```bash
pip install MetaTrader5
```

Pour FinBERT (optionnel — couche AI locale) :
```bash
pip install transformers torch        # Backend PyTorch
# pip install transformers tensorflow # Backend TensorFlow (alternatif)
```

### 4. Configuration `.env`

```env
# ── Discord ───────────────────────────────────
DISCORD_TOKEN=ton_token_discord
DISCORD_GUILD_ID=ton_guild_id
DISCORD_CHANNEL_ABOUT=id_canal_about
DISCORD_CHANNEL_SCALPING=id_canal_scalping

# ── Broker : "demo" | "mt5" | "binance" | "oanda" ──
BROKER=demo

# MetaTrader 5
MT5_LOGIN=123456789
MT5_PASSWORD=ton_mot_de_passe
MT5_SERVER=NomDuServeur-Demo

# Binance
BINANCE_API_KEY=
BINANCE_API_SECRET=

# OANDA
OANDA_API_KEY=
OANDA_ACCOUNT_ID=

# ── Intelligence & News ───────────────────────
GROK_API_KEY=xai-...           # xAI console.x.ai (LLM + X/Twitter)
GROK_MODEL=grok-3-mini
NEWS_API_KEY=                  # NewsAPI (optionnel)
SENTIMENT_HALF_LIFE_HOURS=6    # Demi-vie pondération temporelle
```

### 5. Lancement

```bash
python bot.py
```

> **MT5** : Active l'Algo Trading avant de lancer.
> Menu **Outils → Options → Expert Advisors → Autoriser le trading automatisé**.

---

## Commandes Discord (55 commandes)

### Contrôle

| Commande | Description |
|----------|-------------|
| `/start [preset] [mode] [strategie] [risk] [timeframe] [paire] [invert] [drawdown_j] [drawdown_t] [regime] [seasonal] [brooks] [streakstop] [timing] [ml] [quant] [cpo] [panic] [cascade] [trailing] [measuredmove] [livermore]` | Démarrer le bot (21 paramètres optionnels — preset appliqué en premier) |
| `/stop` | Arrêter le bot (positions conservées) |
| `/resume` | Réactiver après arrêt automatique (reset panic inclus) |
| `/resetdd` | Reset manuel des compteurs drawdown journalier/total |
| `/status` | État complet (stratégie, mode, circuit breakers) |
| `/dashboard` | Vue d'ensemble (balance, PnL, news, sentiment) |
| `/schedule [on\|off\|add\|remove\|reset\|clear\|status]` | Planification automatique |
| `/invert [on\|off\|status]` | Mode contrarian (inverse BUY↔SELL) |
| `/preset [nom\|list]` | Appliquer un preset ou lister les disponibles : `scalping_quant`, `hft_sniper`, `stalking_mtf`, `swing_institutional`, `range_mean_reversion`, `crypto_flow`, `alpha_mode`, `trado_velocity` |

### Compte & Performance

| Commande | Description |
|----------|-------------|
| `/balance` | Solde actuel |
| `/profit` | Résumé journalier |
| `/stats` | Statistiques globales (win rate, PF, Sharpe, PSR, DD) |
| `/perf` | Métriques quant : IC, IR, VaR 95% |
| `/weekly` | Résumé hebdomadaire |
| `/trades` | Positions ouvertes |
| `/modifytrade [id] [sl] [tp]` | Modifier SL/TP d'un trade actif |

### Configuration

| Commande | Description |
|----------|-------------|
| `/mode scalping\|intraday\|swing` | Mode de trading |
| `/risk [%]` | Risque par trade (0.1 – 2.0%) |
| `/lot [set\|off\|status] [valeur]` | Lot fixe manuel |
| `/timeframe M1\|M5\|…\|D1` | Timeframe |
| `/pair [add\|remove] [SYMBOL]` | Gérer les paires actives |
| `/pairs` | Voir toutes les paires actives |
| `/news [show\|on\|off]` | Filtre actualités économiques |
| `/strategy [nom]` | Changer la stratégie active |
| `/stratblock [status\|disable\|enable] [strategie]` | Bloquer/débloquer une stratégie dans les fallbacks |
| `/quant [sl\|tp\|status] [%]` | SL cap / TP cible mode quantitatif |
| `/timing [on\|off\|killzone\|rsi50\|mtf\|status]` | Filtre temporel (Kill Zones, MTF) |
| `/streakstop [on\|off\|set\|reset\|status] [seuil]` | Arrêt auto après N pertes consécutives |
| `/drawdown [journalier:X\|on\|off] [total:X\|on\|off]` | Limites drawdown |
| `/sltp [sl:X\|off] [tp:X\|off]` | Override SL/TP en % du prix d'entrée |
| `/timetp [etat] [action_tp] [secondes] [retrace] [tp_cible]` | Réduction auto du TP par le temps |
| `/timesl [etat] [action_sl] [secondes] [advance] [sl_cible]` | Réduction auto du SL par le temps |
| `/dynamictp [on\|off\|set\|status] [timeframe] [delai]` | TP dynamique progressif par tiers selon profondeur drawdown |
| `/trailing [on\|off\|status] [min_profit] [atr_mult]` | Trailing Stop ATR-based avec seuil breakeven |
| `/cascade [on\|off\|status] [depth] [recycler] [trap] [willtell]` | Cascade fallback, Perpetual Recycler, Rejection Trap, Will-Tell |
| `/livermore [on\|off\|status] [t2_atr] [t3_atr]` | Paramètres du scaling-in Livermore (3 tranches) |
| `/session [on\|off\|status] [nexus]` | Session Router — sélection stratégie par heure UTC + Nexus Matrix |
| `/panic [status\|off\|mode_*]` | Circuit breaker / contrarian sur panique |

### Stratégies

| Commande | Description |
|----------|-------------|
| `/strategy [nom]` | `smc`, `ict`, `supplydemand`, `priceaction`, `momentum`, `meanreversion`, `rsimomentum`, `rocmomentum`, `volatility`, `abcd`, `gap`, `trap`, `nr7`, `virginpoc`, `hl2`, `alwaysin`, `stalking`, `hft`, `pairs`, `auto` |
| `/brooks [status\|on\|off\|always_in\|h2l2\|signal_bar\|spike\|gap\|measured_move]` | Filtres Al Brooks PA (toggle individuel par filtre) |
| `/stalking [status\|on\|off\|killzone\|htf_layers\|fib_ext\|rr_min\|nr_period]` | Stratégie Stalking Ultime H1→M1 |
| `/measuredmove [status\|toggle\|fib_ext\|fib_strict\|round\|rr_min]` | Moteur de TP par symétrie AB=CD |
| `/emaslope [status\|toggle\|threshold\|lookback]` | Filtre pente EMA (HL2/AlwaysIn) |
| `/hft [status\|on\|off\|mode\|spread\|reset\|slippage\|ha\|rsi50\|volume]` | HFT Micro-Scalping (3 modes) |

### Analyse & Backtesting

| Commande | Description |
|----------|-------------|
| `/volatility [pair]` | Régime HV + GARCH + straddle ATM |
| `/greeks [pair]` | Greeks Black-Scholes ATM (Δ, Γ, Θ, Vega) |
| `/regime [pair]` | Régime de marché actuel (trending / ranging / volatile) |
| `/backtest [paire] [strat] [barres]` | Backtest sur données historiques |
| `/backtestall [barres]` | Backtest global toutes paires × toutes stratégies |
| `/walkforward [paire] [strat] [splits]` | Walk-forward rolling windows |
| `/optimize [paire] [strat] [méthode]` | Optimisation (random / grid / ga) |
| `/ml [status\|retrain\|on\|off]` | Meta-Labeler PoP |
| `/cpo [status\|retrain\|on\|off]` | CPO — TP dynamique prédit par ML (Conditional Parameter Optimization) |
| `/seasonal [status\|report\|on\|off\|hardblock_on\|hardblock_off] [pair]` | Filtre saisonnier Gold (Strauss / Larry Williams) |
| `/rapport` | Rapport de session : win rate, PnL, breakdown par stratégie |

---

## Structure du projet

```
botS/
├── bot.py                      # Contrôleur principal + boucle multi-paires
├── config.py                   # Configuration centrale (risque, anti-surtrading, panic)
│
├── strategy_engine.py          # Orchestrateur (dispatch + 3 gates anti-surtrading)
├── market_analysis.py          # Indicateurs : EMA, RSI, ATR, MACD, HMA, KAMA, VWAP
├── panic_detector.py           # Détection de panique (circuit_breaker | contrarian)
│
├── smc_strategy.py             # Smart Money Concepts
├── ict_strategy.py             # Inner Circle Trader (Sweep→OTE séquentiel)
├── supply_demand_strategy.py   # Supply & Demand
├── price_action_strategy.py    # Price Action
├── momentum_strategy.py        # SMA/ALMA Crossover
├── mean_reversion_strategy.py  # Bollinger Bands
├── rsi_momentum_strategy.py    # RSI Divergences + filtre tendance
├── roc_momentum_strategy.py    # Rate of Change multi-fenêtres + percentile
├── volatility_strategy.py      # GARCH + Black-Scholes + Grecs
├── abcd_strategy.py            # Pattern harmonique ABCD (scipy peaks)
├── gap_strategy.py             # Gap ATR : fill ou continuation
├── pairs_trading_strategy.py   # Arbitrage statistique (cointégration)
│
├── options_model.py            # GARCH(1,1), straddle ATM, trailing Gamma
│
├── sentiment_strategy.py       # Agrégation 5 couches + pondération temporelle
├── ai_sentiment.py             # FinBERT (TF/PT) + Grok xAI
├── ml_sentiment.py             # RandomForest + TF-IDF (90 exemples seed)
│
├── news_scraper.py             # ForexFactory JSON · Grok X · NewsAPI
├── news_filter.py              # Filtre pause avant/après annonces
│
├── risk_management.py          # Sizing adaptatif : Livermore · ATR · fraction
├── trade_executor.py           # Exécution MT5 / Binance / OANDA / Demo
├── performance_tracker.py      # Journal CSV + stats (IC, IR, VaR 95%, Sharpe, PSR)
├── backtester.py               # Backtest + walk-forward validation
├── optimizer.py                # Grid Search / Random Search / Algorithme Génétique
├── meta_labeling.py            # IA Corrective : filtre PoP (Probability of Profit)
├── timing_filter.py            # Kill Zones, RSI 50 gate, biais intraday, MTF
├── cpo.py                      # CPO — TP dynamique prédit par ML (Strauss/Chan)
├── gold_seasonality.py         # Filtre saisonnier XAUUSD (Strauss / Larry Williams)
├── presets.py                  # 8 presets de configuration (scalping_quant, hft_sniper, crypto_flow, alpha_mode, …)
├── analyse_journal.py          # Analyse du journal des trades → rapport_journal.md
├── discord_interface.py        # 55 slash commands Discord + notifications
├── telegram_interface.py       # Interface Telegram (commandes basiques)
│
├── requirements.txt
├── .env                        # Variables d'environnement (ne pas versionner)
├── bot.log                     # Journal UTF-8 des événements
├── trades_journal.csv          # Historique des trades (généré auto)
└── performance_stats.json      # Statistiques persistées (IC, IR, VaR, Sharpe, PSR)
```

---

## Paramètres clés (`config.py`)

### Risque

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `MAX_RISK_PERCENT` | 2.0% | Plafond absolu (toutes classes) |
| `MIN_RISK_REWARD` | 2.0 | RR minimum accepté |
| `MAX_CONSECUTIVE_LOSSES` | 3 | Arrêt automatique |
| `MAX_DAILY_DRAWDOWN_PCT` | 3.0% | Pause journalière |
| `MAX_TOTAL_DRAWDOWN_PCT` | 10.0% | Arrêt définitif |

### Anti-surtrading

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `VOLUME_SPIKE_FILTER_ENABLED` | `True` | Gate volume spike |
| `VOLUME_SPIKE_MIN_MULT` | 1.5 | Multiplicateur minimum |
| `MIN_SIGNAL_CONFLUENCES` | 2 | Confluences requises (0 en QUANT_MODE) |
| `VWAP_FILTER_ENABLED` | `True` | Gate VWAP institutionnel |
| `ICT_OTE_REQUIRES_SWEEP` | `True` | OTE conditionné à un sweep préalable |

### Panic Detection

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `PANIC_MODE` | `circuit_breaker` | `circuit_breaker` \| `contrarian` \| `off` |
| `PANIC_RSI_THRESHOLD` | 22 | Seuil RSI extrême |
| `PANIC_VOL_MULT` | 2.5 | Multiplicateur volume spike |
| `PANIC_MIN_CRITERIA` | 2 | Critères vrais pour déclencher |
| `PANIC_CONTRARIAN_BARS` | 20 | Durée du mode contrarian |

### Sizing

| Paramètre | Défaut | Description |
|-----------|--------|-------------|
| `LIVERMORE_ENABLED` | `True` | Scaling 3 tranches pour stratégies techniques |
| `LIVERMORE_WEIGHTS` | `[0.33, 0.33, 0.34]` | Poids de chaque tranche |
| `MOMENTUM_ATR_SL_MULT` | 2.0 | Multiplicateur ATR pour le sizing momentum |
| `MEANREV_CAPITAL_FRACTION` | 0.05 | 5% du capital max — Mean Reversion |
| `VOL_MAX_CAPITAL_PCT` | 3.0% | Capital max — Volatility/Options |

### Paires actives

```python
ACTIVE_PAIRS = [
    "XAUUSD", "XAGUSD",                                    # Métaux
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF",               # Forex majeures
    "AUDUSD", "NZDUSD", "USDCAD",
    "EURJPY", "EURGBP", "GBPJPY", "EURCAD", "AUDCAD",     # Forex croisées
    "USOIL",  "UKOIL",                                     # Énergie
    "US30",   "US500",  "NAS100",                          # Indices
]
MAX_OPEN_PAIRS      = 3000   # Paires simultanées max
MAX_TRADES_PER_PAIR = 30     # Trades simultanés par paire
```

---

## Fichiers générés

| Fichier | Contenu |
|---------|---------|
| `bot.log` | Journal UTF-8 de tous les événements |
| `trades_journal.csv` | Historique des trades (OHLC, lot, PnL, stratégie) |
| `performance_stats.json` | Win rate, Profit Factor, Expectancy, Sharpe, IC, IR, VaR |
| `ml_sentiment_model.pkl` | Modèle ML sentiment persisté (auto-généré) |
| `ml_metalabel_model.pkl` | Modèle MetaLabeler PoP persisté (auto-généré) |
| `cpo_model.pkl` | Modèle CPO de prédiction de TP dynamique (auto-généré après 50+ trades) |
| `rapport_journal.md` | Dernier rapport de session généré par `/rapport` |

---

## Dépendances principales

```
discord.py>=2.3              # Interface Discord (slash commands, embeds)
numpy / pandas / scipy       # Data science
requests / beautifulsoup4    # Scraping ForexFactory
openai>=1.6                  # SDK pour Grok xAI (base_url=https://api.x.ai/v1)
textblob / nltk              # VADER + TextBlob (sentiment)
scikit-learn>=1.3            # RandomForest + TF-IDF
arch>=6.3                    # GARCH(1,1)
statsmodels>=0.14            # Cointégration Engle-Granger
# transformers / torch       # FinBERT local (optionnel)
# MetaTrader5                # Windows uniquement
```

---

## Avertissement

Ce bot est fourni à titre éducatif et expérimental. Le trading algorithmique comporte des risques importants de perte en capital. Testez impérativement en mode **demo** avant tout déploiement en compte réel. Les performances passées ne préjugent pas des performances futures.
