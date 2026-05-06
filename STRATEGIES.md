# TRADO — Guide Complet des Stratégies et Logiques

> Document de référence exhaustif décrivant chaque stratégie, sa logique, ses paramètres,
> ses filtres et son rôle dans l'écosystème TRADO.

---

## Table des matières

1. [Architecture générale](#1-architecture-générale)
2. [Stratégies techniques institutionnelles](#2-stratégies-techniques-institutionnelles)
   - [SMC — Smart Money Concepts](#21-smc--smart-money-concepts)
   - [ICT — Inner Circle Trader](#22-ict--inner-circle-trader)
   - [Supply & Demand](#23-supply--demand)
   - [Price Action](#24-price-action)
3. [Stratégies de patterns](#3-stratégies-de-patterns)
   - [ABCD Harmonique](#31-abcd-harmonique)
   - [Gap + ATR](#32-gap--atr)
   - [Bull/Bear Trap](#33-bullbear-trap)
4. [Stratégies de compression/expansion](#4-stratégies-de-compressionexpansion)
   - [NR7 — Narrow Range 7](#41-nr7--narrow-range-7)
   - [Virgin POC](#42-virgin-poc)
5. [Stratégies quantitatives](#5-stratégies-quantitatives)
   - [Momentum (SMA/ALMA)](#51-momentum-smaalmа)
   - [Mean Reversion (Bollinger)](#52-mean-reversion-bollinger)
   - [RSI Momentum](#53-rsi-momentum)
   - [ROC Momentum](#54-roc-momentum)
   - [Volatility / Options Math](#55-volatility--options-math)
   - [Pairs Trading](#56-pairs-trading)
6. [Stratégies Brooks Price Action](#6-stratégies-brooks-price-action)
   - [H2/L2 — Deuxième signal pullback](#61-h2l2--deuxième-signal-pullback)
   - [Always-In Spike](#62-always-in-spike)
7. [Stratégies multi-timeframe avancées](#7-stratégies-multi-timeframe-avancées)
   - [Stalking Ultime H1→M1](#71-stalking-ultime-h1m1)
8. [HFT Micro-Scalping](#8-hft-micro-scalping)
   - [Momentum Ignition](#81-mode-momentum_ignition)
   - [Market Making](#82-mode-market_making)
   - [StatArb Z-Score](#83-mode-statarb)
9. [Couches transversales](#9-couches-transversales)
   - [Measured Move TP Engine](#91-measured-move-tp-engine)
   - [EMA Slope Filter](#92-ema-slope-filter)
   - [Sentiment multicouche](#93-sentiment-multicouche)
   - [Meta-Labeling PoP](#94-meta-labeling-pop)
10. [Sélection automatique (`auto`)](#10-sélection-automatique-auto)
11. [Gestion du risque par famille](#11-gestion-du-risque-par-famille)
12. [Circuit breakers et kill switches](#12-circuit-breakers-et-kill-switches)

---

## 1. Architecture générale

```
OHLCV (bars)
     │
     ▼
MarketAnalyzer.analyze()
     │ MarketCondition (trend, structure, momentum, regime)
     │ VolatilityRegime (GARCH — vol_spike, high_vol, low_vol)
     ▼
_auto_select()  ← routing primaire (ou stratégie fixée manuellement)
     │
     ▼
_dispatch(strategy, df, pair)
     │ Signal brut (valide ou non)
     ▼
_normalize()   ← filtres qualité universels
     │  • Filtre contre-tendance forte
     │  • EMA Slope Filter (HL2/AlwaysIn)
     │  • Brooks Signal Bar Filter
     │  • Volume Spike Gate
     │  • VWAP Gate
     │  • Confluences minimum
     │  • Measured Move TP Override
     ▼
Cascade Fallback (auto uniquement)
     │
     ▼
Sentiment + Meta-Labeling
     │
     ▼
open_trade() → risk_management → trade_executor
```

**Principe fondamental** : chaque stratégie retourne un signal brut (`valid`, `entry`, `sl`, `tp`, `confidence`, `confluence[]`). Le pipeline `_normalize()` applique des filtres universels supplémentaires indépendamment de la stratégie.

---

## 2. Stratégies techniques institutionnelles

### 2.1 SMC — Smart Money Concepts

**Fichier** : `smc_strategy.py`
**Concept** : suit les traces des "Smart Money" (banques, fonds) via des structures de prix spécifiques.

**Signaux générés** :
- **Order Block (OB)** : zone où les institutionnels ont accumulé avant une impulsion forte. Achat sur OB haussier retesté, vente sur OB baissier retesté.
- **Fair Value Gap (FVG)** : inefficience de prix (gap entre high[i-1] et low[i+1]). Entrée sur le remplissage partiel du FVG.
- **BOS/CHOCH** : Break of Structure (confirmation de tendance) et Change of Character (inversion). Le CHOCH est le signal le plus fort — il indique que les institutionnels ont retourné leurs positions.
- **Liquidity Sweep** : le prix puise les stops au-dessus d'un high ou en dessous d'un low avant de se retourner → piège les retail traders.

**Filtres internes** :
- HTF confirmation (si `PA_HTF_ENABLED`)
- Proximité à l'OB en × ATR
- **`SMC_OB_FRESH_ONLY`** (défaut `False`) : quand `True`, seuls les Order Blocks non encore testés (prix n'est jamais revenu dans la zone depuis sa formation) sont acceptés. Détection automatique via scan forward dans `find_order_blocks()`.
- **`SMC_BOS_VOL_MULT`** (défaut `0.0`) : quand > 0, invalide tout BOS/CHOCH dont le volume de la bougie de cassure est inférieur à `SMC_BOS_VOL_MULT × moyenne(20 barres)`. Valeur recommandée en preset Omega : `2.0`.

**SIGNAL_INVERT_IA** : mécanisme contrarian sur PoP faible — si `REJECTION_RECYCLER_ENABLED=True` et que le meta-labeler retourne un PoP < `REJECTION_RECYCLER_POP_MAX` (0.30), le signal est inversé pour capter le stop hunt institutionnel dans le sens opposé.

**Sizing** : Livermore Scaling In (3 tranches 33/33/34%)

**Mode recommandé** : intraday (M15/H1), swing (H4/D1)

---

### 2.2 ICT — Inner Circle Trader

**Fichier** : `ict_strategy.py`
**Concept** : méthode Michael J. Huddleston. Zones d'entrée OTE (Optimal Trade Entry) sur retracements Fibonacci + Kill Zones temporelles.

**Signaux clés** :
- **OTE** : retracément Fib 0.62–0.79 après un swing fort. Entrée précise dans la "zone optimale".
- **Kill Zones** : London Open (07h–10h UTC), NY Open (13h–16h UTC), Asian (00h–04h UTC). Signaux ICT en dehors des Kill Zones sont rejetés.
- **Judas Swing** : faux mouvement en début de session pour piéger les participants. Le bot identifie ce faux breakout et entre en sens inverse.
- **Sweep préalable** : `ICT_OTE_REQUIRES_SWEEP = True` — une entrée OTE n'est validée que si un sweep de liquidité (above high / below low) a eu lieu préalablement dans les `ICT_SWEEP_LOOKBACK` (10) dernières barres.

**Cas spécial métaux (XAUUSD/XAGUSD)** : ICT pur exclu du routing auto (corrélation DXY atypique). Toujours utilisable en mode manuel.

**Sizing** : Livermore Scaling In

---

### 2.3 Supply & Demand

**Fichier** : `supply_demand_strategy.py`
**Concept** : zones d'offre (résistance) et de demande (support) fraîches. Un niveau est "frais" s'il n'a jamais été retesté depuis sa création.

**Types de zones** :
- **DBR** (Drop-Base-Rally) : demande — chute → base → rallye fort
- **RBD** (Rally-Base-Drop) : offre — rallye → base → chute forte
- **DBD / RBR** : variantes moins pures (deux mouvements dans la même direction)

**Critères de qualité** :
- Impulsion sortante ≥ `SUPPLY_DEMAND_IMPULSE_ATR` × ATR
- Zone pas encore retestée (fraîche)
- Prix dans la zone de réaction (proximité configurable)

**Sizing** : Livermore Scaling In

---

### 2.4 Price Action

**Fichier** : `price_action_strategy.py`
**Concept** : patterns de bougies japonaises combinés à la structure de marché.

**Patterns détectés** :
| Pattern | Condition | Direction |
|---------|-----------|-----------|
| Pin Bar | Mèche ≥ 2× corps, corps dans tiers inférieur/supérieur | Contre-tendance |
| Engulfing | Corps[i] englobe entièrement corps[i-1] | Continuation |
| Hammer/Shooting Star | Pin bar avec tendance confirmée | Continuation |
| Breakout + Retest | Cassure d'un niveau S/R + retour pour tester | Continuation |
| Inside Bar | Barres dans le range de la précédente → compression → entrée sur breakout | Breakout |

**HTF confirmation** : si `PA_HTF_ENABLED`, les patterns sont validés par un filtre H1 ou H4 (structure HTF alignée).

**Sizing** : Livermore Scaling In

---

## 3. Stratégies de patterns

### 3.1 ABCD Harmonique

**Fichier** : `abcd_strategy.py`
**Concept** : pattern harmonique Fibonacci ABCD — AB = CD en termes de distance.

**Mécanique** :
1. Détection des pivots A (bas), B (haut), C (bas) via `scipy.signal.find_peaks`
2. Validation : BC retracement entre `ABCD_BC_MIN` (38.2%) et `ABCD_BC_MAX` (78.6%) de AB
3. Projection D = C + (B−A) × extension
4. Entrée sur la zone D avec confirmation de barre (Signal Bar)

**Sizing** : Livermore Scaling In (TP harmonique = objectif précis)

---

### 3.2 Gap + ATR

**Fichier** : `gap_strategy.py`
**Modes** : `"fill"` (remplissage) ou `"continuation"`

**Mode fill** (défaut) :
- Gap = `|open[-1] - close[-2]|` ≥ `GAP_MIN_ATR_MULT` × ATR (1.0×)
- Trade dans la direction de remplissage (retour au close[-2])
- Volume ≥ `GAP_VOL_MULT` (1.2×) × moyenne — confirme que le gap est institutionnel

**Mode continuation** :
- Gap comme signal de momentum fort
- Trade dans la direction du gap

**Filtre** : gap > `GAP_MAX_ATR_MULT` × ATR (5.0×) = outlier week-end → ignoré

---

### 3.3 Bull/Bear Trap

**Fichier** : `trap_strategy.py`
**Concept** : faux breakout d'un niveau S/R — le marché attire les casseurs de range puis se retourne violemment.

**Détection** :
1. Identification des niveaux S/R sur les `TRAP_LOOKBACK` (20) dernières barres
2. Cassure d'un niveau ≥ `TRAP_MIN_ATR_MULT` (0.3×) ATR
3. Rebond immédiat (barre suivante qui reintegre le range)
4. Entrée en contre-sens avec SL au-delà de l'extrême du piège

**Usage** : contre-tendance, idéal en range ou structure volatile. Utilisé aussi comme "Failed Move" signal (Trap counter-signal) quand toutes les stratégies primaires ont échoué.

---

## 4. Stratégies de compression/expansion

### 4.1 NR7 — Narrow Range 7

**Fichier** : `nr7_strategy.py`
**Concept** : Toby Crabel — la barre courante a le range le plus étroit des 7 dernières barres. Énergie comprimée, expansion imminente.

**Détection** :
```python
range[-1] < min(range[-7:-1])   # NR7
```

**Filtres** :
- Range NR ≤ `NR7_MAX_RANGE_ATR` (0.8×) ATR — pas en pleine volatilité
- Direction : `close > EMA50 ET RSI > 50` → BUY
- Double compression (NR4 dans NR7) → confidence +0.12

**Auto-sélection** : déclenché par `vol_regime.regime == "low_vol" AND NOT expanding` (compression détectée).

---

### 4.2 Virgin POC

**Fichier** : `virgin_poc_strategy.py`
**Concept** : Market Profile — Point of Control (POC) = niveau de prix à fort volume institutionnel. "Virgin" = jamais retesté depuis la création.

**Algorithme** :
1. Divise le range de chaque session en 100 buckets de prix
2. Distribue le volume sur les buckets couverts par chaque barre
3. POC = centre du bucket à volume maximum
4. Filtre "Virgin" : aucune barre postérieure n'a touché ±10%×ATR autour du POC

**Entrée** :
- POC sous le prix actuel et à `0.05–0.5×ATR` → support → BUY
- POC au-dessus → résistance → SELL
- Cluster de VPOCs → bonus confidence

---

## 5. Stratégies quantitatives

### 5.1 Momentum (SMA/ALMA)

**Fichier** : `momentum_strategy.py`
**Concept** : suivi de tendance via croisement de moyennes mobiles.

**Signal** :
- BUY : SMA_fast > SMA_slow (croisement haussier)
- SELL : SMA_fast < SMA_slow (croisement baissier)
- Confirmation : `EMA50 > EMA200` pour BUY (tendance longue terme alignée)

**ALMA** (Arnaud Legoux Moving Average) : alternative à la SMA classique. Lissage gaussien (paramètres `ALMA_OFFSET=0.85`, `ALMA_SIGMA=6.0`) qui réduit le lag sans amplifier le bruit.

**Sizing** : ATR-based SL

---

### 5.2 Mean Reversion (Bollinger)

**Fichier** : `mean_reversion_strategy.py`
**Concept** : prix qui s'éloigne trop de sa moyenne statistique → retour attendu.

**Signal** :
- BUY : close < BB_lower (bande inférieure de Bollinger)
- SELL : close > BB_upper (bande supérieure)
- TP : bande médiane (SMA `BOLLINGER_WINDOW` barres)

**Paramètres** : fenêtre 20 barres, 2 écarts-types.

**Sizing** : fraction fixe 5% du capital (MEANREV_CAPITAL_FRACTION)

---

### 5.3 RSI Momentum

**Fichier** : `rsi_momentum_strategy.py`
**Concept** : divergences RSI + sorties de zones extrêmes.

**Signal** :
- Survente (RSI < 30) → BUY après divergence haussière détectée
- Surachat (RSI > 70) → SELL après divergence baissière
- RSI 50 Gate : BUY uniquement si RSI > 50 (principe Strauss)
- EMA filter : BUY uniquement si close > EMA_FAST

**Anti look-ahead** : le RSI est calculé sur la barre fermée [i-1], pas la barre en cours.

---

### 5.4 ROC Momentum

**Fichier** : `roc_momentum_strategy.py`
**Concept** : Rate of Change multi-fenêtres + percentile historique.

**Calcul** :
```
ROC_score = (ROC_5 + ROC_10 + ROC_20) / 3
Signal si score > 80e percentile (BUY) ou < 20e percentile (SELL)
```

**Avantage** : le percentile adapte les seuils aux conditions actuelles (pas de seuil fixe absolu).

---

### 5.5 Volatility / Options Math

**Fichier** : `volatility_strategy.py`, `options_model.py`
**Concept** : straddle synthétique basé sur la divergence entre volatilité historique et implicite (estimée via GARCH).

**Pipeline** :
1. GARCH(1,1) : estime la variance conditionnelle σ²_t
2. Black-Scholes avec σ implicite → Greeks (Δ, Γ, Θ, Vega)
3. Divergence HV/IV → direction du trade
4. Trailing stop dynamique basé sur Gamma (le Delta change vite)

**Auto-sélection** : uniquement sur `vol_spike` ou `high_vol + backwardation`.

**Sizing** : capital dédié plafonné à `VOL_MAX_CAPITAL_PCT = 1%`

---

### 5.6 Pairs Trading

**Fichier** : `pairs_trading_strategy.py`
**Concept** : arbitrage statistique — deux actifs cointégrés (XAUUSD/XAGUSD, EURUSD/GBPUSD).

**Mécanique** :
1. Test de cointégration Engle-Granger sur les `PAIRS_WINDOW` (60) derniers closes
2. Calcul du spread normalisé (Z-Score)
3. Entrée quand |Z| > `PAIRS_Z_ENTRY` (2.0) — anomalie statistique significative
4. Sortie quand |Z| < `PAIRS_Z_EXIT` (0.5) — retour à la moyenne

**Note** : actif uniquement via `run_pairs()`. Non intégré au pipeline `_auto_select`.

---

## 6. Stratégies Brooks Price Action

### 6.1 H2/L2 — Deuxième signal pullback

**Fichier** : `brooks_strategy.py > HL2Strategy`
**Mode recommandé** : intraday (M5–H1)
**Concept** : Al Brooks — entrer non pas au premier pullback (H1/L1) mais au deuxième (H2/L2), quand il est confirmé que la tendance reprend après un échec.

**Machine à états** :
```
État 0 : tendance active, cherche pullback
  → pullback détecté (EMA_reversion) → État 1 (H1/L1 potentiel)
État 1 : H1/L1 trouvé, attend confirmation
  → rebond faible (H1 échoue) → État 2 (recherche H2/L2)
État 2 : H1 a échoué, signal H2/L2
  → second pullback + reprise → SIGNAL
```

**Filtre EMA Slope** : si `EMA_SLOPE_FILTER_ENABLED`, la pente de l'EMA_FAST doit être ≥ `EMA_SLOPE_MIN_PCT` (0.015%) sur `EMA_SLOPE_LOOKBACK` (5) barres. Évite les entrées sur une EMA plate (range déguisé).

---

### 6.2 Always-In Spike

**Fichier** : `brooks_strategy.py > AlwaysInStrategy`
**Mode recommandé** : scalping M1/M5
**Concept** : impulsion institutionnelle forte → le marché est "toujours dans la tendance" (Always-In). On entre dans la direction du spike et on tient tant que le prix reste au-dessus/en dessous de la MA.

**Conditions d'entrée** :
- `SPIKE_MIN_BARS` (2) barres consécutives de tendance
- Corps ≥ `SPIKE_MIN_BODY_PCT` (60%) du range par barre
- Chevauchement entre barres ≤ `SPIKE_MAX_OVERLAP_PCT` (30%)

**Filtre EMA Slope** : même filtre que H2/L2.

---

## 7. Stratégies multi-timeframe avancées

### 7.1 Stalking Ultime H1→M1

**Fichier** : `stalking_strategy.py`
**Concept** : "Stalking" = épier le setup parfait. Le trader attend que TOUTES les conditions soient alignées avant d'entrer — comme un tireur d'élite.

**Pipeline en 6 étapes** :

#### Étape 1 — Biais H1 (TrendValidatorHTF, 5 couches)

Chaque couche scorée : 1 point si validée, 0 sinon. Minimum `STALKING_MIN_HTF_LAYERS` (3/5) pour continuer.

| Couche | Condition BUY | Condition SELL |
|--------|--------------|---------------|
| Dow Structure | HH + HL sur les derniers pivots H1 | LH + LL |
| EMA200 | close H1 > EMA200 | close H1 < EMA200 |
| EMA30/150 Golden Cross | EMA30 > EMA150 | EMA30 < EMA150 |
| RSI seuil | RSI H1 > 55 | RSI H1 < 45 |
| MACD histogram | MACD_hist H1 > 0 | MACD_hist H1 < 0 |

#### Étape 2 — Kill Zone

Si `STALKING_KILL_ZONE_REQ = True` : entrée uniquement pendant London Open (07h–10h UTC) ou NY Open (13h–16h UTC).

#### Étape 3 — Compression NR7 sur M1

La barre M1 courante doit être la plus étroite des `STALKING_NR_PERIOD` (7) dernières barres. Range ≤ `STALKING_MAX_RANGE_ATR` (0.8×) ATR.

#### Étape 4 — Brooks Signal Bar

La barre M1 avant l'entrée doit avoir un corps ≥ `STALKING_BROOKS_BODY` (50%) du range ET être directionnelle (corps aligné avec le biais H1).

#### Étape 5 — Placement de l'ordre

Entry Stop au-dessus du high (BUY) ou en dessous du low (SELL) de la barre NR7 signal.

#### Étape 6 — SL et TP

- **SL** : au-delà de l'extrême opposé de la compression + `STALKING_SL_ATR_MULT` (0.3×) ATR (micro SL M1)
- **TP** : scan des swing highs/lows H1 pour trouver un objectif structurel donnant `RR ≥ STALKING_RR_MIN` (3.0)

**Confiance** : base 0.50 + 0.06 par couche H1 validée + bonus Kill Zone/compression/RR

---

## 8. HFT Micro-Scalping

**Fichier** : `hft_strategy.py`
**Concept** : capturer des micro-inefficiences de prix sur des barres M1. Trois modes vectorisés NumPy. Kill switches automatiques. Modélisation du slippage intégrée.

> **Note importante** : cette implémentation adapte la logique HFT aux contraintes d'un broker standard (MT5/OANDA/Binance) qui fournit des données OHLCV par barres. Un vrai HFT nécessite un accès direct au carnet d'ordres (L2 WebSocket) et une infrastructure à faible latence (colocation, C++). Ce module est une approximation statistiquement robuste de ces concepts sur des barres M1.

### 8.1 Mode `momentum_ignition`

Détecte une **micro-impulsion institutionnelle** en combinant 5 filtres vectorisés :

| Filtre | Paramètre | Logique |
|--------|-----------|---------|
| Heikin-Ashi | `HFT_HA_FILTER = True` | 3 bougies HA consécutives de même couleur |
| RSI 50 Gate | `HFT_RSI50_GATE = True` | RSI(8) > 50 pour BUY, < 50 pour SELL |
| Corps barre | `HFT_MIN_BODY_PCT = 0.55` | Corps ≥ 55% du range (barre directionnelle) |
| Volume spike | `HFT_VOLUME_CONFIRM = True` | Volume ≥ 1.3× moyenne 20 barres |
| Price velocity | — | Variation 4 barres cohérente avec la direction |

**SL** : micro (0.2×ATR), **TP** : micro (0.3×ATR), ajustés si slippage l'exige.

---

### 8.2 Mode `market_making`

Simule la **capture du spread** en phase de basse volatilité :

1. Range moyen 10 barres ≤ 0.55×ATR → marché calme, spread exploitable
2. Mid-range = (max high[-20] + min low[-20]) / 2
3. Si close > mid + 0.05% → SELL (surachat micro) ; SELL → mid-range
4. Si close < mid − 0.05% → BUY (survente micro) ; BUY → mid-range
5. Profit net = demi-spread − slippage. Rejeté si ≤ 0.

---

### 8.3 Mode `statarb`

**Arbitrage statistique court terme** via Z-Score :

```
Z = (close[-1] - mean(close[-21:-1])) / std(close[-21:-1])
```

- Z > +1.8 → SELL (surachat micro → retour à la moyenne)
- Z < −1.8 → BUY (survente micro → retour à la moyenne)
- TP = mean (retour à la moyenne)

---

### 8.4 Kill switches

```python
# Mis à jour via hft_strat.update_kill_switch(trade_pnl_pct) après chaque trade
if daily_loss_pct >= HFT_KILL_DAILY_DD_PCT:   → kill_triggered = True
if consec_losses  >= HFT_KILL_CONSEC_LOSSES:  → kill_triggered = True
```

Reset via `/hft reset` ou automatiquement à minuit (drawdown journalier uniquement).

---

### 8.5 Slippage modeling

```
slippage_est  = entry_price × spread_pct × HFT_SLIPPAGE_FACTOR
min_tp_dist   = slippage_est × 2          # Aller-retour minimum
```

Tout signal dont le TP prévu est inférieur à `min_tp_dist × 1.2` est rejeté : **le trade n'est pas rentable après coûts**.

---

## 9. Couches transversales

### 9.1 Measured Move TP Engine

**Fichier** : `measured_move.py`
**Rôle** : améliore automatiquement le TP de chaque signal valide si un pattern AB=CD est détecté. Appliqué dans `_normalize()` après la génération du signal principal.

**Trois méthodes** (essayées séquentiellement — retient la meilleure RR) :

| Méthode | Concept | Calcul |
|---------|---------|--------|
| **ABCD** | Pivots A→B→C, projection D | D = C + (B−A) × `MEASURED_MOVE_FIB_EXT` |
| **Range Breakout** | Hauteur du range projetée depuis la cassure | TP = breakout + (upper - lower) |
| **Measuring Gap** | Amplitude pré-gap reportée au-delà du gap | TP = gap_top + pré-gap amplitude |

**Validation Fibonacci BC** : retracement BC entre `FIB_BC_MIN` (38.2%) et `FIB_BC_MAX` (78.6%).

**Arrondi institutionnel** (XAUUSD) : TP arrondi au ±10$ le plus proche.

**Activation** : si MM.rr > signal.rr + 0.5 → override du TP. Sinon TP original conservé.

---

### 9.2 EMA Slope Filter

**Rôle** : bloque les stratégies `hl2` et `alwaysin` si l'EMA est trop plate (range déguisé).

**Calcul** :
```
slope = (EMA[-1] - EMA[-N-1]) / EMA[-N-1] × 100   (en %)
```

**Paramètres** : lookback N = 5 barres, seuil minimum = 0.015%.

Une pente < 0.015% sur 5 barres M1 correspond à une EMA quasi-horizontale — les stratégies de suivi de tendance sur pente plate génèrent des whipsaws.

---

### 9.3 Sentiment multicouche

**Fichier** : `sentiment_strategy.py`, `ai_sentiment.py`, `ml_sentiment.py`
**Rôle** : ajuste la confidence du signal en fonction du sentiment des news financières.

| Couche | Moteur | Poids |
|--------|--------|-------|
| 1 | FinBERT (TF/PyTorch) ou Grok xAI | 45% |
| 2 | ML — RandomForest + TF-IDF | 25% |
| 3 | VADER (NLTK) | 15% |
| 4 | TextBlob | 10% |
| 5 | Keywords financiers | 5% |

**Modificateurs de confiance** :
- Sentiment aligné avec la direction → ×1.25
- Sentiment opposé → ×0.45
- Biais détecté (confirmation/recency) → avertissement

**Pondération temporelle** : les news récentes comptent plus (demi-vie 6h).

---

### 9.4 Meta-Labeling PoP

**Fichier** : `meta_labeling.py`
**Rôle** : filtre IA secondaire — prédit la Probabilité de Profit (PoP) de chaque signal avant exécution.

**Pipeline** :
1. Entraîné sur `trades_journal.csv` (trades réels avec résultats)
2. Features : direction, confidence, ATR%, spread%, heure, strategy, RSI, MACD_hist, structure
3. Modèle : Random Forest à 100 arbres
4. Si PoP < `METALABELING_POP_THRESHOLD` (0.55) → signal bloqué

**Usage** : relancer l'entraînement via `/ml retrain` après ≥ 50 trades.

---

## 10. Sélection automatique (`auto`)

En mode `ACTIVE_STRATEGY = "auto"`, TRADO suit l'arbre de décision suivant à chaque barre :

```
Priorité 0 : Gap de session → "gap"
Priorité 1 : Vol spike → "volatility"
           : High vol + backwardation → "volatility"
           : Low vol + compression → "nr7"

Priorité 2 : regime == "ranging"
  scalping / intraday :
    strong momentum → "rsimomentum"
    weak momentum   → "meanreversion"
  swing :
    → "virginpoc"

Priorité 3 : structure == "trending"
  scalping :
    strong + H1 data → "stalking" (sniper multi-TF)
    strong → "alwaysin" (spike M1)
    weak   → "rocmomentum"
  intraday :
    strong → "alwaysin"
    weak   → "hl2" (pullback H2/L2)
  swing :
    strong + métal → "momentum"
    strong         → "smc"
    weak           → "abcd"

Priorité 4 : structure == "volatile" (catch-all)
  scalping :
    strong → "smc"
    weak   → "rsimomentum"
  intraday :
    strong → "smc"
    weak   → "trap"
  swing :
    strong + métal → "smc"
    strong         → "ict"
    weak           → "trap"
```

**Cascade Fallback** (si signal invalide, mode `auto` uniquement) :

| Tendance forte | Tendance faible | Range | Volatile |
|---------------|----------------|-------|----------|
| stalking → ict → smc → alwaysin → momentum | smc → rocmomentum → abcd → priceaction | virginpoc → rsimomentum → meanreversion → priceaction | volatility → trap → nr7 → meanreversion |

**Trap counter-signal** : si toutes les stratégies de la chaîne échouent, TRADO tente un signal `trap` en sens inverse du dernier rejet (Failed Move Brooks).

---

## 11. Gestion du risque par famille

| Famille | Méthode | Règle | Paramètre |
|---------|---------|-------|-----------|
| SMC / ICT / SD / PA / ABCD / Stalking | **Livermore Scaling In** | 3 tranches 33/33/34% sur confirmation ATR | `LIVERMORE_WEIGHTS` |
| Momentum / ROC / RSI / Gap / AlwaysIn / HL2 | **ATR-based SL** | Lot = capital × risque% ÷ (ATR × mult) | `MOMENTUM_ATR_SL_MULT = 2.0` |
| Mean Reversion | **Fraction fixe** | Plafond 5% du capital | `MEANREV_CAPITAL_FRACTION` |
| Volatility / Options | **Capital dédié** | Plafond 1% du capital | `VOL_MAX_CAPITAL_PCT` |
| Pairs Trading | **Hedge Ratio** | Jambes équilibrées par cointégration | `PAIRS_USE_HEDGE_RATIO` |
| HFT | **ATR-based micro** | 0.2×ATR SL / 0.3×ATR TP | `HFT_ATR_SL_MULT`, `HFT_ATR_TP_MULT` |

**Risque par classe d'actif** :

| Classe | Paires | Risque/trade |
|--------|--------|-------------|
| Forex majeure | EURUSD, GBPUSD, USDJPY… | 1.5% |
| Forex croisée | EURJPY, GBPJPY, EURGBP… | 1.5% |
| Matières premières | XAUUSD, XAGUSD | 1.5% |
| Énergie | USOIL, UKOIL | 1.5% |
| Indices | US30, US500, NAS100 | 1.0% |
| Crypto | BTCUSD, ETHUSD | 2.0% |

---

## 12. Circuit breakers et kill switches

### Drawdown global

| Condition | Seuil | Action |
|-----------|-------|--------|
| Drawdown journalier | `MAX_DAILY_DRAWDOWN_PCT = 3.0%` | Pause jusqu'à minuit |
| Drawdown total | `MAX_TOTAL_DRAWDOWN_PCT = 10.0%` | Arrêt définitif — `/resume` requis |
| Pertes consécutives | `MAX_CONSECUTIVE_LOSSES = 3` | Arrêt — `/resume` requis |

### Kill switch HFT (local à la stratégie `hft`)

| Condition | Seuil | Action |
|-----------|-------|--------|
| DD journalier HFT | `HFT_KILL_DAILY_DD_PCT = 1.0%` | Suspend HFT uniquement |
| Pertes consécutives HFT | `HFT_KILL_CONSEC_LOSSES = 5` | Suspend HFT uniquement |

### Panic Detector

Déclenché si ≥ 2 critères parmi :
- RSI < `PANIC_RSI_THRESHOLD` (22)
- Volume ≥ `PANIC_VOL_MULT` (2.5×) moyenne
- Sentiment < `PANIC_SENTIMENT_THRESHOLD` (−0.8)

| Mode | Comportement |
|------|-------------|
| `circuit_breaker` | Arrêt immédiat + alerte Discord |
| `contrarian` | `SIGNAL_INVERT = True` pendant 20 barres |
| `off` | Détection désactivée |

### Lot Booster (circuit breaker inversé — boost conditionnel)

Multiplie le lot jusqu'à `LOT_BOOST_MULTIPLIER` (2.0×) uniquement si :
- Régime `trending` (si `LOT_BOOST_REGIME_ONLY = True`)
- Profit delta ≥ 50$ (`LOT_BOOST_PROFIT_DELTA`)
- Kelly rolling ≥ 4% (`LOT_BOOST_KELLY_MIN_PCT`)
- Drawdown journalier < 3% (`LOT_BOOST_MAX_DD_PCT`)
- Désactivé au premier trade boosté perdant (`LOT_BOOST_CIRCUIT_BREAK = True`)

---

## 13. Preset Omega — ICT × SMC Liquidité Institutionnelle

Le preset `omega` est la combinaison la plus avancée de TRADO. Il ne cherche pas des formes géométriques mais des **relais de liquidité** : les zones exactes où les institutions injectent ou retirent leur capital.

### Triptyque institutionnel

```
1. Balayage de liquidité (Liquidity Sweep)
   ↓ Prix chasse les stops retail au-dessus d'un EQH ou en dessous d'un EQL
   ↓ Détecté par detect_liquidity_sweep() → bullish_sweep | bearish_sweep

2. Rupture de structure confirmée (BOS/CHOCH + Volume ≥ 2×)
   ↓ detect_bos_choch() + gate SMC_BOS_VOL_MULT = 2.0
   ↓ Le volume spike valide que c'est un mouvement institutionnel, pas du bruit

3. Zone de rebond institutionnelle (OB fresh ou FVG)
   ↓ SMC_OB_FRESH_ONLY = True → seuls les blocs non testés sont sélectionnés
   ↓ ICT_OTE_REQUIRES_SWEEP = True → OTE Fib 62-79% conditionné au sweep préalable
```

### Paramètres clés

| Paramètre | Valeur | Rôle |
|-----------|--------|------|
| `ACTIVE_STRATEGY` | `"smc"` | SMC comme moteur primaire |
| `SMC_OB_FRESH_ONLY` | `True` | OBs déjà testés exclus (liquidité épuisée) |
| `SMC_BOS_VOL_MULT` | `2.0` | BOS/CHOCH exige volume ≥ 2× moyenne |
| `ICT_OTE_REQUIRES_SWEEP` | `True` | Sweep obligatoire avant entrée OTE |
| `TIMING_KILL_ZONE_ENABLED` | `True` | Kill Zones Londres 07-10h / NY 13-16h UTC |
| `REJECTION_RECYCLER_ENABLED` | `True` | PoP < 0.30 → trade le stop hunt inverse |
| `LIVERMORE_ENABLED` | `True` | Scaling 33% / 33% / 34% sur 3 tranches |
| `LIVERMORE_TRANCHE2_ATR` | `0.5` | Tranche 2 après ≥ 0.5×ATR de profit confirmé |
| `LIVERMORE_TRANCHE3_ATR` | `1.0` | Tranche 3 après ≥ 1.0×ATR de profit confirmé |
| `CPO_ENABLED` | `True` | TP adaptatif GradientBoosting par trade |
| `METALABELING_ENABLED` | `True` | Filtre PoP MetaLabeler ≥ 0.55 |
| `MEASURED_MOVE_ENABLED` | `True` | Projection AB=CD pour TP institutionnel |
| `DEFAULT_RISK_PERCENT` | `1.0` | Risque de base 1% du capital |
| `MAX_RISK_PERCENT` | `2.0` | Cap 2% sur setups haute confluence |
| `MIN_RISK_REWARD` | `2.0` | RR minimum exigé |

### Flux d'exécution Omega

```
Signal SMC (sweep + BOS vol ×2 + OB fresh)
     ↓
Kill Zone active ? (Londres 07-10h / NY 13-16h)
     ↓
MetaLabeler PoP ≥ 0.55 ?
  ├── PoP < 0.30 → SIGNAL_INVERT_IA → trade le stop hunt opposé
  └── PoP ≥ 0.55 → signal validé
     ↓
CPO prédit le TP optimal
     ↓
Livermore Tranche 1 (33% du lot)
     ↓ + 0.5×ATR de profit
Livermore Tranche 2 (+ 33%)
     ↓ + 1.0×ATR de profit
Livermore Tranche 3 (+ 34%)
```

### Activation

```bash
# Discord
/preset omega

# API REST
POST /command  →  { "action": "apply_preset", "params": { "preset": "omega" } }
```

---

*Document généré — TRADO v3 — 2026-04-21*
