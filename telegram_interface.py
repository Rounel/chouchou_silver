"""
telegram_interface.py
Interface Telegram complète.
Toutes les commandes et notifications.
"""

import logging
from typing import Optional
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes, MessageHandler, filters
)
from telegram.constants import ParseMode

import config

logger = logging.getLogger(__name__)


class TelegramInterface:
    """Gère toutes les interactions Telegram avec le bot."""

    def __init__(self, bot_controller):
        self.bot = bot_controller
        self.app: Optional[Application] = None

    # ──────────────────────────────────────────
    # SETUP
    # ──────────────────────────────────────────

    def setup(self, token: str, post_init=None):
        builder = Application.builder().token(token)
        if post_init:
            builder = builder.post_init(post_init)
        self.app = builder.build()
        self._register_handlers()
        return self

    def _register_handlers(self):
        cmds = [
            ("start",         self.cmd_start),
            ("stop",          self.cmd_stop),
            ("status",        self.cmd_status),
            ("balance",       self.cmd_balance),
            ("profit",        self.cmd_profit),
            ("dashboard",     self.cmd_dashboard),
            ("mode_scalping", self.cmd_mode_scalping),
            ("mode_intraday", self.cmd_mode_intraday),
            ("mode_swing",    self.cmd_mode_swing),
            ("risk",          self.cmd_risk),
            ("pair",          self.cmd_pair),
            ("pairs",         self.cmd_pairs),
            ("timeframe",     self.cmd_timeframe),
            ("news",          self.cmd_news),
            ("strategy",      self.cmd_strategy),
            ("backtest",      self.cmd_backtest),
            ("backtestall",   self.cmd_backtest_global),
            ("optimize",      self.cmd_optimize),
            ("ml",            self.cmd_ml),
            ("walkforward",   self.cmd_walkforward),
            ("volatility",    self.cmd_volatility),
            ("greeks",        self.cmd_greeks),
            ("trades",        self.cmd_trades),
            ("stats",         self.cmd_stats),
            ("weekly",        self.cmd_weekly),
            ("help",          self.cmd_help),
            ("resume",        self.cmd_resume),
        ]
        for name, handler in cmds:
            self.app.add_handler(CommandHandler(name, handler))

        self.app.add_handler(CallbackQueryHandler(self.handle_callback))

    def run(self):
        logger.info("[Telegram] Bot démarré — polling...")
        self.app.run_polling(drop_pending_updates=True)

    # ──────────────────────────────────────────
    # VÉRIFICATION ACCÈS
    # ──────────────────────────────────────────

    def _is_authorized(self, update: Update) -> bool:
        chat_id = str(update.effective_chat.id)
        allowed = str(config.TELEGRAM_CHAT_ID)
        if allowed and chat_id != allowed:
            logger.warning(f"Accès refusé : {chat_id}")
            return False
        return True

    async def _unauthorized(self, update: Update):
        await update.message.reply_text("⛔ Accès non autorisé.")

    # ──────────────────────────────────────────
    # COMMANDES
    # ──────────────────────────────────────────

    async def cmd_start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        result, _ = self.bot.start()
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📊 Dashboard", callback_data="dashboard"),
             InlineKeyboardButton("⚖️ Balance", callback_data="balance")],
            [InlineKeyboardButton("📈 Stats", callback_data="stats"),
             InlineKeyboardButton("📰 News", callback_data="news_status")],
            [InlineKeyboardButton("⏹ Stop", callback_data="stop")],
        ])
        await update.message.reply_text(
            f"🤖 *Bot de trading démarré !*\n\n{result}",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=kb
        )

    async def cmd_stop(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        result = self.bot.stop()
        await update.message.reply_text(f"⏹ *Bot arrêté.*\n{result}", parse_mode=ParseMode.MARKDOWN)

    async def cmd_resume(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        self.bot.risk_manager.resume()
        await update.message.reply_text("▶️ *Bot réactivé manuellement.*", parse_mode=ParseMode.MARKDOWN)

    async def cmd_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        status = self.bot.get_status()
        await update.message.reply_text(status, parse_mode=ParseMode.MARKDOWN)

    async def cmd_balance(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        balance = self.bot.executor.get_balance()
        await update.message.reply_text(
            f"💰 *Balance actuelle :* `{balance:.2f}$`",
            parse_mode=ParseMode.MARKDOWN
        )

    async def cmd_profit(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        msg = self.bot.tracker.format_daily_summary()
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def cmd_dashboard(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        msg = self.bot.get_dashboard()
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def cmd_mode_scalping(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        self.bot.engine.set_mode("scalping")
        self.bot.active_timeframe = "M5"
        await update.message.reply_text("⚡ *Mode SCALPING activé* (M5)", parse_mode=ParseMode.MARKDOWN)

    async def cmd_mode_intraday(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        self.bot.engine.set_mode("intraday")
        self.bot.active_timeframe = "H1"
        await update.message.reply_text("📊 *Mode INTRADAY activé* (H1)", parse_mode=ParseMode.MARKDOWN)

    async def cmd_mode_swing(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        self.bot.engine.set_mode("swing")
        self.bot.active_timeframe = "H4"
        await update.message.reply_text("🌊 *Mode SWING activé* (H4)", parse_mode=ParseMode.MARKDOWN)

    async def cmd_risk(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args
        if not args:
            await update.message.reply_text(
                f"⚖️ Risque actuel : `{self.bot.risk_manager.risk_pct}%`\n"
                f"Usage : `/risk 0.5` (0.1% — {config.MAX_RISK_PERCENT}%)",
                parse_mode=ParseMode.MARKDOWN
            )
            return
        try:
            pct = float(args[0].replace("%", ""))
            if self.bot.risk_manager.set_risk(pct):
                await update.message.reply_text(
                    f"✅ Risque mis à jour : `{pct}%` par trade",
                    parse_mode=ParseMode.MARKDOWN
                )
            else:
                await update.message.reply_text(
                    f"❌ Valeur invalide. Min 0.1% — Max {config.MAX_RISK_PERCENT}%"
                )
        except (ValueError, IndexError):
            await update.message.reply_text("❌ Usage : `/risk 0.5`", parse_mode=ParseMode.MARKDOWN)

    async def cmd_pairs(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """Affiche les paires actives avec boutons pour en ajouter/supprimer."""
        if not self._is_authorized(update): return await self._unauthorized(update)
        active = self.bot.active_pairs
        lines = [f"💱 *Paires actives* ({len(active)}/{self.bot.max_open_pairs}) :"]
        for p in active:
            lines.append(f"  • `{p}`")
        if not active:
            lines.append("  _(aucune)_")

        # Boutons : ajouter les paires non actives, retirer les actives
        add_btns = [
            InlineKeyboardButton(f"➕ {p}", callback_data=f"pair_add_{p}")
            for p in config.DEFAULT_PAIRS if p not in active
        ]
        rm_btns = [
            InlineKeyboardButton(f"➖ {p}", callback_data=f"pair_rm_{p}")
            for p in active
        ]
        keyboard = []
        # Regrouper par lignes de 2
        for i in range(0, len(add_btns), 2):
            keyboard.append(add_btns[i:i+2])
        for i in range(0, len(rm_btns), 2):
            keyboard.append(rm_btns[i:i+2])

        kb = InlineKeyboardMarkup(keyboard) if keyboard else None
        await update.message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=kb,
        )

    async def cmd_pair(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """Ajoute ou retire une paire de la liste active. Usage : /pair add XAUUSD | /pair remove XAUUSD"""
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args
        if not args:
            await self.cmd_pairs(update, ctx)
            return

        if len(args) == 1:
            # Rétrocompat : /pair XAUUSD → ajoute la paire
            action, pair = "add", args[0].upper()
        elif len(args) == 2:
            action, pair = args[0].lower(), args[1].upper()
        else:
            await update.message.reply_text(
                "❌ Usage : `/pair add XAUUSD` ou `/pair remove XAUUSD`",
                parse_mode=ParseMode.MARKDOWN
            )
            return

        if pair not in config.ASSET_CONFIG:
            await update.message.reply_text(f"❌ Paire inconnue : `{pair}`", parse_mode=ParseMode.MARKDOWN)
            return

        if config.SILVER_MODE_ENABLED:
            pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
            self.bot.active_pairs = [pair]
            config.ACTIVE_PAIRS = [pair]
            await update.message.reply_text(
                f"ℹ️ Silver Mode actif : seule paire autorisée `{pair}`.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        if action == "add":
            if pair in self.bot.active_pairs:
                await update.message.reply_text(f"ℹ️ `{pair}` est déjà active.", parse_mode=ParseMode.MARKDOWN)
            elif len(self.bot.active_pairs) >= self.bot.max_open_pairs:
                await update.message.reply_text(
                    f"❌ Maximum {self.bot.max_open_pairs} paires atteint. Retirez-en une d'abord.",
                    parse_mode=ParseMode.MARKDOWN
                )
            else:
                self.bot.active_pairs.append(pair)
                pairs_str = ", ".join(self.bot.active_pairs)
                await update.message.reply_text(
                    f"✅ `{pair}` ajoutée. Paires actives : `{pairs_str}`",
                    parse_mode=ParseMode.MARKDOWN
                )
        elif action in ("remove", "rm"):
            if pair not in self.bot.active_pairs:
                await update.message.reply_text(f"ℹ️ `{pair}` n'est pas active.", parse_mode=ParseMode.MARKDOWN)
            else:
                self.bot.active_pairs.remove(pair)
                pairs_str = ", ".join(self.bot.active_pairs) if self.bot.active_pairs else "Aucune"
                await update.message.reply_text(
                    f"✅ `{pair}` retirée. Paires actives : `{pairs_str}`",
                    parse_mode=ParseMode.MARKDOWN
                )
        else:
            await update.message.reply_text(
                "❌ Action inconnue. Utilisez `add` ou `remove`.",
                parse_mode=ParseMode.MARKDOWN
            )

    async def cmd_timeframe(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args
        if not args:
            await update.message.reply_text(
                "⏱ Usage : `/timeframe M1` | M5 | M15 | H1 | H4 | D1",
                parse_mode=ParseMode.MARKDOWN
            )
            return
        tf = args[0].upper()
        self.bot.active_timeframe = tf
        await update.message.reply_text(f"✅ Timeframe : `{tf}`", parse_mode=ParseMode.MARKDOWN)

    async def cmd_news(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args
        if args and args[0].lower() == "off":
            self.bot.news_filter.enabled = False
            await update.message.reply_text("📴 Filtre news *désactivé*.", parse_mode=ParseMode.MARKDOWN)
        elif args and args[0].lower() == "on":
            self.bot.news_filter.enabled = True
            await update.message.reply_text("📰 Filtre news *activé*.", parse_mode=ParseMode.MARKDOWN)
        else:
            msg = self.bot.news_filter.format_upcoming()
            await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def cmd_strategy(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args
        strategies = {
            "smc":           "Smart Money Concepts",
            "ict":           "ICT Concepts",
            "supplydemand":  "Supply & Demand",
            "priceaction":   "Price Action",
            "momentum":      "Momentum (ALMA/SMA)",
            "meanreversion": "Mean Reversion (BB)",
            "rsimomentum":   "RSI Momentum",
            "rocmomentum":   "ROC Momentum",
            "volatility":    "Volatilité (GARCH)",
            "abcd":          "Pattern ABCD",
            "gap":           "Gap + ATR",
            "pairs":         "Pairs Trading",
            "auto":          "Auto (adaptatif)",
        }
        if not args:
            # Affichage en grille 2 colonnes
            items = list(strategies.items())
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton(v, callback_data=f"strat_{k}")
                 for k, v in items[i:i+2]]
                for i in range(0, len(items), 2)
            ])
            active = self.bot.engine.active_strategy
            await update.message.reply_text(
                f"🎯 Stratégie active : `{strategies.get(active, active)}`\n\nChoisir :",
                parse_mode=ParseMode.MARKDOWN, reply_markup=kb
            )
            return
        strat = args[0].lower()
        if self.bot.engine.set_strategy(strat):
            label = strategies.get(strat, strat)
            extra = ""
            if strat == "pairs" and len(self.bot.active_pairs) < 2:
                extra = "\n⚠️ Le pairs trading nécessite au moins 2 paires actives (`/pairs`)."
            await update.message.reply_text(
                f"✅ Stratégie : `{label}`{extra}",
                parse_mode=ParseMode.MARKDOWN
            )
        else:
            await update.message.reply_text(
                f"❌ Stratégie inconnue : `{strat}`\n"
                f"Disponibles : {', '.join(strategies.keys())}",
                parse_mode=ParseMode.MARKDOWN
            )

    async def cmd_volatility(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /volatility [pair]  — Analyse complète HV + GARCH + régime + straddle
        """
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args or []
        pair = args[0].upper() if args else (
            self.bot.active_pairs[0] if self.bot.active_pairs else "XAUUSD"
        )
        await update.message.reply_text(
            f"⏳ Analyse volatilité `{pair}`...", parse_mode=ParseMode.MARKDOWN
        )
        loop   = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None, lambda: self._run_volatility_report(pair)
        )
        await update.message.reply_text(result, parse_mode=ParseMode.MARKDOWN)

    def _run_volatility_report(self, pair: str) -> str:
        try:
            df = self.bot.get_market_data(pair, self.bot.active_timeframe, bars=100)
            if df is None or len(df) < 30:
                return "❌ Données insuffisantes pour l'analyse."

            model    = self.bot.engine.options_model
            regime   = model.analyze_vol_regime(df, cache_key=f"{pair}_tg")
            sigma    = regime.hv_current / 100
            T        = config.VOL_OPTION_DAYS / 365.0
            close    = float(df["close"].iloc[-1])
            greeks   = model.black_scholes_greeks(close, close, T, sigma, "call")
            straddle = model.straddle_atm(close, sigma, T)

            return model.format_vol_report(pair, regime, greeks, straddle)
        except Exception as e:
            return f"❌ Erreur analyse volatilité : {e}"

    async def cmd_greeks(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /greeks [pair]  — Grecs Black-Scholes ATM synthétiques
        """
        if not self._is_authorized(update): return await self._unauthorized(update)
        args = ctx.args or []
        pair = args[0].upper() if args else (
            self.bot.active_pairs[0] if self.bot.active_pairs else "XAUUSD"
        )
        try:
            df = self.bot.get_market_data(pair, self.bot.active_timeframe, bars=60)
            if df is None or len(df) < 25:
                await update.message.reply_text("❌ Données insuffisantes.")
                return

            model  = self.bot.engine.options_model
            close  = float(df["close"].iloc[-1])
            hv_ser = model.historical_volatility(df["close"], 20)
            sigma  = float(hv_ser.dropna().iloc[-1]) / 100 if len(hv_ser.dropna()) > 0 else 0.15
            T      = config.VOL_OPTION_DAYS / 365.0

            call = model.black_scholes_greeks(close, close, T, sigma, "call")
            put  = model.black_scholes_greeks(close, close, T, sigma, "put")
            straddle = model.straddle_atm(close, sigma, T)

            if call is None:
                await update.message.reply_text("❌ Calcul BS impossible (scipy requis).")
                return

            msg = (
                f"📐 *Grecs Black-Scholes — {pair}*\n"
                f"{'─' * 30}\n"
                f"💰 Spot : `{close:.5f}`\n"
                f"📊 σ annualisé : `{sigma*100:.1f}%`\n"
                f"📅 Horizon : `{config.VOL_OPTION_DAYS} jours`\n"
                f"{'─' * 30}\n"
                f"*CALL ATM :*\n"
                f"  Prix : `{call.price:.5f}` | {call.moneyness}\n"
                f"  Δ Delta  : `{call.delta:+.4f}`\n"
                f"  Γ Gamma  : `{call.gamma:.2e}`\n"
                f"  V Vega   : `{call.vega:+.5f}` / 1%\n"
                f"  Θ Theta  : `{call.theta:+.5f}` / jour\n"
                f"{'─' * 30}\n"
                f"*PUT ATM :*\n"
                f"  Prix : `{put.price:.5f}` | {put.moneyness}\n"
                f"  Δ Delta  : `{put.delta:+.4f}`\n"
                f"{'─' * 30}\n"
                f"*Straddle ATM (mouvement attendu) :*\n"
                f"  ↑ `{straddle.breakeven_up:.5f}`\n"
                f"  ↓ `{straddle.breakeven_down:.5f}`\n"
                f"  ±`{straddle.expected_move_pct:.2f}%` du spot\n"
                f"{'─' * 30}\n"
                f"💡 _Straddle = zone de prix hors laquelle_\n"
                f"_le marché anticipe un mouvement significatif_"
            )
            await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

        except Exception as e:
            await update.message.reply_text(f"❌ Erreur : {e}")

    async def cmd_backtest(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /backtest [pair] [strategy] [bars]
        Exemples :
          /backtest                       → paire active, stratégie active, 500 barres
          /backtest XAUUSD momentum       → XAUUSD, momentum, 500 barres
          /backtest BTCUSD rsimomentum 300
        """
        if not self._is_authorized(update): return await self._unauthorized(update)

        args     = ctx.args or []
        pair     = None
        strategy = None
        bars     = 500

        for arg in args:
            if arg.upper() in (list(config.ASSET_CONFIG.keys()) + config.DEFAULT_PAIRS):
                pair = arg.upper()
            elif arg.lower() in self.bot.engine.VALID_STRATEGIES:
                strategy = arg.lower()
            elif arg.isdigit():
                bars = min(int(arg), 1000)

        await update.message.reply_text(
            f"⏳ Backtest en cours...\n"
            f"📦 Paire : `{pair or (self.bot.active_pairs[0] if self.bot.active_pairs else 'XAUUSD')}`\n"
            f"🎯 Stratégie : `{strategy or self.bot.engine.active_strategy}`\n"
            f"📊 Barres : `{bars}`",
            parse_mode=ParseMode.MARKDOWN,
        )

        # Exécution dans un thread pour ne pas bloquer le bot
        import asyncio
        loop = asyncio.get_event_loop()
        result_text = await loop.run_in_executor(
            None,
            lambda: self.bot.run_backtest(pair, strategy, bars)
        )
        await update.message.reply_text(result_text, parse_mode=ParseMode.MARKDOWN)

    async def cmd_optimize(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /optimize [pair] [strategy] [method] [n_iter] [bars]
        Exemples :
          /optimize                              → paire active, strat active, random, 50 iter
          /optimize EURUSD momentum random 50
          /optimize XAUUSD rsimomentum ga
          /optimize EURUSD momentum grid
        """
        if not self._is_authorized(update): return await self._unauthorized(update)
        import asyncio
        from optimizer import OPTIMIZABLE_STRATEGIES

        args     = ctx.args or []
        pair     = None
        strategy = None
        method   = config.OPTIMIZER_DEFAULT_METHOD
        n_iter   = config.OPTIMIZER_DEFAULT_ITERS
        bars     = 500

        for arg in args:
            arg_u = arg.upper()
            arg_l = arg.lower()
            if arg_u in config.ASSET_CONFIG:
                pair = arg_u
            elif arg_l in OPTIMIZABLE_STRATEGIES:
                strategy = arg_l
            elif arg_l in ("grid", "random", "ga"):
                method = arg_l
            elif arg.isdigit():
                val = int(arg)
                if val <= 200:
                    n_iter = val
                else:
                    bars = min(val, 2000)

        pair_str     = pair     or (self.bot.active_pairs[0] if self.bot.active_pairs else "XAUUSD")
        strategy_str = strategy or self.bot.engine.active_strategy

        if strategy_str not in OPTIMIZABLE_STRATEGIES:
            await update.message.reply_text(
                f"❌ Stratégie `{strategy_str}` non optimisable.\n"
                f"Disponibles : `{'`, `'.join(OPTIMIZABLE_STRATEGIES)}`",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        method_label = {"grid": "Grid Search", "random": "Random Search", "ga": "Algorithme Génétique"}.get(method, method)
        await update.message.reply_text(
            f"🧬 *Optimisation en cours...*\n"
            f"📦 Paire : `{pair_str}` | Stratégie : `{strategy_str}`\n"
            f"🔬 Méthode : `{method_label}` | Itérations : `{n_iter}`\n"
            f"📊 Barres : `{bars}` | TF : `{self.bot.active_timeframe}`\n"
            f"_Cela peut prendre quelques minutes..._",
            parse_mode=ParseMode.MARKDOWN,
        )

        loop = asyncio.get_event_loop()
        result_text = await loop.run_in_executor(
            None,
            lambda: self.bot.run_optimization(pair_str, strategy_str, method, n_iter, bars),
        )
        await update.message.reply_text(result_text, parse_mode=ParseMode.MARKDOWN)

    async def cmd_ml(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /ml          — Statut du meta-labeler
        /ml retrain  — Ré-entraîner sur trades_journal.csv
        /ml on       — Activer le filtre PoP
        /ml off      — Désactiver le filtre PoP
        """
        if not self._is_authorized(update): return await self._unauthorized(update)
        import asyncio

        args = ctx.args or []
        action = args[0].lower() if args else "status"

        if action == "retrain":
            await update.message.reply_text(
                "🧠 *Re-training Meta-Labeler...*\n_Lecture du journal de trades..._",
                parse_mode=ParseMode.MARKDOWN,
            )
            loop = asyncio.get_event_loop()
            success, msg = await loop.run_in_executor(
                None,
                lambda: self.bot.meta_labeler.train(config.LOG_FILE),
            )
            await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

        elif action == "on":
            config.METALABELING_ENABLED = True
            if not self.bot.meta_labeler._trained:
                await update.message.reply_text(
                    "⚠️ Meta-Labeler activé mais *non entraîné*.\n"
                    "Utilisez `/ml retrain` pour l'entraîner d'abord.",
                    parse_mode=ParseMode.MARKDOWN,
                )
            else:
                await update.message.reply_text(
                    "✅ *Meta-Labeler activé* — filtre PoP en cours.",
                    parse_mode=ParseMode.MARKDOWN,
                )

        elif action == "off":
            config.METALABELING_ENABLED = False
            await update.message.reply_text(
                "📴 *Meta-Labeler désactivé* — tous les signaux valides sont traités.",
                parse_mode=ParseMode.MARKDOWN,
            )

        else:  # status
            enabled_str = "🟢 Activé" if config.METALABELING_ENABLED else "🔴 Désactivé"
            status_msg  = self.bot.meta_labeler.status()
            await update.message.reply_text(
                f"{status_msg}\n\n*Filtre* : {enabled_str}",
                parse_mode=ParseMode.MARKDOWN,
            )

    async def cmd_backtest_global(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /backtestall [bars] [max_pairs]
        Exemples :
          /backtestall                  → 8 paires actives, 300 barres
          /backtestall 500              → 8 paires, 500 barres
          /backtestall 300 5            → 5 paires, 300 barres
        """
        if not self._is_authorized(update): return await self._unauthorized(update)
        import asyncio

        args      = ctx.args or []
        bars      = 300
        max_pairs = 8

        for arg in args:
            if arg.isdigit():
                val = int(arg)
                if val <= 20:           # max_pairs (petite valeur)
                    max_pairs = val
                else:                   # bars (grande valeur)
                    bars = min(val, 1000)

        pairs_preview = self.bot.active_pairs[:max_pairs]
        strategies = [s for s in self.bot.engine.VALID_STRATEGIES if s not in ("pairs", "auto")]

        await update.message.reply_text(
            f"⏳ *Backtest Global en cours...*\n"
            f"📦 `{len(pairs_preview)}` paires × `{len(strategies)}` stratégies\n"
            f"📊 `{bars}` barres | TF : `{self.bot.active_timeframe}`\n"
            f"_Cela peut prendre quelques minutes..._",
            parse_mode=ParseMode.MARKDOWN,
        )

        loop = asyncio.get_event_loop()
        result_text = await loop.run_in_executor(
            None,
            lambda: self.bot.run_backtest_global(bars, max_pairs),
        )
        await update.message.reply_text(result_text, parse_mode=ParseMode.MARKDOWN)

    async def cmd_walkforward(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """
        /walkforward [pair] [strategy] [splits]
        Exemples :
          /walkforward                        → paire active, stratégie active, 5 fenêtres
          /walkforward XAUUSD momentum 5
          /walkforward BTCUSD rsimomentum 8
        """
        if not self._is_authorized(update): return await self._unauthorized(update)
        import asyncio

        args     = ctx.args or []
        pair     = None
        strategy = None
        splits   = 5

        for arg in args:
            if arg.upper() in (list(config.ASSET_CONFIG.keys()) + config.DEFAULT_PAIRS):
                pair = arg.upper()
            elif arg.lower() in self.bot.engine.VALID_STRATEGIES:
                strategy = arg.lower()
            elif arg.isdigit():
                splits = max(3, min(int(arg), 10))

        pair     = pair     or (self.bot.active_pairs[0] if self.bot.active_pairs else "XAUUSD")
        strategy = strategy or self.bot.engine.active_strategy
        bars     = config.BACKTEST_BARS

        await update.message.reply_text(
            f"🔄 Walk-Forward en cours...\n"
            f"📦 `{pair}` | 🎯 `{strategy}` | {splits} fenêtres | {bars} barres",
            parse_mode=ParseMode.MARKDOWN,
        )

        def _run():
            df = self.bot.get_market_data(pair, self.bot.active_timeframe, bars=bars)
            if df is None or len(df) < 200:
                return "❌ Données insuffisantes pour le Walk-Forward (min 200 barres)."
            self.bot.engine.set_strategy(strategy)
            return self.bot.backtester.walk_forward(
                df, self.bot.engine, pair, strategy, n_splits=splits
            )

        loop   = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, _run)
        await update.message.reply_text(result, parse_mode=ParseMode.MARKDOWN)

    async def cmd_trades(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        open_trades = self.bot.executor.get_open_trades()
        if not open_trades:
            await update.message.reply_text("📭 Aucun trade ouvert.")
            return
        lines = ["📋 *Trades ouverts :*\n"]
        for t in open_trades:
            icon = "📈" if t.direction == "buy" else "📉"
            lines.append(
                f"{icon} `{t.pair}` {t.direction.upper()} @ {t.entry} "
                f"| SL {t.stop_loss} | TP {t.take_profit}"
            )
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)

    async def cmd_stats(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        msg = self.bot.tracker.format_full_stats()
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def cmd_weekly(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        msg = self.bot.tracker.format_weekly_summary()
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def cmd_help(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update): return await self._unauthorized(update)
        help_text = (
            "🤖 *Bot de Trading — Commandes*\n\n"
            "*Contrôle :*\n"
            "/start — Démarrer le bot\n"
            "/stop — Arrêter le bot\n"
            "/resume — Réactiver après arrêt\n"
            "/status — État complet\n\n"
            "*Compte :*\n"
            "/balance — Solde\n"
            "/profit — PnL journalier\n"
            "/stats — Statistiques globales\n"
            "/weekly — Résumé hebdomadaire\n\n"
            "*Configuration :*\n"
            "/mode\\_scalping — Mode scalping (M1/M5)\n"
            "/mode\\_intraday — Mode intraday (M15/H1)\n"
            "/mode\\_swing — Mode swing (H4/D1)\n"
            "/risk 0.5 — Définir le risque %\n"
            "/pairs — Voir/gérer les paires actives\n"
            "/pair add XAUUSD — Ajouter une paire\n"
            "/pair remove XAUUSD — Retirer une paire\n"
            "/timeframe H1 — Changer le timeframe\n\n"
            "*Stratégies techniques :*\n"
            "/strategy smc — Smart Money Concepts\n"
            "/strategy ict — ICT Concepts\n"
            "/strategy supplydemand — Offre/Demande\n"
            "/strategy priceaction — Price Action\n"
            "/strategy abcd — Pattern harmonique ABCD\n\n"
            "*Stratégies quantitatives :*\n"
            "/strategy momentum — Trend Following (SMA Crossover)\n"
            "/strategy meanreversion — Retour à la moyenne (Bollinger)\n"
            "/strategy rsimomentum — RSI Momentum (anti look-ahead)\n"
            "/strategy rocmomentum — ROC Momentum (percentile)\n"
            "/strategy gap — Gap ATR (fill ou continuation)\n"
            "/strategy volatility — Volatilité (GARCH + Straddle)\n"
            "/strategy pairs — Pairs Trading (stat. arbitrage)\n"
            "/strategy auto — Sélection automatique\n\n"
            "*Volatilité & Options :*\n"
            "/volatility [pair] — Régime HV + GARCH + straddle\n"
            "/greeks [pair] — Grecs Black-Scholes ATM\n\n"
            "*Backtesting :*\n"
            "/backtest — Backtest paire active\n"
            "/backtest XAUUSD momentum 300 — Backtest custom\n"
            "/backtestall — Toutes paires × toutes strats (classé par PF)\n"
            "/backtestall 500 5 — 5 paires, 500 barres\n"
            "/walkforward — Walk-forward validation (5 fenêtres)\n"
            "/walkforward XAUUSD smc 7 — Walk-forward custom\n\n"
            "*Optimisation des paramètres :*\n"
            "/optimize — Optimisation paire+strat actives (Random Search)\n"
            "/optimize EURUSD momentum random 50 — Paire+strat+méthode+iter\n"
            "/optimize XAUUSD rsimomentum ga — Algorithme Génétique\n"
            "/optimize EURUSD momentum grid — Grid Search (exhaustif)\n\n"
            "*IA Corrective (Meta-Labeling) :*\n"
            "/ml — Statut du meta-labeler (PoP)\n"
            "/ml retrain — Re-entraîner sur l'historique des trades\n"
            "/ml on|off — Activer/Désactiver le filtre PoP\n\n"
            "*News :*\n"
            "/news — Voir prochains événements\n"
            "/news on|off — Activer/Désactiver filtre\n\n"
            "*Trades :*\n"
            "/trades — Positions ouvertes\n"
            "/dashboard — Vue d'ensemble\n"
        )
        await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN)

    # ──────────────────────────────────────────
    # CALLBACKS BOUTONS
    # ──────────────────────────────────────────

    async def handle_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        data = query.data

        if data == "dashboard":
            msg = self.bot.get_dashboard()
            await query.edit_message_text(msg, parse_mode=ParseMode.MARKDOWN)

        elif data == "balance":
            bal = self.bot.executor.get_balance()
            await query.edit_message_text(
                f"💰 *Balance :* `{bal:.2f}$`", parse_mode=ParseMode.MARKDOWN
            )

        elif data == "stats":
            msg = self.bot.tracker.format_full_stats()
            await query.edit_message_text(msg, parse_mode=ParseMode.MARKDOWN)

        elif data == "news_status":
            msg = self.bot.news_filter.format_upcoming()
            await query.edit_message_text(msg, parse_mode=ParseMode.MARKDOWN)

        elif data == "stop":
            self.bot.stop()
            await query.edit_message_text("⏹ *Bot arrêté.*", parse_mode=ParseMode.MARKDOWN)

        elif data.startswith("pair_add_"):
            pair = data.replace("pair_add_", "")
            if pair not in self.bot.active_pairs and len(self.bot.active_pairs) < self.bot.max_open_pairs:
                self.bot.active_pairs.append(pair)
            pairs_str = ", ".join(self.bot.active_pairs) if self.bot.active_pairs else "Aucune"
            await query.edit_message_text(
                f"✅ `{pair}` ajoutée.\nPaires actives : `{pairs_str}`",
                parse_mode=ParseMode.MARKDOWN
            )

        elif data.startswith("pair_rm_"):
            pair = data.replace("pair_rm_", "")
            if pair in self.bot.active_pairs:
                self.bot.active_pairs.remove(pair)
            pairs_str = ", ".join(self.bot.active_pairs) if self.bot.active_pairs else "Aucune"
            await query.edit_message_text(
                f"✅ `{pair}` retirée.\nPaires actives : `{pairs_str}`",
                parse_mode=ParseMode.MARKDOWN
            )

        elif data.startswith("strat_"):
            strat = data.replace("strat_", "")
            self.bot.engine.set_strategy(strat)
            await query.edit_message_text(
                f"✅ Stratégie : `{strat}`", parse_mode=ParseMode.MARKDOWN
            )

    # ──────────────────────────────────────────
    # ENVOI DE NOTIFICATIONS
    # ──────────────────────────────────────────

    @staticmethod
    def _escape_markdown(text: str) -> str:
        """Échappe les underscores hors des blocs backtick (Markdown V1)."""
        result = []
        in_code = False
        for ch in text:
            if ch == '`':
                in_code = not in_code
            elif ch == '_' and not in_code:
                result.append('\\')
            result.append(ch)
        return ''.join(result)

    async def send_notification(self, text: str):
        """Envoie une notification au chat configuré."""
        try:
            await self.app.bot.send_message(
                chat_id=config.TELEGRAM_CHAT_ID,
                text=self._escape_markdown(text),
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.error(f"[Telegram] Erreur envoi notification : {e}")
