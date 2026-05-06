# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the bot

```bash
# Create and activate virtual environment
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # Linux/Mac

# Install dependencies
pip install -r requirements.txt

# Post-install: download VADER lexicon
python -c "import nltk; nltk.download('vader_lexicon')"

# Launch
python bot.py
```

The bot requires a `.env` file (never versioned) with at minimum `DISCORD_BOT_TOKEN` and `DISCORD_GUILD_ID`. For MT5: also set `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`.

Optional AI layers:
```bash
pip install transformers torch   # FinBERT local (couche sentiment 1)
pip install MetaTrader5          # Windows only, if BROKER=mt5
```

## Architecture

```
bot.py (TradingBot)
 ├── strategy_engine.py    — Dispatches to one of 17 strategies, applies 3 anti-overtrading gates
 ├── market_analysis.py    — Technical indicators (EMA, RSI, ATR, MACD, HMA, KAMA, VWAP)
 ├── risk_management.py    — Adaptive sizing: Livermore scaling-in / ATR-based / fixed fraction
 ├── trade_executor.py     — Broker abstraction: demo | MT5 | Binance | OANDA
 ├── performance_tracker.py— Writes trades_journal.csv, computes IC / IR / VaR 95% / Sharpe / PSR
 ├── discord_interface.py  — 55 slash commands, all bot control goes through here
 ├── news_filter.py        — Pauses trading around economic announcements
 ├── panic_detector.py     — Market panic detection → circuit_breaker or contrarian mode
 ├── timing_filter.py      — Kill Zones, RSI50 gate, multi-timeframe bias
 ├── backtester.py         — Walk-forward + single backtest
 ├── optimizer.py          — Grid / Random / Genetic algorithm on strategy params
 ├── meta_labeling.py      — RandomForest secondary filter (PoP — Probability of Profit)
 ├── market_regime.py      — RegimeState detection used by auto-strategy selection
 ├── cpo.py                — Conditional Parameter Optimization: ML-predicted dynamic TP
 ├── gold_seasonality.py   — Gold seasonality filter (Strauss / Larry Williams)
 ├── presets.py            — 8 ready-to-apply trading configuration presets
 └── analyse_journal.py    — Journal analysis & reporting (used by /rapport)
```

### Strategy files (17 strategies)

Each strategy is a standalone module that returns a signal dict. All are wired into `strategy_engine.py`:

| File | Strategy key |
|------|-------------|
| `smc_strategy.py` | `smc` |
| `ict_strategy.py` | `ict` |
| `supply_demand_strategy.py` | `supplydemand` |
| `price_action_strategy.py` | `priceaction` |
| `momentum_strategy.py` | `momentum` |
| `mean_reversion_strategy.py` | `meanreversion` |
| `rsi_momentum_strategy.py` | `rsimomentum` |
| `roc_momentum_strategy.py` | `rocmomentum` |
| `volatility_strategy.py` | `volatility` |
| `abcd_strategy.py` | `abcd` |
| `gap_strategy.py` | `gap` |
| `trap_strategy.py` | `trap` |
| `nr7_strategy.py` | `nr7` |
| `virgin_poc_strategy.py` | `virginpoc` |
| `brooks_strategy.py` | `hl2`, `alwaysin` |
| `stalking_strategy.py` | `stalking` |
| `hft_strategy.py` | `hft` |

The `auto` mode in `strategy_engine.py` selects among these based on `MarketRegimeDetector` output and GARCH volatility.

### Signal flow

1. `bot.py` calls `strategy_engine.analyze(pair, df, df_h1)` per pair in its async loop
2. `strategy_engine._normalize()` applies the 3 universal gates (Volume Spike, VWAP, min confluences) — bypassed in `QUANT_MODE`
3. `panic_detector.py` is evaluated first; if panic triggered, signal is blocked (circuit_breaker) or inverted (contrarian)
4. `meta_labeling.py` applies PoP filter if `ML_FILTER_ENABLED`
5. `timing_filter.py` gates on Kill Zones / RSI50 / MTF bias
6. `risk_management.py` computes lot size
7. `trade_executor.py` sends the order to the broker

### Sentiment pipeline (5 layers, `sentiment_strategy.py`)

