# Stratégie Price Action — TRADO v2

## Vue d'ensemble

La stratégie Price Action (PA) trade **sans indicateur de momentum** comme pilote principal. Elle lit directement la structure du marché : niveaux clés, patterns de bougies, breakouts. Les indicateurs (EMA, RSI) ne servent que de **filtre de confluence**, pas de signal d'entrée.

---

## 1. Niveaux Support / Résistance

### Méthode : clustering de prix

Le bot scanne les `high` et `low` de toutes les bougies de la fenêtre historique et **regroupe les prix proches** (tolérance : 0.1% par défaut). Un niveau est retenu si **au moins 3 prix distincts** s'y sont touchés.

```
Tolerance : |p1 - p2| / p1 < 0.001  (0.1%)
Force     : min(1.0, nb_touches / 10)
```

- **Support** : niveau en-dessous du prix actuel
- **Resistance** : niveau au-dessus du prix actuel
- Maximum **10 niveaux** conserves, tries par force decroissante

> Un niveau avec 8 touches a une force de 0.8 — considere comme institutionnel.

---

## 2. Patterns de bougies

Detectes sur les **3 dernieres bougies**. Chaque pattern a une direction et une force associees.

| Pattern | Direction | Force | Condition |
|---|---|---|---|
| **Pin Bar haussier** | Buy | 0.80 | Meche basse > corps x2.5 ET meche basse > meche haute x2 |
| **Pin Bar baissier** | Sell | 0.80 | Meche haute > corps x2.5 ET meche haute > meche basse x2 |
| **Bullish Engulfing** | Buy | 0.70 | Bougie haussiere englobe entierement la bougie baissiere precedente |
| **Bearish Engulfing** | Sell | 0.70 | Bougie baissiere englobe entierement la bougie haussiere precedente |
| **Hammer** | Buy | 0.65 | Meche basse > corps x1.5, bougie haussiere, meche haute < corps x0.5 |
| **Shooting Star** | Sell | 0.65 | Meche haute > corps x1.5, bougie baissiere, meche basse < corps x0.5 |
| **Inside Bar** | Herite du parent | 0.50 | High < High[i-1] ET Low > Low[i-1] |
| **Doji** | Neutre | 0.30 | Corps < 10% de la range totale (indecision) |

### Schemas visuels

```
Pin Bar haussier        Pin Bar baissier        Bullish Engulfing
     |                      ███                   |    ███
     |                      ███                   ███  ███
    ███                      |                    ███  ███
     |                       |                    ███
```

```
Hammer                  Shooting Star           Inside Bar
    ███                     |                   ████
    ███                     |                    ██   <- contenu dans la precedente
     |                     ███
     |                     ███
```

---

## 3. Logique de signal — Priorite des setups

Les setups sont evalues dans l'ordre suivant. Le premier valide est retenu.

### Setup 1 — Pattern sur niveau cle *(priorite maximale)*

Condition : un pattern de bougie apparait **a moins de 0.3% d'un niveau S/R**.

```
|close - level.price| / level.price < 0.003
```

- Pin Bar / Engulfing sur un support → **Buy**
- Pin Bar / Engulfing sur une resistance → **Sell**

```
Resistance ─────────────────────────────
              Bearish Engulfing ici
              = signal SELL
              ↓
         prix actuel

Support  ─────────────────────────────
              Bullish Pin Bar ici
              = signal BUY
              ↑
         prix actuel
```

C'est le setup le plus fiable car il combine **structure de marche** (niveau) et **rejet de prix** (pattern).

---

### Setup 2 — Breakout / Retest

Detecte sur les niveaux S/R identifies.

| Type | Condition |
|---|---|
| **Bullish Breakout** | `close[i-1] < resistance` ET `close[i] > resistance` |
| **Bullish Retest** | Prix revient tester la resistance cassee par en-dessus (< 0.2% du niveau) |
| **Bearish Breakout** | `close[i-1] > support` ET `close[i] < support` |
| **Bearish Retest** | Prix revient tester le support casse par en-dessous (< 0.2% du niveau) |

```
Resistance ──────────────────────────────────────
                        ↑ Breakout     ← Retest (entree ideale)
                        |              |
────────────────────────┘              └─────────
```

> Le retest est souvent l'entree la plus precise : le niveau rompu devient son inverse
> (ex-resistance → nouveau support).

---

### Setup 3 — Continuation de tendance *(fallback)*

Active uniquement si aucun des setups precedents n'est valide, et que la tendance est etablie.

**Buy (trend haussier)**
- Trend = `bullish` (detecte par MarketAnalyzer)
- RSI < 60 (pas surachete)
- Prix au-dessus de l'EMA200
- Prix dans un rayon de **0.2% de l'EMA50** (pullback)

