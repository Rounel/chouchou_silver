"""
compare_pairs.py
Compare la volatilité (ATR%) des paires configurées.
Usage : python compare_pairs.py
"""
import numpy as np
import pandas as pd
from datetime import datetime, timezone
from market_analysis import MarketAnalyzer
import config


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def generate_data(pair: str, bars: int = 200) -> pd.DataFrame:
    """Données synthétiques (remplacer par données broker si connecté)."""
    base_prices = {
        "BTCUSD": 65000.0, "XAUUSD": 2300.0,
        "EURUSD": 1.0850,  "GBPUSD": 1.2700, "XAGUSD": 29.0,
    }
    np.random.seed(hash(pair) % (2**32))
    base = base_prices.get(pair, 1.0)
    returns = np.random.normal(0, 0.001, bars)
    closes = base * np.cumprod(1 + returns)
    highs = closes * (1 + np.abs(np.random.normal(0, 0.0005, bars)))
    lows  = closes * (1 - np.abs(np.random.normal(0, 0.0005, bars)))
    opens = np.roll(closes, 1); opens[0] = closes[0]
    return pd.DataFrame({
        'time':   pd.date_range(end=utcnow(), periods=bars, freq='1h'),
        'open': opens, 'high': highs, 'low': lows,
        'close': closes, 'volume': np.random.randint(100, 10000, bars).astype(float),
    })


analyzer = MarketAnalyzer()
results = []

for pair in config.DEFAULT_PAIRS:
    df = generate_data(pair)
    cond = analyzer.analyze(df)
    price = df['close'].iloc[-1]
    atr_pct = cond.volatility / price * 100
    results.append({
        "Paire":    pair,
        "ATR":      round(cond.volatility, 5),
        "ATR%":     round(atr_pct, 4),
        "Trend":    cond.trend,
        "Regime":   cond.regime,
        "Momentum": cond.momentum,
    })

df_res = pd.DataFrame(results).sort_values("ATR%", ascending=False)
print("\n=== Comparaison Volatilité (ATR%) ===\n")
print(df_res.to_string(index=False))
print("\n=> Plus l'ATR% est élevé, plus la paire est volatile.\n")