Layer 1 → FinBERT or Grok (45%) → Layer 2 ML RandomForest TF-IDF (25%) → Layer 3 VADER (15%) → Layer 4 TextBlob (10%) → Layer 5 keywords (5%). Weighted by exponential time decay (half-life = `SENTIMENT_HALF_LIFE_HOURS`).

## Configuration (`config.py`)

All runtime parameters live in `config.py` and are overridden by slash commands which mutate the module-level variables at runtime (no restart needed). Key variables:

- `BROKER` — `"demo"` | `"mt5"` | `"binance"` | `"oanda"`
- `BOT_VERSION` — determines which Discord channel to post to (`"og"`, `"v2"`, `"v3"`)
- `ACTIVE_PAIRS` — list of symbols the bot scans
- `QUANT_MODE` — disables the 3 anti-overtrading gates when `True`
- `PANIC_MODE` — `"circuit_breaker"` | `"contrarian"` | `"off"`
- `SIGNAL_INVERT` — flips BUY↔SELL when `True` (used by contrarian panic mode)
- `ALPHA_MODE` — ultra-fast micro-scalping mode (sub-20s trades, absolute USD target per trade)
  - `ALPHA_TARGET_USD` — profit target in $ per trade (default 7.5)
  - `ALPHA_MAX_DURATION_SEC` — force-close after N seconds (default 20)
  - `ALPHA_SL_ATR_MULT` — SL width for standard pairs: `ATR × 3.0` (crash protection, not normal exit)
  - `ALPHA_VOLATILE_PAIRS` — set of pairs with extra-wide SL (`{"XAUUSD","XAGUSD","GBPNZD","BTCUSD"}`)
  - `ALPHA_VOLATILE_SL_ATR_MULT` — SL for volatile pairs: `ATR × 5.0`; lot recalculated after SL is set
  - `ALPHA_BREAKEVEN_ATR_MULT` — BE threshold: move SL to entry once profit ≥ ATR × 0.8 (standard)
  - `ALPHA_VOLATILE_BE_ATR_MULT` — BE threshold for volatile pairs: ATR × 1.5
  - `ALPHA_TRAIL_PHASE_1/2_PCT` — elapsed-time thresholds for the 3-phase progressive trailing (0.40 / 0.75)
  - `ALPHA_TRAIL_EARLY/MID/LATE_MULT` — ATR multipliers per phase (0.80 / 0.35 / 0.12)
- `CRYPTO_FLOW_PAIR_STRATEGY` — dict mapping each crypto pair to `(primary_strategy, fallback_strategy)`
  - `CRYPTO_FLOW_HTF_MIN_LAYERS` — minimum H1 TrendValidatorHTF score to allow entry (default 3)
  - `CRYPTO_FLOW_MM_ATR_MAX` — ATR% ceiling for ADA/DOT/MATIC market-making; degrades to meanreversion above it

## Persistent files (generated at runtime)

| File | Purpose |
|------|---------|
| `bot.log` | UTF-8 event log |
| `trades_journal.csv` | Trade history (written by `performance_tracker.py`) |
| `performance_stats.json` | Win rate, Sharpe, IC, IR, VaR — persisted across restarts |
| `ml_sentiment_model.pkl` | Trained ML sentiment model (auto-generated) |
| `ml_metalabel_model.pkl` | Trained MetaLabeler PoP model (auto-generated) |
| `cpo_model.pkl` | Trained CPO model for dynamic TP prediction (auto-generated) |
| `rapport_journal.md` | Last trade journal report generated by `/rapport` |

## Key conventions

- Discord slash commands in `discord_interface.py` mutate `config.*` globals directly to change bot behaviour at runtime — there is no separate state file.
- All broker interactions are abstracted behind `TradeExecutor`; new brokers are added by extending `trade_executor.py`.
- Strategies return `None` (no signal) or a dict with at minimum `{"signal": "BUY"|"SELL", "sl": float, "tp": float, "confluences": int}`.
- The `measured_move.py` engine overrides strategy TP targets when `MEASURED_MOVE_ENABLED = True`.
- `stalking_strategy.py` requires H1 OHLCV data passed as `df_h1`; most other strategies only need the primary timeframe `df`.