**Sell (trend baissier)**
- Trend = `bearish`
- RSI > 40 (pas survendu)
- Prix en-dessous de l'EMA200
- Prix dans un rayon de **0.2% de l'EMA50** (pullback)

```
EMA200 ────────────────────────────────────────  (filtre directionnel)

         /\/\   <- prix
EMA50  ─────────────────────────────────────────
              ↑ Pullback vers EMA50 = entree en continuation
```

---

## 4. Stop Loss et Take Profit

### Stop Loss — structurel

Le SL est positionne **au-dela du dernier swing** dans la direction opposee au trade,
avec un buffer de `ATR x 0.3`.

```
# Buy
SL = dernier swing low sous l'entree  -  ATR x 0.3

# Sell
SL = dernier swing high sur l'entree  +  ATR x 0.3
```

Si aucun swing n'est disponible : `SL = entree +/- ATR x 1.5` (fallback).

### Take Profit — RR fixe 2.5:1

```
TP = entree + |entree - SL| x 2.5   (buy)
TP = entree - |SL - entree| x 2.5   (sell)
```

```
TP  ────────────────────────────────  +2.5R
                                       ^
                                       |  2.5R
                                       |
Entree ─────────────────────────────  0
                                       |  1R
                                       v
SL  ────────────────────────────────  -1R
```

> En **QUANT_MODE** actif (config actuelle), le TP est recalcule pour correspondre
> a `QUANT_TP_PCT`% du capital. Le SL structurel est conserve mais plafonne
> a `QUANT_SL_PCT`% du capital.

---

## 5. Score de confiance

```
confidence = min(1.0, nb_confluences x 0.22 + force_pattern x 0.3)
```

| Exemple | Calcul | Score |
|---|---|---|
| 1 confluence, pas de pattern | 1 x 0.22 | 0.22 |
| 2 confluences + Pin Bar (0.80) | 2 x 0.22 + 0.80 x 0.3 | 0.68 |
| 3 confluences + Engulfing (0.70) | 3 x 0.22 + 0.70 x 0.3 | 0.87 |
| 4 confluences + Pin Bar (0.80) | 4 x 0.22 + 0.80 x 0.3 | 1.00 (cap) |

---

## 6. Confluences prises en compte

Le bot ajoute automatiquement les elements suivants a la liste de confluence :

| Element | Exemple |
|---|---|
| Pattern + niveau | `Pin Bar sur support @ 3285.000` |
| Force du niveau | `Force niveau : 7 touches` |
| Position EMA200 | `Au-dessus EMA200` / `En dessous EMA200` |
| Breakout detecte | `Breakout haussier @ 3290.000` |
| Pattern seul | `Pattern : Bullish Engulfing (force=0.70)` |

---

## 7. Ce que la strategie NE fait PAS

- Elle ne trade pas les croisements de moyennes mobiles
- Elle n'utilise pas le RSI comme signal d'entree (filtre uniquement)
- Elle ne prend pas de trade en l'absence de niveau S/R ou de pattern valide
- Elle ne trade pas contre la structure (pas de vente sur support sans pattern de rejet)
- Elle ne genere pas de signal sur Doji seul (force trop faible, direction neutre)

---

## 8. Parametres configurables

| Parametre | Valeur actuelle | Role |
|---|---|---|
| `tolerance_pct` | 0.001 | Tolerance clustering S/R (0.1%) |
| `EMA_FAST` (`EMA50`) | 30 | EMA rapide — pullback et continuation |
| `EMA_SLOW` (`EMA200`) | 150 | EMA lente — filtre directionnel |
| `ATR_PERIOD` | 14 | Periode ATR — buffer SL |
| `MIN_RISK_REWARD` | 2.0 | RR minimum valide par le risk manager |
| `QUANT_TP_PCT` | 0.2% | TP cible en % du capital (QUANT_MODE) |
| `QUANT_SL_PCT` | 0.3% | Cap SL en % du capital (QUANT_MODE) |

---

## 9. Activer la strategie

Via Discord :
```
/strategy priceaction
```

Via `config.py` :
```python
ACTIVE_STRATEGY = "priceaction"
```

---

## 10. Note sur les performances

> Backtest global (M5, toutes paires, 1000 barres) : PF moyen = 0.23 sur 1757 trades.

La strategie genere beaucoup de signaux sur M5 car les niveaux S/R et les patterns
n'ont pas assez de poids sur des bougies de 5 minutes.

**Recommandation** : utiliser Price Action sur **H1 ou H4** ou les niveaux sont formes
par des sessions completes et les patterns ont une signification institutionnelle reelle.
Sur ces timeframes, les niveaux avec 3+ touches representent de vrais zones d'interet.
