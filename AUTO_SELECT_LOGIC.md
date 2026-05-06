# TRADO — Logique de Sélection Automatique des Stratégies

> Document de référence destiné à un expert en trading pour conseiller comment
> exploiter chaque analyse de marché et transformer chaque signal rejeté en signal valide.

---

## Table des matières

1. [Vue d'ensemble](#1-vue-densemble)
2. [MarketCondition — les 4 champs de classification](#2-marketcondition--les-4-champs-de-classification)
3. [VolatilityRegime — couche options](#3-volatilityregime--couche-options)
4. [Arbre de décision `_auto_select`](#4-arbre-de-décision-_auto_select)
5. [Tableau complet mode × régime → stratégie](#5-tableau-complet-mode--régime--stratégie)
6. [Détail de chaque stratégie](#6-détail-de-chaque-stratégie)
7. [Filtres post-sélection (pipeline `_normalize`)](#7-filtres-post-sélection-pipeline-_normalize)
8. [Chaîne de fallback `_AUTO_FALLBACK`](#8-chaîne-de-fallback-_auto_fallback)
9. [Couches supplémentaires après le signal](#9-couches-supplémentaires-après-le-signal)
10. [Guide pratique — transformer chaque rejet en signal valide](#10-guide-pratique--transformer-chaque-rejet-en-signal-valide)

---

## 1. Vue d'ensemble

En mode `ACTIVE_STRATEGY = "auto"`, TRADO suit ce pipeline à chaque barre :

```
OHLCV → MarketAnalyzer.analyze() → MarketCondition
                                 → VolatilityRegime (options math)
                                 ↓
                         _auto_select()          ← routing primaire
                                 ↓
                         _dispatch(strategy)     ← exécute la stratégie
                                 ↓
                         _normalize()            ← filtres qualité
                                 ↓
                    signal.valid ?
                         ├─ Non → _AUTO_FALLBACK → _dispatch(fallback) → _normalize()
                         └─ Oui → couches sentiment / meta-labeling → open_trade()
```

**Mode actif** : `ACTIVE_MODE` (scalping / intraday / swing).
**Timeframes** : scalping = M1/M5, intraday = M15/H1, swing = H4/D1.

---

## 2. MarketCondition — les 4 champs de classification

Calculé par `MarketAnalyzer.analyze()` sur le DataFrame OHLCV courant.

### 2.1 `trend` — Tendance globale

| Valeur | Condition |
|--------|-----------|
| `"bullish"` | EMA_fast > EMA_slow **ET** Higher Highs (HH sur 3 barres) |
| `"bearish"` | EMA_fast < EMA_slow **ET** Lower Lows (LL sur 3 barres) |
| `"neutral"` | Aucune des deux conditions ci-dessus |

- **EMA_FAST** = 30, **EMA_SLOW** = 150 (config.py)
- Les deux conditions doivent être simultanément vraies — un simple croisement EMA sans structure de prix ne suffit pas

### 2.2 `structure` — Structure de prix

| Valeur | Condition |
|--------|-----------|
| `"volatile"` | ATR% > `MARKET_STRUCTURE_VOLATILE_ATR_PCT` (0.8%) |
| `"ranging"` | \|EMA_fast − EMA_slow\| / EMA_slow < `MARKET_STRUCTURE_RANGING_EMA_PCT` (0.1%) |
| `"trending"` | Aucune des deux — structure normale directionnelle |

- ATR% = ATR(14) / close × 100
- Priorité : volatile > ranging > trending

### 2.3 `momentum` — Force de l'élan

| Valeur | Condition |
|--------|-----------|
| `"strong"` | RSI > 60 ET MACD_hist > 0 (élan haussier) OU RSI < 40 ET MACD_hist < 0 (élan baissier) |
| `"neutral"` | 40 ≤ RSI ≤ 60 |
| `"weak"` | RSI extrême (>60 ou <40) mais MACD non confirmé |

- C'est `momentum == "strong"` qui détermine le routage alwaysin vs hl2, alwaysin vs rocmomentum, smc vs abcd, etc.
- **Point clé pour l'expert** : RSI seul ne suffit pas — il faut confirmation MACD. Un RSI=65 avec MACD histogramme négatif donne `momentum="weak"`.

### 2.4 `regime` — Régime macro

| Valeur | Condition |
|--------|-----------|
| `"trending"` | structure ∈ {"trending", "volatile"} |
| `"ranging"` | structure == "ranging" |

- Ce champ simplifié est utilisé par le module `market_regime.py` (MarketRegimeDetector) mais la décision de routing dans `_auto_select` utilise directement `condition.structure`.

---

## 3. VolatilityRegime — couche options

Calculé par `OptionsModel.analyze_vol_regime()` — nécessite ≥ 40 barres.

| Champ | Description |
|-------|-------------|
| `regime` | `"low_vol"` / `"normal"` / `"high_vol"` / `"vol_spike"` |
| `expanding` | True si HV(20) > HV(5) (volatilité qui monte) |
| `term_structure` | `"contango"` (normal) / `"backwardation"` (inversion = danger) |

**Impact sur le routing (Priorité 1, avant tout le reste)** :

| Condition vol_regime | Stratégie sélectionnée |
|---------------------|------------------------|
| `regime == "vol_spike"` | `volatility` |
| `regime == "high_vol"` ET `expanding` ET `term_structure == "backwardation"` | `volatility` |
| `regime == "low_vol"` ET NOT `expanding` | `nr7` |

---

## 4. Arbre de décision `_auto_select`

```
Priorité 0: Gap de session détecté ?
  └─ Oui → "gap"

Priorité 1: VolatilityRegime extrême ?
  ├─ vol_spike → "volatility"
  ├─ high_vol + backwardation → "volatility"
  └─ low_vol + compression → "nr7"

Priorité 2: condition.regime == "ranging" ?
  ├─ structure == "volatile" (range instable) → "rsimomentum"
  ├─ mode == "scalping"
  │   ├─ momentum == "strong" → "rsimomentum"
  │   └─ momentum != "strong" → "meanreversion"
  ├─ mode == "intraday"
  │   ├─ momentum == "strong" → "rsimomentum"
  │   └─ momentum != "strong" → "meanreversion"
  └─ mode == "swing" → "virginpoc"

Priorité 3: condition.structure == "trending" ?
  ├─ mode == "scalping"
  │   ├─ strong + htf_df disponible → "stalking" (H1→M1 sniper NR7+Brooks)
  │   ├─ strong → "alwaysin"
  │   └─ weak → "rocmomentum"
  ├─ mode == "intraday"
  │   ├─ strong → "alwaysin"
  │   └─ weak → "hl2"
  └─ mode == "swing"
      ├─ strong ET is_metal → "momentum"
      ├─ strong ET !is_metal → "smc"
      └─ weak → "abcd"

Priorité 4: Structure volatile (catch-all)
  ├─ mode == "scalping"
  │   ├─ strong → "smc"
  │   └─ weak → "rsimomentum"
  ├─ mode == "intraday"
  │   ├─ strong → "smc"
  │   └─ weak → "trap"
  └─ mode == "swing"
      ├─ strong ET is_metal → "smc"
      ├─ strong ET !is_metal → "ict"
      └─ weak → "trap"
```

**`is_metal`** = pair contient "XAU", "XAG", "GOLD" ou "SILVER".
L'ICT pur est exclu pour les métaux (corrélation DXY trop différente des devises).

---

## 5. Tableau complet mode × régime → stratégie

| Mode | Structure | Momentum | Métaux | Stratégie | Fallback |
|------|-----------|----------|--------|-----------|----------|
| any | — | — | — | **gap** (P0) | momentum |
| any | vol_spike | — | — | **volatility** (P1) | meanreversion |
| any | low_vol compression | — | — | **nr7** (P1) | meanreversion |
| scalping | ranging volatile | — | — | **rsimomentum** | meanreversion |
| scalping | ranging calme | strong | — | **rsimomentum** | meanreversion |
| scalping | ranging calme | weak | — | **meanreversion** | rsimomentum |
| scalping | trending | strong | — | **stalking** (si H1 data) sinon **alwaysin** | alwaysin |
| scalping | trending | weak | — | **rocmomentum** | rsimomentum |
| scalping | volatile | strong | — | **smc** | momentum |
| scalping | volatile | weak | — | **rsimomentum** | meanreversion |
| intraday | ranging volatile | — | — | **rsimomentum** | meanreversion |
| intraday | ranging calme | strong | — | **rsimomentum** | meanreversion |
| intraday | ranging calme | weak | — | **meanreversion** | rsimomentum |
| intraday | trending | strong | — | **alwaysin** | momentum |
| intraday | trending | weak | — | **hl2** | priceaction |
| intraday | volatile | strong | — | **smc** | momentum |
| intraday | volatile | weak | — | **trap** | priceaction |
| swing | ranging | — | — | **virginpoc** | priceaction |
| swing | trending | strong | Non | **smc** | momentum |
| swing | trending | strong | Oui | **momentum** | rocmomentum |
| swing | trending | weak | — | **abcd** | rocmomentum |
| swing | volatile | strong | Non | **ict** | smc |
| swing | volatile | strong | Oui | **smc** | momentum |
| swing | volatile | weak | — | **trap** | priceaction |

---

## 6. Détail de chaque stratégie

Pour chaque stratégie : conditions de déclenchement, cause typique de rejet, message de log associé.

---

### 6.1 `gap` — Gap de session

**Fichier** : `gap_strategy.py`
**Mode** : tout
**Quand** : gap entre `close[-2]` et `open[-1]` ≥ `GAP_MIN_ATR_MULT` × ATR14 (défaut 1.0×)

**Trigger interne** :
- Mode `"fill"` (défaut) : trade dans la direction de remplissage du gap
- Volume courant ≥ `GAP_VOL_MULT` × moyenne (1.2×) — confirme que le gap est institutionnel

**Causes de rejet** :
- Gap trop petit (< 1.0×ATR) → micro-gap de spread
- Gap trop grand (> `GAP_MAX_ATR_MULT` = 5.0×ATR) → outlier week-end, écarté
- Volume insuffisant à l'ouverture

**Log** : `[Engine] Auto-sélection → gap`

---

### 6.2 `volatility` — Stratégie options/volatilité

**Fichier** : `volatility_strategy.py`
**Mode** : tout
**Quand** : vol_spike OU high_vol + backwardation

**Trigger interne** :
- Construit une position de volatilité synthétique (straddle)
- Signal basé sur la divergence entre HV implicite et réalisée
- SL/TP calibrés sur `VOL_MAX_CAPITAL_PCT` = 1% du capital

**Causes de rejet** :
- HV et IV en ligne (pas de divergence exploitable)
- Données insuffisantes (< 40 barres)
- Spread trop élevé pour position synthétique

---

### 6.3 `nr7` — Narrow Range 7 (compression)

**Fichier** : `nr7_strategy.py`
**Mode** : tout (quand low_vol + compression)
**Concept** : la barre courante a le range le plus étroit des 7 dernières barres → énergie comprimée, expansion imminente

**Trigger** :
1. `range_actuel < min(ranges des 6 barres précédentes)` → barre NR7
2. `range_actuel ≤ ATR × NR7_MAX_RANGE_ATR` (0.8×) → pas en pleine volatilité
3. Direction : `close > EMA50 ET RSI > 50` → BUY ; `close < EMA50 ET RSI < 50` → SELL
4. Double compression (NR4 dans NR7) : +0.12 de confidence

**SL** : extrême opposé ± `NR7_SL_ATR_MULT` × ATR (0.3×)

**Causes de rejet** :
- Pas de barre NR7 (range courant pas le plus étroit)
- Conflit direction : EMA et RSI dans des sens opposés
- Range trop large (volatilité déjà expansée)

**Message log typique** : `"NR7: pas de compression | range > NR7_MAX_RANGE_ATR"`

---

### 6.4 `virginpoc` — Virgin Point of Control

**Fichier** : `virgin_poc_strategy.py`
**Mode** : swing (ranging)
**Concept** : zones de prix à fort volume institutionnel jamais retestées → niveaux S/R magiques

**Calcul** :
1. Divise le range prix de chaque session en 100 buckets
2. Distribue le volume sur les buckets couverts par chaque barre
3. POC = centre du bucket à volume max
4. Virgin = aucune barre postérieure n'a touché ce niveau ± 10%×ATR

**Trigger** :
- POC vierge à `VPOC_MIN_DISTANCE_ATR` (0.05×) ≤ distance ≤ `VPOC_PROXIMITY_ATR` (0.5×) du prix courant
- POC sous le prix → support → BUY ; POC au-dessus → résistance → SELL
- Cluster de plusieurs VPOCs dans 0.5×ATR → bonus confidence

**Causes de rejet** :
- Aucun VPOC dans la fenêtre de proximité
- Tous les POCs ont été testés (plus vierges)
- Prix déjà sur le POC (distance < 0.05×ATR)
- Données de volume absentes → fallback temps-au-prix (moins précis)

**Paramètres clés** : `VPOC_SESSIONS=10`, `VPOC_SESSION_BARS=24` (H1 bars)

---

### 6.5 `hl2` — H2/L2 Pullback (Brooks)

**Fichier** : `brooks_strategy.py > HL2Strategy`
**Mode** : intraday uniquement (M5–H1)
**Concept** : deuxième signal dans la direction de la tendance après échec du premier pullback

**Machine à états** :
```
État 0 (pullback en cours) → prix pousse dans sens tendance → État 1 (H1 trouvé)
État 1 → prix recule → État 2 (H1 a échoué)
État 2 → prix re-pousse → État 3 (H2 = entrée !)
```
- Pullback valide : `HL2_PB_MIN_BARS` (2) ≤ durée ≤ `HL2_PB_MAX_BARS` (10 barres)
- Recency : H2 doit être ≤ 3 barres récentes sinon trop vieux

**Pourquoi exclu du scalping M1** : la séquence H1→échec→H2 prend plusieurs minutes ; en M1 elle serait déjà complète avant même qu'on la détecte.

**SL** : extrême du pullback ± `HL2_SL_ATR_MULT` (1.0×ATR)

**Causes de rejet** :
- Pas de pullback détecté dans la fenêtre
- H2 trop vieux (> recency threshold)
- Tendance EMA20 absente (pas dans sens du trade)
- Structure H1→H2 incomplète

---

### 6.6 `alwaysin` — Always-In Spike Mode (Brooks)

**Fichier** : `brooks_strategy.py > AlwaysInStrategy`
**Mode** : scalping (M1) et intraday (M15–H1) quand momentum fort
**Concept** : impulsion institutionnelle brutale → entrer au marché tant que le prix reste au-dessus/en-dessous de MA20

**Détection du spike** :
- Compte les barres consécutives à rebours depuis la barre courante
- Chaque barre de spike doit avoir :
  - Corps ≥ `SPIKE_MIN_BODY_PCT` × range (60%)
  - Chevauchement avec barre suivante < `SPIKE_MAX_OVERLAP_PCT` × ATR (30%)
- Signal si `spike_count ≥ SPIKE_MIN_BARS` (3 barres) ET `close > MA20` (bull) / `close < MA20` (bear)

**SL** : extrême du spike ± `SPIKE_SL_ATR_MULT` (1.0×ATR)

**Causes de rejet** :
- Pas assez de barres de tendance consécutives (< 3)
- Corps des barres trop petits (indécision)
- Chevauchement excessif entre barres (spike pas propre)
- Prix en dessous/au-dessus de MA20 (spike contre-tendance)

---

### 6.7 `smc` — Smart Money Concepts

**Fichier** : `smc_strategy.py`
**Mode** : scalping (vol forte), intraday (vol forte), swing (trending fort)
**Concept** : détecte les zones institutionnelles (BOS, FVG, OB, liquidity sweeps)

**Trigger** : Break of Structure + retour dans Order Block + Fair Value Gap en context

**Causes de rejet** :
- Pas de BOS récent dans la fenêtre de lookback
- Pas d'OB valide à proximité du prix
- Structure invalidée par une clôture au-delà du swing

---

### 6.8 `ict` — ICT (Inner Circle Trader)

**Fichier** : `ict_strategy.py`
**Mode** : swing volatile fort (non-métaux)
**Concept** : manipulation + distribution institutionnelle — Kill Zones, liquidity grabs, CISD

**Causes de rejet** :
- Hors Kill Zone (pas en session Londres/NY)
- Pas de liquidity grab identifié
- OTE (Optimal Trade Entry) hors Fibonacci 62–79%

---

### 6.9 `supplydemand` — Supply & Demand

**Fichier** : `supply_demand_strategy.py`
**Mode** : non-routé automatiquement (accessible en mode manuel)
**Concept** : zones S/D pures, sans narration institutionnelle

---

### 6.10 `priceaction` — Price Action

**Fichier** : `price_action_strategy.py`
**Mode** : fallback fréquent (hl2, virginpoc, trap)
**Concept** : patterns candlestick classiques (engulfing, pin bar, inside bar) avec support HTF

**Causes de rejet** :
- Pas de pattern sur les 3 dernières barres
- Pattern contre-tendance HTF

---

### 6.11 `momentum` — SMA Crossover

**Fichier** : `momentum_strategy.py`
**Mode** : swing trending fort métaux
**Concept** : EMA_FAST (30) × EMA_SLOW (150) + RSI confirmation

**Trigger** : croisement EMA confirné par RSI > 55 (bull) ou < 45 (bear)

**Causes de rejet** :
- Pas de croisement EMA sur la période récente
- RSI neutralisé (40-60)
- ALMA désactivé (USE_ALMA=False) → SMA classique moins réactif

---

### 6.12 `meanreversion` — Mean Reversion (Bollinger)

**Fichier** : `mean_reversion_strategy.py`
**Mode** : scalping/intraday ranging calme
**Concept** : rebond depuis les bandes Bollinger (BB_WINDOW=20, BB_STD=2.0)

**Trigger** : prix touche bande inférieure → BUY ; bande supérieure → SELL

**Causes de rejet** :
- Prix à l'intérieur des bandes (pas de compression)
- Tendance trop forte (filtre anti-surtrading actif)
- `MEANREV_CAPITAL_FRACTION` limitant le lot (5% capital max)

---

### 6.13 `rsimomentum` — RSI Momentum

**Fichier** : `rsi_momentum_strategy.py`
**Mode** : scalping/intraday ranging + scalping/intraday volatile faible
**Concept** : RSI oversold/overbought avec gates Strauss

**Trigger** :
- RSI < `RSI_OS` (30) → signal BUY **si** RSI > 50 (gate) et close > EMA30 (filtre)
- RSI > `RSI_OB` (70) → signal SELL **si** RSI < 50 et close < EMA30

**Gates actifs** :
- `RSI_50_GATE_ENABLED = True` : BUY interdit si RSI < 50 (même en OS)
- `RSI_EMA_FILTER_ENABLED = True` : BUY interdit si close < EMA_FAST

**Causes de rejet** :
- RSI entre 30 et 70 (pas de signal)
- Gate RSI 50 bloquant (RSI < 50 sur un setup BUY)
- Close sous EMA30 sur un setup BUY

---

### 6.14 `rocmomentum` — ROC Quantitatif

**Fichier** : `roc_momentum_strategy.py`
**Mode** : scalping trending faible, fallback momentum/abcd
**Concept** : percentile du ROC multi-fenêtres (5/10/20 barres)

**Trigger** :
- Score ROC combiné > `ROC_PCT_BUY` (80e percentile sur 100 barres) → BUY
- Score ROC < `ROC_PCT_SELL` (20e percentile) → SELL

**Causes de rejet** :
- Score entre les 20e et 80e percentiles
- Historique insuffisant (< 100 barres)
- Momentum uniforme dans toutes les fenêtres (ROC plat)

---

### 6.15 `abcd` — Pattern ABCD Harmonique

**Fichier** : `abcd_strategy.py`
**Mode** : swing trending faible
**Concept** : retracement Fibonacci BC entre 38.2% et 78.6% du mouvement AB

**Trigger** :
- Swing AB détecté dans `ABCD_SWING_LOOKBACK` (10 barres)
- Point C : retracement BC entre 38.2% et 78.6%
- Point D actuel : à distance ≤ `ABCD_ATR_TOLERANCE` × ATR (1.5×) du niveau projeté CD

**Causes de rejet** :
- Pas de swings AB/C identifiés dans la fenêtre
- Retracement BC hors des ratios Fibonacci
- Point D trop éloigné du niveau projeté

---

### 6.16 `trap` — Bull/Bear Trap (contre-tendance)

**Fichier** : `trap_strategy.py`
**Mode** : intraday/swing volatile faible
**Concept** : faux breakout d'un niveau S/R → retournement

**Trigger** :
- Niveau S/R identifié sur `TRAP_LOOKBACK` (20 barres)
- Breakout ≥ `TRAP_MIN_ATR_MULT` × ATR (0.3×)
- Clôture qui revient en dessous/au-dessus du niveau → piège confirmé

**SL** : au-delà de l'extrême du trap ± `TRAP_SL_ATR_MULT` × ATR (0.5×)

**Causes de rejet** :
- Pas de niveau S/R clair dans la fenêtre
- Breakout trop faible (< 0.3×ATR) → micro-cassure
- Pas de confirmation de retournement (clôture pas revenue)

---

## 7. Filtres post-sélection (pipeline `_normalize`)

Après la sélection et l'exécution de la stratégie, **4 filtres** peuvent invalider un signal valide.

### 7.1 Filtre anti-contre-tendance (QUANT_MODE=False uniquement)

```
Signal BUY + trend=="bearish" + momentum=="strong" → rejeté
Signal SELL + trend=="bullish" + momentum=="strong" → rejeté
```

**Log** : `[Engine] Signal BUY filtre - contre-tendance forte baissiere`

**En mode QUANT** : ce filtre est désactivé (volume de trades prioritaire).

**Conseil expert** : un signal BUY contre-tendance forte n'est pas nécessairement mauvais si on est sur un support majeur ou en fin de tendance. Ce filtre protège contre les reversals aléatoires mais peut manquer les vrais retournements. Si l'expert identifie une zone de retournement de haute probabilité, désactiver `QUANT_MODE=False` ou travailler en mode swing où les contre-tendances sont des setups ABCD/trap légitimes.

---

### 7.2 Brooks Signal Bar Filter

```
Si BROOKS_SIGNAL_BAR_ENABLED=True
ET stratégie ∉ {alwaysin, meanreversion, volatility, gap, pairs}
ET corps(barre T-1) < BROOKS_SIGNAL_BAR_MIN_BODY × range(barre T-1) → rejeté
```

**Log** : `Filtre Brooks : barre T-1 invalide (corps < 50% du range ou contre-courant)`

La barre précédant l'entrée doit avoir un corps ≥ 50% de son range **dans la direction du trade**. Une barre doji ou une barre-piège invalide le setup.

**Conseil expert** : si Brooks rejette systématiquement, regarder la qualité des barres sur le timeframe. En M1, les barres sont souvent indécises. Deux options :
1. Réduire `BROOKS_SIGNAL_BAR_MIN_BODY` à 0.35–0.40 (moins strict)
2. Changer de timeframe (M5 ou M15 donnent des barres plus propres)

---

### 7.3 Filtre Volume Spike (QUANT_MODE=False uniquement)

```
Si VOLUME_SPIKE_FILTER_ENABLED=True
ET volume_courant < volume_moyen × VOLUME_SPIKE_MIN_MULT → rejeté
```

**Log** : `Filtre : volume spike insuffisant`

**Conseil expert** : les marchés OTC (forex, CFD) ont un volume non-standardisé. Ce filtre peut être biaisé par des données de volume de tick plutôt que réel. Désactiver (`VOLUME_SPIKE_FILTER_ENABLED=False`) si les données de volume broker ne sont pas de bonne qualité.

---

### 7.4 Filtre VWAP (QUANT_MODE=False uniquement)

```
Si VWAP_FILTER_ENABLED=True
ET signal BUY + close < VWAP → rejeté
ET signal SELL + close > VWAP → rejeté
```

**Log** : `Filtre : VWAP contre le signal`

**Conseil expert** : le VWAP est calculé sur tout le DataFrame disponible, pas depuis l'ouverture de session. En M1 avec 500 barres, le VWAP peut être un VWAP multi-jours, pas le VWAP de session institutionnel. Si ce filtre rejette trop, vérifier que la durée du DataFrame correspond à une session trading.

---

### 7.5 Filtre Confluences (QUANT_MODE=False uniquement)

```
Si len(signal.confluence) < MIN_SIGNAL_CONFLUENCES → rejeté
```

**Log** : `Filtre : X/Y confluences`

**En mode QUANT** : `MIN_SIGNAL_CONFLUENCES = 0` → filtre désactivé.

**Conseil expert** : chaque stratégie ajoute des items à `confluence[]` selon les confirmations trouvées. Si une stratégie génère systématiquement 0-1 confluence, soit elle manque d'indicateurs de confirmation, soit `MIN_SIGNAL_CONFLUENCES` est trop élevé pour le style de la stratégie. Les stratégies quantitatives (ROC, RSI) ont naturellement moins de confluences que SMC ou ICT.

---

## 8. Chaîne de fallback `_AUTO_FALLBACK`

Si la stratégie primaire passe tous les filtres mais ne génère aucun signal (`raw.valid=False`), une stratégie de repli est automatiquement tentée :

| Stratégie primaire | Fallback | Raisonnement |
|-------------------|---------|--------------|
| gap | momentum | Après gap, continuer avec le trend |
| volatility | meanreversion | Vol extrême → rebonds BB |
| nr7 | meanreversion | Compression → rebonds, si pas d'expansion |
| alwaysin | momentum | Pas de spike → trend SMA standard |
| hl2 | priceaction | Pas de H2 → pattern candlestick |
| virginpoc | priceaction | Pas de VPOC → structure price action |
| smc | momentum | Pas de zone SMC → trend global |
| ict | smc | ICT trop strict → SMC moins contraignant |
| supplydemand | priceaction | Zones S/D → patterns PA |
| priceaction | smc | Patterns PA → zones SMC |
| trap | priceaction | Pas de trap → pattern PA |
| abcd | rocmomentum | Pas d'ABCD → momentum quantitatif |
| momentum | rocmomentum | SMA lent → ROC réactif |
| rocmomentum | rsimomentum | ROC plat → RSI extrêmes |
| rsimomentum | meanreversion | RSI entre 30-70 → Bollinger |
| meanreversion | rsimomentum | Pas de contact bandes → RSI |

**Important** : le fallback ne s'exécute que si `ACTIVE_STRATEGY == "auto"`. En mode stratégie fixe, pas de fallback.

---

## 9. Couches supplémentaires après le signal

Ces filtres opèrent **après** `_normalize()` retourne `valid=True`.

### 9.1 Filtre Sentiment (SentimentStrategy)

Modifie la `confidence` du signal selon l'analyse NLP des news.

| Modificateur | Condition |
|-------------|-----------|
| > 1.1 | Sentiment aligné avec la direction |
| 0.7–1.1 | Neutre — pas de modification significative |
| < 0.7 | Sentiment opposé — confidence réduite |

**Confluence ajoutée** : `"⚠️ Sentiment opposé"` ou `"✅ Sentiment aligné"`

Le signal reste `valid=True` même avec sentiment opposé — seule la confidence est réduite.
**Conseil expert** : si le sentiment réduit systématiquement la confidence sous le seuil de filtre downstream, vérifier la qualité des sources news pour la paire tradée.

### 9.2 Meta-Labeling (IA Corrective)

**Fichier** : `meta_labeling.py` + modèle `ml_metalabel_model.pkl`

```
Si METALABELING_ENABLED=True
ET PoP (probabilité de profit prédit) < METALABELING_POP_THRESHOLD (0.55)
→ signal ignoré
```

Le modèle ML (GradientBoosting) est entraîné sur les trades historiques. Il prédit si la stratégie va gagner dans les conditions courantes.

**Conseil expert** : si le meta-labeler rejette > 50% des signaux, soit :
1. Le modèle est sur-entraîné sur des conditions passées différentes
2. Le seuil 0.55 est trop strict — essayer 0.50
3. Les features du modèle (structure, momentum, vol) ne capturent pas le régime actuel

### 9.3 News Filter (TimingFilter)

```
Si NEWS_FILTER_ENABLED=True
ET annonce macro dans ±NEWS_PAUSE_MINUTES (30 min en normal, 5 en QUANT)
→ trade bloqué
```

**Log** : visible dans `timing_filter.py`

**Conseil expert** : les annonces macro sont souvent des opportunités si la stratégie est adaptée (gap, volatility). Réduire `NEWS_PAUSE_MINUTES` à 10-15 min pour capturer le momentum post-annonce.

---

## 10. Guide pratique — transformer chaque rejet en signal valide

### Rejet par Brooks Signal Bar (le plus fréquent en scalping)

**Problème** : barre T-1 trop indécise (doji, barre courte)

**Solutions** :
1. **Passer en M5** : les barres M5 ont des corps plus propres qu'en M1
2. **Attendre la barre suivante** : si le setup est valide, la barre suivante peut être la signal bar
3. **Réduire le seuil** : `BROOKS_SIGNAL_BAR_MIN_BODY = 0.35` (35% au lieu de 50%)
4. **Utiliser alwaysin** : cette stratégie est exemptée du filtre Brooks — si le spike est là, entrer sans condition de signal bar

---

### Rejet NR7 : pas de compression

**Problème** : la barre courante n'est pas la plus étroite des 7 dernières

**Solutions** :
1. **Attendre** : la compression NR7 est un événement rare — attendre que le range se rétrécisse
2. **Changer le seuil** : `NR7_MAX_RANGE_ATR = 1.0` (au lieu de 0.8) pour accepter des compressions légèrement plus larges
3. **Regarder le niveau D1** : si D1 montre une compression, le signal M15/H1 NR7 sera plus puissant
4. **Si RSI/EMA conflit** : attendre que les deux s'alignent — un NR7 sans direction claire est un non-événement

---

### Rejet Virgin POC : aucun VPOC dans la fenêtre

**Problème** : tous les POCs ont été testés, ou aucun n'est à la bonne distance

**Solutions** :
1. **Augmenter `VPOC_SESSIONS`** : passer de 10 à 15-20 sessions pour trouver des zones plus anciennes
2. **Augmenter `VPOC_PROXIMITY_ATR`** : de 0.5 à 0.8×ATR pour accepter des zones plus éloignées
3. **Regarder H4/D1** : les VPOCs daily sont plus puissants que les horaires — reconfigurer `VPOC_SESSION_BARS`
4. **Alterner avec priceaction** : en l'absence de VPOC, les niveaux S/R classiques (highs/lows) du fallback PA sont pertinents

---

### Rejet H2/L2 : structure incomplète ou trop vieille

**Problème** : H2 non trouvé dans la fenêtre, ou H2 trop ancien (> 3 barres)

**Solutions** :
1. **Élargir `HL2_LOOKBACK`** : de 20 à 30 barres pour une fenêtre plus large
2. **Élargir `HL2_PB_MAX_BARS`** : de 10 à 15 pour accepter des pullbacks plus longs
3. **Vérifier la tendance EMA20** : si EMA20 est plat, H2/L2 n'a pas de sens — passer en meanreversion
4. **Expert conseil** : H2/L2 requiert une tendance claire + pullback propre. Si le marché est en range avec des poussées aléatoires, H2 sera toujours partiel. Utiliser HL2 uniquement sur des tendances EMA20 propres avec pente ≥ 45°.

---

### Rejet AlwaysIn : spike insuffisant

**Problème** : < 3 barres consécutives de tendance propres

**Solutions** :
1. **Réduire `SPIKE_MIN_BARS`** : de 3 à 2 pour une détection plus sensible
2. **Réduire `SPIKE_MIN_BODY_PCT`** : de 0.60 à 0.50 pour accepter des barres légèrement moins propres
3. **Expert conseil** : les spikes institutionnels sont rares mais explosifs. Si le marché ne génère pas de spikes en scalping M1, c'est que le momentum n'est pas là — router vers rocmomentum qui capte le momentum sans nécessiter un spike aussi propre.

---

### Rejet RSI Momentum : gate RSI 50 bloquant

**Problème** : RSI en zone OS (<30) mais < 50, ou OB (>70) mais > 50

**Solutions** :
1. **Désactiver RSI_50_GATE** : `RSI_50_GATE_ENABLED = False` — utiliser seulement OS/OB classiques
2. **Expert conseil** : le gate RSI 50 de Strauss est conçu pour éviter les trades contre la tendance de fond. Si le marché est en range et le RSI touche 25, le gate bloque une opportunité légitime. Le gate est utile en trending, contre-productif en ranging pur. Envisager de l'activer/désactiver selon `condition.structure`.

---

### Rejet RSI Momentum : filtre EMA bloquant

**Problème** : RSI en OS mais close < EMA30 (ou OB mais close > EMA30)

**Solutions** :
1. **Désactiver `RSI_EMA_FILTER_ENABLED`** : accepter les rebonds même contre EMA
2. **Utiliser meanreversion à la place** : Bollinger est conçu pour ces cas (OS mais sous EMA = bon setup BB)
3. **Expert conseil** : close < EMA30 en zone OS signifie souvent une continuation baissière, pas un rebond. Le filtre EMA est protecteur. Mais sur des supports majeurs (niveau D1, VPOC, OB institutionnel), le rebond est légitime même sous EMA. Envisager de désactiver uniquement si une confluence externe (VPOC, OB) est présente.

---

### Rejet ABCD : ratios Fibonacci hors plage

**Problème** : retracement BC hors 38.2%–78.6%, ou point D manquant

**Solutions** :
1. **Élargir `ABCD_BC_MIN`** : de 0.382 à 0.30 pour accepter des retracements plus courts
2. **Élargir `ABCD_ATR_TOLERANCE`** : de 1.5 à 2.0×ATR pour une projection D moins stricte
3. **Expert conseil** : les ABCD purs respectant exactement Fibonacci sont rares. En pratique, un retracement de 50% avec une impulsion CD ≥ AB est suffisant. Si l'expert voit un pattern clair mais les ratios ne matchent pas, c'est souvent un problème de détection des swings — ajuster `ABCD_SWING_LOOKBACK` selon la longueur des impulsions observées.

---

### Rejet Trap : pas de piège identifié

**Problème** : pas de niveau S/R clair, ou breakout trop faible/trop fort

**Solutions** :
1. **Réduire `TRAP_MIN_ATR_MULT`** : de 0.3 à 0.2 pour accepter des micro-breakouts
2. **Élargir `TRAP_LOOKBACK`** : de 20 à 30-40 barres pour trouver des niveaux plus anciens
3. **Expert conseil** : les traps requièrent un niveau S/R clair et une cassure avec retour. En marché très trending, il n'y a pas de niveaux horizontaux — trap n'aura jamais de signal. Réserver trap aux marchés ranging/volatile uniquement, ce que le routage auto fait déjà.

---

### Rejet filtre VWAP systématique

**Problème** : le VWAP calculé sur tout le DataFrame n'est pas représentatif du VWAP de session

**Solutions** :
1. **Désactiver `VWAP_FILTER_ENABLED`** en scalping M1 (VWAP multi-sessions non pertinent)
2. **Tronquer le DataFrame** à la session courante avant de le passer au moteur
3. **Expert conseil** : le VWAP institutionnel reset chaque jour à l'ouverture de session (London Open = 08h00 UTC). En M1 avec 500 barres = 8h20 de données, le VWAP approxime la session. Mais en M15 avec 500 barres = 5 jours, le VWAP multi-sessions est trompeur. Adapter la taille du DataFrame selon le timeframe.

---

### Rejet Meta-Labeling systématique

**Problème** : PoP < 0.55 sur la majorité des signaux

**Solutions** :
1. **Réduire le seuil** : `METALABELING_POP_THRESHOLD = 0.50` (50/50)
2. **Re-entraîner le modèle** : si le régime de marché a changé depuis le dernier entraînement
3. **Désactiver temporairement** : `METALABELING_ENABLED = False` pour voir le débit de trades brut
4. **Expert conseil** : le meta-labeler est aussi bon que les trades historiques sur lesquels il est entraîné. Si la stratégie a changé récemment (nouveaux filtres, paramètres différents), le modèle ML est entraîné sur des conditions différentes. Toujours re-entraîner après une modification significative du système.

---

## Résumé des leviers d'action pour l'expert

| Objectif | Paramètre | Direction |
|----------|-----------|-----------|
| Plus de signaux en scalping M1 | `BROOKS_SIGNAL_BAR_MIN_BODY` | Réduire (0.35) |
| Activer H2/L2 plus souvent | `HL2_PB_MAX_BARS` | Augmenter (15) |
| Capter plus de spikes | `SPIKE_MIN_BARS` | Réduire (2) |
| Plus de VPOC disponibles | `VPOC_SESSIONS` | Augmenter (15-20) |
| RSI sans gate | `RSI_50_GATE_ENABLED` | False |
| Ignorer VWAP | `VWAP_FILTER_ENABLED` | False |
| Moins de rejet confluences | `MIN_SIGNAL_CONFLUENCES` | Réduire (0 en QUANT) |
| Activer trades contre-tendance | `QUANT_MODE` | True |
| Accepter PoP plus bas | `METALABELING_POP_THRESHOLD` | Réduire (0.50) |
| Désactiver filtre Brooks | `BROOKS_SIGNAL_BAR_ENABLED` | False |
| Réduire pause news | `NEWS_PAUSE_MINUTES` | 10-15 |
| Activer HFT scalping | `HFT_ENABLED` | True + `/hft on` |
| Plus de setups HFT | `HFT_MIN_BODY_PCT` | Réduire (0.45) |
| HFT moins sensible au spread | `HFT_MAX_SPREAD_PCT` | Augmenter (0.0006) |

---

## 11. HFT Micro-Scalping — Logique et paramétrage

La stratégie `hft` est **externe au pipeline `_auto_select`** — elle est activée explicitement via `/hft on` (force `active_strategy = "hft"`). Elle ne fait pas partie du routing automatique.

### 11.1 Modes disponibles

#### `momentum_ignition`

Détecte une **micro-impulsion institutionnelle** sur barres M1/M5 :

1. **Heikin-Ashi 3/3** : les 3 dernières bougies HA doivent être de même couleur → direction non ambiguë
2. **RSI 50 Gate** : BUY si RSI(8) > 50 · SELL si RSI(8) < 50
3. **Corps bar ≥ 55%** du range → barre directionnelle (pas un doji)
4. **Volume spike ≥ 1.3×** la moyenne 20 barres → flux institutionnel détecté
5. **Vitesse de prix** : variation sur 4 dernières barres cohérente avec la direction

**Causes de rejet typiques** :
- HA mixte (2/3 ou 1/3) → direction ambiguë
- RSI contre la direction → gate bloque
- Corps barre insuffisant (doji)
- Volume < 1.3× → pas de flux institutionnel
- Price velocity en sens opposé

#### `market_making`

Capture le **spread implicite** en phase de **basse volatilité** :

1. Range récent (10 barres) ≤ 0.55×ATR → marché calme, spread exploitable
2. Prix dévié du mid-range de ±0.05% → avantage directionnel
3. Profit net = demi-spread − slippage > 0

**Note** : en l'absence d'accès direct au carnet d'ordres (broker OANDA/MT5), ce mode simule la logique market making sur données OHLCV. Pour une vraie implémentation HFT, il faudrait un accès L2 order book via WebSocket.

**Causes de rejet typiques** :
- Volatilité trop haute (range > 0.55×ATR)
- Prix trop proche du mid-range (< 0.05% de déviation)
- Profit net négatif après slippage

#### `statarb`

Exploite les **anomalies statistiques court terme** via Z-Score :

1. Calcule mean et std des 20 derniers closes (fenêtre glissante)
2. Z-Score du close actuel = (close[-1] − mean) / std
3. Si Z > +1.8 → SELL (surachat micro)
4. Si Z < −1.8 → BUY (survente micro)
5. TP = retour à la moyenne (mean_p)

**Causes de rejet typiques** :
- Z-Score entre −1.8 et +1.8 → pas d'anomalie
- TP trop proche pour couvrir le slippage
- Std quasi-nul (marché figé)

### 11.2 Slippage modeling

```
slippage_est = close[-1] × spread_pct × HFT_SLIPPAGE_FACTOR
min_tp_dist  = slippage_est × 2.0   # aller + retour minimum
```

Si `tp_dist < min_tp_dist` → signal rejeté (trade non rentable).

### 11.3 Kill switches

| Condition | Seuil par défaut | Action |
|-----------|-----------------|--------|
| Drawdown journalier | `HFT_KILL_DAILY_DD_PCT = 1.0%` | Suspend HFT jusqu'à `/hft reset` ou lendemain |
| Pertes consécutives | `HFT_KILL_CONSEC_LOSSES = 5` | Suspend HFT jusqu'à `/hft reset` |

**Reset** :
- Journalier automatique : le drawdown DD est remis à zéro à minuit (reset_daily() dans bot.py)
- Manuel : `/hft reset`

### 11.4 Paramétrage recommandé

| Condition | Mode recommandé | Spread max | HA | RSI50 |
|-----------|----------------|-----------|-----|-------|
| XAUUSD tendance forte M1 | `momentum_ignition` | 0.0004% | ON | ON |
| EURUSD range serré | `market_making` | 0.0002% | OFF | OFF |
| BTCUSD divergence micro | `statarb` | 0.0006% | OFF | OFF |

---

*Mis à jour — TRADO v3 — 2026-04-01*
