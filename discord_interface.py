"""
discord_interface.py
Interface Discord — TRADO.

Structure du serveur (auto-découverte par nom, pas besoin d'IDs) :

  📁 ABOUT          → annonces, /help, commandes générales, alertes système
     #og / #v2 / #v3

  📁 SCALPING       → trades & stats du mode scalping
     #og / #v2 / #v3

  📁 DAYTRADING     → trades & stats du mode intraday
     #og / #v2 / #v3

  📁 SWING          → trades & stats du mode swing
     #og / #v2 / #v3

Routage automatique :
  - Mode actif  → catégorie (scalping / daytrading / swing)
  - BOT_VERSION → channel dans la catégorie (#og, #v2, #v3…)

Pas besoin de configurer des IDs de canaux : le bot trouve les canaux
par leur nom. Il suffit de créer la structure dans Discord.
"""

import asyncio
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# Constantes
# ──────────────────────────────────────────────────────────────

# Mode actif → nom de catégorie Discord
_MODE_CATEGORY: dict[str, str] = {
    "scalping": "scalping",
    "intraday": "daytrading",
    "swing":    "swing",
}

# Couleurs embeds
_COL_BUY     = discord.Color.from_rgb(0,   200, 100)
_COL_SELL    = discord.Color.from_rgb(220,  80,  60)
_COL_WIN     = discord.Color.from_rgb(0,   180,  80)
_COL_LOSS    = discord.Color.from_rgb(220,  50,  50)
_COL_NEUTRAL = discord.Color.from_rgb(80,  120, 220)
_COL_WARN    = discord.Color.from_rgb(240, 160,   0)
_COL_SYSTEM  = discord.Color.from_rgb(100, 100, 120)

_STRAT_LABELS = {
    "smc":           "Smart Money Concepts",
    "ict":           "ICT Inner Circle Trader",
    "supplydemand":  "Supply & Demand",
    "priceaction":   "Price Action",
    "momentum":      "Momentum (ALMA/SMA)",
    "meanreversion": "Mean Reversion (Bollinger)",
    "rsimomentum":   "RSI Momentum",
    "rocmomentum":   "ROC Momentum",
    "volatility":    "Volatilité (GARCH + Options)",
    "abcd":          "Pattern Harmonique ABCD",
    "gap":           "Gap + ATR",
    "trap":          "Bull/Bear Trap (contre-tendance)",
    "nr7":           "Narrow Range 7 (compression → expansion)",
    "virginpoc":     "Virgin POC (zone institutionnelle vierge)",
    "hl2":           "H2/L2 Brooks (2e signal de pullback)",
    "alwaysin":      "Always-In Spike (impulsion institutionnelle)",
    "stalking":      "Stalking Ultime (Sniper H1→M1, NR7+Brooks)",
    "hft":           "HFT Micro-Scalping (Momentum Ignition / Market Making / StatArb)",
    "mtfsmc":        "MTF-SMC Top-Down (H4→H1→M30 consensus, SL structurel)",
    "fractal_smc":   "Fractal SMC (H4 override, M30 exploit, No-SL, EQ Highs/Lows TP)",
    "pairs":         "Pairs Trading",
    "auto":          "Sélection Automatique",
}


# ──────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────

def _footer(embed: discord.Embed) -> discord.Embed:
    embed.set_footer(text=f"TRADO {config.BOT_VERSION}")
    embed.timestamp = discord.utils.utcnow()
    return embed


def _tg_to_discord(text: str) -> str:
    """Convertit le Markdown Telegram basique en Markdown Discord."""
    result, i, in_code = [], 0, False
    while i < len(text):
        ch = text[i]
        if ch == '`':
            in_code = not in_code
            result.append(ch)
        elif not in_code:
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if ch == '*' and nxt != '*':
                result.append('**')
            elif ch == '_' and nxt != '_':
                result.append('*')
            else:
                result.append(ch)
        else:
            result.append(ch)
        i += 1
    return ''.join(result)


# ──────────────────────────────────────────────────────────────
# Interface Discord
# ──────────────────────────────────────────────────────────────

class DiscordInterface:
    """
    Interface Discord complète.
    Découverte des canaux par nom (catégorie + BOT_VERSION).
    Slash commands, embeds riches, 4 catégories × N versions.
    """

    def __init__(self, bot_controller):
        self.bot     = bot_controller
        self._client: Optional[commands.Bot] = None
        self._token  = ""

        # ── Tableau de trades live (un seul message édité en continu) ──────
        self._table_msg:          Optional[discord.Message]      = None
        self._table_channel:      Optional[discord.TextChannel]  = None
        self._trade_rows:         dict                            = {}   # id → row dict
        self._session_closed_pnl: float                          = 0.0
        self._trade_counter:      int                            = 0

        # ── Notifications de prise de position (désactivées par défaut) ──
        self._notify_open:        bool                           = False

    # ──────────────────────────────────────────
    # SETUP & RUN
    # ──────────────────────────────────────────

    def setup(self, token: str, trading_loop_coro=None, extra_loops: list = None):
        intents = discord.Intents.default()
        self._client = commands.Bot(
            command_prefix="!",
            intents=intents,
            help_command=None,
        )
        self._token             = token
        self._trading_loop_coro = trading_loop_coro
        self._extra_loops       = extra_loops or []
        self._register_events()
        self._register_commands()
        return self

    def run(self):
        logger.info(f"[Discord] Connexion en cours ({config.BOT_VERSION})...")
        self._client.run(self._token, log_handler=None)

    # ──────────────────────────────────────────
    # EVENTS
    # ──────────────────────────────────────────

    def _register_events(self):
        client = self._client

        @client.event
        async def on_ready():
            logger.info(f"[Discord] {client.user}  |  {config.BOT_VERSION}")
            guild = discord.Object(id=config.DISCORD_GUILD_ID)
            try:
                client.tree.copy_global_to(guild=guild)
                synced = await client.tree.sync(guild=guild)
                logger.info(f"[Discord] {len(synced)} commandes sync")
            except Exception as e:
                logger.warning(f"[Discord] Sync échouée : {e}")

            if self._trading_loop_coro is not None:
                client.loop.create_task(self._trading_loop_coro())
            for coro_fn in self._extra_loops:
                client.loop.create_task(coro_fn())

            await self._send_about(
                title="Bot connecté",
                desc=(
                    f"**TRADO {config.BOT_VERSION}** est en ligne.\n"
                    f"Mode : `{self.bot.engine.active_mode}` | "
                    f"Stratégie : `{self.bot.engine.active_strategy}`"
                ),
                color=_COL_WIN,
            )

    # ──────────────────────────────────────────
    # DÉCOUVERTE DE CANAUX
    # ──────────────────────────────────────────

    def _get_channel(self, category_name: str) -> Optional[discord.TextChannel]:
        """
        Trouve le canal #<BOT_VERSION> dans la catégorie <category_name>.
        Ex : BOT_VERSION=v2, category_name=scalping → canal #v2 dans SCALPING.
        """
        if not self._client:
            return None
        guild = self._client.get_guild(config.DISCORD_GUILD_ID)
        if not guild:
            logger.warning("[Discord] Guild introuvable (DISCORD_GUILD_ID incorrect ?)")
            return None

        cat = discord.utils.find(
            lambda c: c.name.lower() == category_name.lower(),
            guild.categories,
        )
        if not cat:
            logger.warning(f"[Discord] Catégorie '{category_name}' introuvable")
            return None

        version = config.BOT_VERSION.lower()   # "og", "v2", "v3"…
        ch = discord.utils.find(
            lambda c: c.name.lower() == version,
            cat.channels,
        )
        if not ch:
            logger.warning(
                f"[Discord] Canal '#{version}' absent de la catégorie '{category_name}'"
            )
        return ch

    def _ch_about(self) -> Optional[discord.TextChannel]:
        return self._get_channel("about")

    def _ch_mode(self, mode: Optional[str] = None) -> Optional[discord.TextChannel]:
        """Canal correspondant au mode actif (scalping / daytrading / swing)."""
        m   = mode or getattr(self.bot.engine, "active_mode", "scalping")
        cat = _MODE_CATEGORY.get(m, "scalping")
        return self._get_channel(cat)

    # ──────────────────────────────────────────
    # TABLEAU DE TRADES LIVE
    # ──────────────────────────────────────────

    @staticmethod
    def _fmt_price(p: float) -> str:
        """Formatage de prix adaptatif (BTC vs EURUSD vs XAUUSD)."""
        if p >= 10000:
            return f"{p:.2f}"
        elif p >= 100:
            return f"{p:.3f}"
        elif p >= 1:
            return f"{p:.5f}"
        return f"{p:.6f}"

    def _build_table_embed(self) -> discord.Embed:
        """
        Construit l'embed du tableau de trades.
        Ouverts en premier, puis les 5 derniers fermés.
        """
        from datetime import datetime, timezone

        rows  = list(self._trade_rows.values())
        open_ = [r for r in rows if r["status"] == "open"]
        closed = sorted(
            [r for r in rows if r["status"] != "open"],
            key=lambda r: r["n"],
        )[-5:]
        shown = open_ + closed

        embed = discord.Embed(
            title=f"📊  TRADO {config.BOT_VERSION}  ·  Tableau des trades",
            color=_COL_NEUTRAL,
        )

        if not shown:
            embed.description = "*Aucun trade actif ou récent.*"
            return embed

        # En-tête fixe monospace
        H   = f"{'#':>2}  {'PAIRE':<8} {'DIR':<3}  {'ENTRÉE':>10}  {'SL':>10}  {'TP':>10}  {'LOT':>5}  {'RR':>3}  ÉTAT"
        SEP = "─" * len(H)

        lines = [H, SEP]
        for r in shown:
            d   = "BUY" if r["direction"] == "buy" else "SEL"
            e   = self._fmt_price(r["entry"])
            sl  = self._fmt_price(r["sl"])
            tp  = self._fmt_price(r["tp"])
            lot = f"{r['lot']:.3f}"
            rr  = f"{r['rr']:.1f}"

            if r["status"] == "open":
                etat = "~ ouvert"
            elif r["pnl"] >= 0:
                etat = f"+ {r['pnl']:+.2f}$"
            else:
                etat = f"  {r['pnl']:+.2f}$"

            lines.append(
                f"{r['n']:>2}  {r['pair'][:8]:<8} {d:<3}  {e:>10}  {sl:>10}  {tp:>10}  {lot:>5}  {rr:>3}  {etat}"
            )

        lines.append(SEP)
        now_str = datetime.now(timezone.utc).strftime("%H:%M")
        lines.append(
            f"Ouverts: {len(open_)}  |  Session: {self._session_closed_pnl:+.2f}$  |  Màj: {now_str} UTC"
        )

        content = "```\n" + "\n".join(lines) + "\n```"
        # Garde sous la limite embed description (4096 chars)
        if len(content) > 3900:
            lines_short = [H, SEP] + [l for l in lines[2:] if l != SEP][- 8:] + [SEP, lines[-1]]
            content = "```\n" + "\n".join(lines_short) + "\n```"

        embed.description = content
        return embed

    async def _update_table(self) -> None:
        """Crée ou édite le message-tableau dans le canal du mode actif."""
        ch = self._ch_mode()
        if not ch:
            return

        # Réinitialiser si le canal a changé (changement de mode)
        if self._table_channel and self._table_channel != ch:
            self._table_msg = None
        self._table_channel = ch

        embed = self._build_table_embed()
        _footer(embed)

        if self._table_msg is None:
            try:
                self._table_msg = await ch.send(embed=embed)
            except Exception as exc:
                logger.error(f"[Discord] Table create: {exc}")
        else:
            try:
                await self._table_msg.edit(embed=embed)
            except discord.NotFound:
                try:
                    self._table_msg = await ch.send(embed=embed)
                except Exception as exc:
                    logger.error(f"[Discord] Table recreate: {exc}")
            except Exception as exc:
                logger.error(f"[Discord] Table edit: {exc}")

    # ──────────────────────────────────────────
    # API PUBLIQUE — ENVOI
    # ──────────────────────────────────────────

    async def send_notification(self, text: str, mode: Optional[str] = None):
        """Notification générique → canal du mode actif."""
        ch = self._ch_mode(mode)
        if not ch:
            return
        try:
            embed = discord.Embed(description=_tg_to_discord(text), color=_COL_NEUTRAL)
            _footer(embed)
            await ch.send(embed=embed)
        except Exception as e:
            logger.error(f"[Discord] send_notification : {e}")

    async def send_trade_open(
        self,
        pair: str,
        direction: str,
        entry: float,
        sl: float,
        tp: float,
        lot: float,
        strategy: str,
        rr: float,
        risk_usd: float,
        risk_pct: float,
        sizing_info: str,
        confluences: list,
        sentiment_line: str = "",
        mode: Optional[str] = None,
        trade_id: str = "",
    ):
        """Embed d'ouverture de trade + mise à jour du tableau live."""
        ch = self._ch_mode(mode)
        if not ch:
            return

        # ── Ajout dans le tableau live ────────────────────────────────────
        self._trade_counter += 1
        row_key = trade_id or f"{pair}_{self._trade_counter}"
        self._trade_rows[row_key] = {
            "n":         self._trade_counter,
            "pair":      pair,
            "direction": direction,
            "entry":     entry,
            "sl":        sl,
            "tp":        tp,
            "lot":       lot,
            "rr":        rr,
            "strategy":  strategy,
            "status":    "open",
            "pnl":       0.0,
        }
        if config.DISCORD_AUTO_TABLE:
            await self._update_table()
        return  # embed d'ouverture désactivé

        ch = self._ch_mode(mode)
        if not ch:
            return

        if self._notify_open:
            icon  = "📈" if direction == "buy" else "📉"
            color = _COL_BUY if direction == "buy" else _COL_SELL
            m     = mode or getattr(self.bot.engine, "active_mode", "scalping")

            embed = discord.Embed(
                title=f"{icon}  {direction.upper()}  {pair}  ·  {strategy.upper()}",
                color=color,
            )
            embed.set_author(
                name=f"TRADO {config.BOT_VERSION}  ·  {m.capitalize()}  ·  Nouveau trade"
            )
            embed.add_field(name="Entrée",      value=f"`{entry:.5f}`",                        inline=True)
            embed.add_field(name="Stop Loss",   value=f"`{sl:.5f}`",                           inline=True)
            embed.add_field(name="Take Profit", value=f"`{tp:.5f}`",                           inline=True)
            embed.add_field(name="Lot",         value=f"`{lot}`",                              inline=True)
            embed.add_field(name="RR",          value=f"`{rr:.2f}`",                           inline=True)
            embed.add_field(name="Risque",      value=f"`{risk_usd:.2f}$ ({risk_pct:.1f}%)`",  inline=True)
            embed.add_field(name="Sizing",      value=f"`{sizing_info}`",                      inline=False)
            if confluences:
                embed.add_field(
                    name="Confluences",
                    value="\n".join(f"• {c}" for c in confluences[:8]),
                    inline=False,
                )
            if sentiment_line:
                embed.add_field(name="Sentiment", value=sentiment_line, inline=False)

            _footer(embed)
            try:
                await ch.send(embed=embed)
            except Exception as e:
                logger.error(f"[Discord] send_trade_open : {e}")

    async def send_trade_close(
        self,
        pair: str,
        direction: str,
        entry: float,
        close_price: float,
        lot: float,
        pnl: float,
        strategy: str,
        mode: Optional[str] = None,
        trade_id: str = "",
    ):
        """Mise à jour du tableau live + embed de fermeture."""
        ch = self._ch_mode(mode)
        if not ch:
            return

        # ── Mise à jour ligne dans le tableau live ────────────────────────
        row_key = trade_id or pair   # fallback : chercher par paire
        if row_key not in self._trade_rows:
            # Chercher par paire si l'id exact n'est pas trouvé
            for k, r in self._trade_rows.items():
                if r["pair"] == pair and r["status"] == "open":
                    row_key = k
                    break
        if row_key in self._trade_rows:
            self._trade_rows[row_key]["status"] = "win" if pnl >= 0 else "loss"
            self._trade_rows[row_key]["pnl"]    = pnl
        self._session_closed_pnl += pnl
        if config.DISCORD_AUTO_TABLE:
            await self._update_table()
        # embed de fermeture désactivé

        color  = _COL_WIN  if pnl >= 0 else _COL_LOSS
        result = "✅ PROFIT" if pnl >= 0 else "❌ PERTE"
        icon   = "📈" if direction == "buy" else "📉"
        m      = mode or getattr(self.bot.engine, "active_mode", "scalping")

        embed = discord.Embed(
            title=f"{icon}  {result}  ·  {pair}  [{strategy.upper()}]",
            color=color,
        )
        embed.set_author(name=f"TRADO {config.BOT_VERSION}  ·  {m.capitalize()}  ·  Trade fermé")
        embed.add_field(name="Entrée",  value=f"`{entry:.5f}`",       inline=True)
        embed.add_field(name="Sortie",  value=f"`{close_price:.5f}`", inline=True)
        embed.add_field(name="PnL",     value=f"`{pnl:+.2f}$`",       inline=True)
        embed.add_field(name="Lot",     value=f"`{lot}`",             inline=True)
        _footer(embed)
        try:
            await ch.send(embed=embed)
        except Exception as e:
            logger.error(f"[Discord] send_trade_close : {e}")

    async def send_stats(self, text: str, mode: Optional[str] = None):
        """Résumé de performance → canal du mode actif."""
        ch = self._ch_mode(mode)
        if not ch:
            return
        try:
            embed = discord.Embed(description=_tg_to_discord(text), color=_COL_NEUTRAL)
            embed.set_author(name=f"TRADO {config.BOT_VERSION}  ·  Performance")
            _footer(embed)
            await ch.send(embed=embed)
        except Exception as e:
            logger.error(f"[Discord] send_stats : {e}")

    async def send_alert(self, text: str):
        """Alerte circuit breaker / erreur critique → #about/<version>."""
        await self._send_about(title="Alerte", desc=_tg_to_discord(text), color=_COL_WARN)

    async def _send_about(self, title: str, desc: str, color=_COL_SYSTEM):
        """Message système → catégorie about, canal #<version>."""
        ch = self._ch_about()
        if not ch:
            return
        try:
            embed = discord.Embed(title=title, description=desc, color=color)
            embed.set_author(name=f"TRADO {config.BOT_VERSION}")
            _footer(embed)
            await ch.send(embed=embed)
        except Exception as e:
            logger.error(f"[Discord] _send_about : {e}")

    # ──────────────────────────────────────────
    # SLASH COMMANDS
    # ──────────────────────────────────────────

    def _register_commands(self):
        tree  = self._client.tree
        bot_c = self.bot

        # ── helpers ───────────────────────────────────────────────────────
        async def _safe_defer(ix: discord.Interaction) -> bool:
            """Defer l'interaction. Retourne False si expirée (10062), True sinon."""
            try:
                await ix.response.defer()
                return True
            except discord.errors.NotFound:
                logger.warning("[Discord] Interaction expirée (10062) — defer ignoré")
                return False

        async def _reply(ix: discord.Interaction, text: str, ephemeral=False, color=_COL_NEUTRAL):
            embed = discord.Embed(description=_tg_to_discord(text), color=color)
            _footer(embed)
            try:
                if ix.response.is_done():
                    await ix.followup.send(embed=embed, ephemeral=ephemeral)
                else:
                    await ix.response.send_message(embed=embed, ephemeral=ephemeral)
            except discord.errors.NotFound:
                logger.warning("[Discord] Interaction expirée (10062) — réponse ignorée")

        async def _reply_e(ix: discord.Interaction, embed: discord.Embed):
            _footer(embed)
            try:
                if ix.response.is_done():
                    await ix.followup.send(embed=embed)
                else:
                    await ix.response.send_message(embed=embed)
            except discord.errors.NotFound:
                logger.warning("[Discord] Interaction expirée (10062) — réponse ignorée")

        # ── /start ────────────────────────────────────────────────────────
        @tree.command(name="start", description="Démarrer le bot (tous les paramètres sont optionnels)")
        @app_commands.describe(
            preset      = "Preset de configuration (appliqué en premier — les autres params le surchargent)",
            mode        = "Mode de trading",
            strategie   = "Stratégie active",
            risk        = "Risque par trade en % (ex: 0.5)",
            timeframe   = "Timeframe",
            paire       = "Focaliser sur une seule paire (ex: XAUUSD)",
            invert      = "Inverser tous les signaux BUY↔SELL",
            drawdown_j  = "Drawdown journalier max % (ex: 3.0 · 0=off)",
            drawdown_t  = "Drawdown total max % (ex: 10.0 · 0=off)",
            regime      = "Détection de régime de marché (on/off)",
            seasonal    = "Filtre saisonnier Gold (on/off)",
            brooks      = "Filtres Al Brooks Price Action (on/off)",
            streakstop  = "Max pertes consécutives avant arrêt (0=off, ex: 3)",
            timing      = "Filtre temporel Kill Zones / Dead Zone / RSI50 (on/off)",
            ml          = "Filtre Meta-Labeling IA PoP (on/off)",
            quant       = "Mode quantitatif (TP court fixe, désactive Livermore) (on/off)",
            cpo         = "CPO — TP dynamique ML GradientBoosting (on/off)",
            panic       = "Mode de protection panique (circuit_breaker / contrarian / off)",
            cascade     = "Cascade fallback multi-niveaux en mode auto (on/off)",
            trailing    = "Trailing stop adaptatif (on/off)",
            measuredmove= "Override TP via symétrie AB=CD (on/off)",
            livermore   = "Livermore scaling-in — lot en 3 tranches progressives (on/off)",
        )
        @app_commands.choices(
            preset=[
                app_commands.Choice(name="⚡ scalping_quant       — Auto-cascade M1, QUANT, WFA",       value="scalping_quant"),
                app_commands.Choice(name="🎯 hft_sniper           — Micro-scalping HA+H1 autonome",    value="hft_sniper"),
                app_commands.Choice(name="🔭 stalking_mtf         — Sniper H1→M1, NR7+Brooks, RR 1:5", value="stalking_mtf"),
                app_commands.Choice(name="🏛️ swing_institutional   — SMC/ICT H4, Livermore, CPO",      value="swing_institutional"),
                app_commands.Choice(name="📉 range_mean_reversion  — BB+RSI+VirginPOC, range pur",     value="range_mean_reversion"),
                app_commands.Choice(name="🪙 crypto_flow           — 8 cryptos routage par paire",     value="crypto_flow"),
                app_commands.Choice(name="⚡ alpha_mode            — Micro-profit sub-20s, trail 3P",  value="alpha_mode"),
                app_commands.Choice(name="🚀 trado_velocity        — HFT hybride 24/7, contrarian",    value="trado_velocity"),
                app_commands.Choice(name="🧠 omega                 — ICT×SMC OB fresh, sweep, Livermore", value="omega"),
                app_commands.Choice(name="💥 microburst            — H4 biais, M1 StatArb Z-Score, EQH/EQL SL", value="microburst"),
            ],
            mode=[
                app_commands.Choice(name="scalping  (M1/M5)",   value="scalping"),
                app_commands.Choice(name="intraday  (M15/H1)",  value="intraday"),
                app_commands.Choice(name="swing     (H4/D1)",   value="swing"),
            ],
            strategie=[
                app_commands.Choice(name=v, value=k)
                for k, v in _STRAT_LABELS.items()
            ],
            timeframe=[
                app_commands.Choice(name=x, value=x)
                for x in ["M1", "M5", "M15", "H1", "H4", "D1"]
            ],
            invert=[
                app_commands.Choice(name="on  — inverser les signaux", value="on"),
                app_commands.Choice(name="off — signaux normaux",      value="off"),
            ],
            regime=[
                app_commands.Choice(name="on  — activer la détection", value="on"),
                app_commands.Choice(name="off — désactiver",            value="off"),
            ],
            seasonal=[
                app_commands.Choice(name="on  — activer",  value="on"),
                app_commands.Choice(name="off — désactiver", value="off"),
            ],
            brooks=[
                app_commands.Choice(name="on  — activer tous les filtres Brooks", value="on"),
                app_commands.Choice(name="off — désactiver",                      value="off"),
            ],
            timing=[
                app_commands.Choice(name="on  — activer  (Kill Zone + Dead Zone + RSI50)", value="on"),
                app_commands.Choice(name="off — désactiver tous les filtres timing",        value="off"),
            ],
            ml=[
                app_commands.Choice(name="on  — activer le filtre Meta-Labeling IA", value="on"),
                app_commands.Choice(name="off — désactiver",                          value="off"),
            ],
            quant=[
                app_commands.Choice(name="on  — activer QUANT_MODE (TP fixe, pas Livermore)", value="on"),
                app_commands.Choice(name="off — désactiver (stratégie gère ses propres niveaux)", value="off"),
            ],
            cpo=[
                app_commands.Choice(name="on  — activer le TP dynamique ML (CPO)", value="on"),
                app_commands.Choice(name="off — désactiver",                        value="off"),
            ],
            panic=[
                app_commands.Choice(name="circuit_breaker — stopper trading en panique", value="circuit_breaker"),
                app_commands.Choice(name="contrarian      — inverser signaux en panique", value="contrarian"),
                app_commands.Choice(name="off             — désactiver",                  value="off"),
            ],
            cascade=[
                app_commands.Choice(name="on  — activer la cascade fallback auto", value="on"),
                app_commands.Choice(name="off — désactiver",                        value="off"),
            ],
            trailing=[
                app_commands.Choice(name="on  — activer le trailing stop", value="on"),
                app_commands.Choice(name="off — désactiver",                value="off"),
            ],
            measuredmove=[
                app_commands.Choice(name="on  — activer override TP (AB=CD)", value="on"),
                app_commands.Choice(name="off — désactiver",                   value="off"),
            ],
            livermore=[
                app_commands.Choice(name="on  — scaling-in en 3 tranches", value="on"),
                app_commands.Choice(name="off — lot plein à chaque signal", value="off"),
            ],
        )
        async def cmd_start(
            ix:         discord.Interaction,
            preset:     Optional[str]   = None,
            mode:       Optional[str]   = None,
            strategie:  Optional[str]   = None,
            risk:       Optional[float] = None,
            timeframe:  Optional[str]   = None,
            paire:      Optional[str]   = None,
            invert:     Optional[str]   = None,
            drawdown_j: Optional[float] = None,
            drawdown_t: Optional[float] = None,
            regime:     Optional[str]   = None,
            seasonal:   Optional[str]   = None,
            brooks:     Optional[str]   = None,
            streakstop: Optional[int]   = None,
            timing:      Optional[str]   = None,
            ml:          Optional[str]   = None,
            quant:       Optional[str]   = None,
            cpo:         Optional[str]   = None,
            panic:       Optional[str]   = None,
            cascade:     Optional[str]   = None,
            trailing:    Optional[str]   = None,
            measuredmove:Optional[str]   = None,
            livermore:   Optional[str]   = None,
        ):
            extra_changes: list[str] = []

            # ── Preset (appliqué en premier — les params suivants le surchargent) ──
            preset_label = None
            preset_warnings: list[str] = []
            if preset:
                from presets import apply_preset, PRESETS
                if preset not in PRESETS:
                    await _reply(ix, f"Preset inconnu : `{preset}`", ephemeral=True)
                    return
                try:
                    p_result      = apply_preset(preset)
                    preset_label  = p_result["label"]
                    preset_warnings = p_result["warnings"]
                    # Synchroniser les attributs d'instance de l'engine
                    import config as _cfg
                    bot_c.engine.active_strategy = _cfg.ACTIVE_STRATEGY
                    bot_c.engine.active_mode     = _cfg.ACTIVE_MODE
                    extra_changes.append(
                        f"Preset **{preset_label}** appliqué "
                        f"({len(p_result['applied'])} param(s))"
                    )
                    for w in preset_warnings:
                        extra_changes.append(f"⚠️ {w}")
                except Exception as exc:
                    await _reply(ix, f"Erreur preset : {exc}", ephemeral=True)
                    return

            # ── Drawdown ───────────────────────────────────────────────────
            rm = bot_c.risk_manager
            if drawdown_j is not None:
                if drawdown_j == 0:
                    rm.max_dd_pct = 999.0
                    extra_changes.append("Drawdown journalier → désactivé")
                else:
                    rm.max_dd_pct = drawdown_j
                    extra_changes.append(f"Drawdown journalier → `{drawdown_j}%`")

            if drawdown_t is not None:
                if drawdown_t == 0:
                    rm.total_dd_pct = 999.0
                    extra_changes.append("Drawdown total → désactivé")
                else:
                    rm.total_dd_pct = drawdown_t
                    extra_changes.append(f"Drawdown total → `{drawdown_t}%`")

            # ── Regime ─────────────────────────────────────────────────────
            if regime == "on":
                config.REGIME_DETECTION_ENABLED = True
                extra_changes.append("Régime → `on`")
            elif regime == "off":
                config.REGIME_DETECTION_ENABLED = False
                extra_changes.append("Régime → `off`")

            # ── Seasonal ───────────────────────────────────────────────────
            if seasonal == "on":
                config.SEASONAL_ENABLED = True
                extra_changes.append("Saisonnier → `on`")
            elif seasonal == "off":
                config.SEASONAL_ENABLED = False
                extra_changes.append("Saisonnier → `off`")

            # ── Brooks ─────────────────────────────────────────────────────
            if brooks == "on":
                config.BROOKS_ALWAYS_IN_FILTER  = True
                config.BROOKS_H2L2_ENABLED      = True
                config.BROOKS_SIGNAL_BAR_FILTER = True
                config.BROOKS_SPIKE_FILTER      = True
                config.BROOKS_MICRO_GAP_FILTER  = True
                extra_changes.append("Brooks PA → `on` (all filters)")
            elif brooks == "off":
                config.BROOKS_ALWAYS_IN_FILTER  = False
                config.BROOKS_H2L2_ENABLED      = False
                config.BROOKS_SIGNAL_BAR_FILTER = False
                config.BROOKS_SPIKE_FILTER      = False
                config.BROOKS_MICRO_GAP_FILTER  = False
                extra_changes.append("Brooks PA → `off`")

            # ── Streak Stop ────────────────────────────────────────────────
            if streakstop is not None:
                if streakstop == 0:
                    rm.consec_stop_enabled = False
                    extra_changes.append("Streak stop → désactivé")
                else:
                    rm.max_consec_losses   = streakstop
                    rm.consec_stop_enabled = True
                    extra_changes.append(f"Streak stop → `{streakstop}` pertes consécutives")

            # ── Timing Filter ───────────────────────────────────────────────
            tf = self.bot
            if timing == "on":
                config.TIMING_KILL_ZONE_ENABLED  = True
                config.TIMING_RSI50_GATE         = True
                config.DEAD_ZONE_ENABLED         = True
                config.PAIR_SCHEDULE_ENABLED     = True
                tf.timing_filter.kill_zone_enabled  = True
                tf.timing_filter.rsi50_gate_enabled = True
                extra_changes.append("Timing → `on` (Kill Zone + Dead Zone + RSI50)")
            elif timing == "off":
                config.TIMING_KILL_ZONE_ENABLED  = False
                config.TIMING_RSI50_GATE         = False
                config.DEAD_ZONE_ENABLED         = False
                config.PAIR_SCHEDULE_ENABLED     = False
                config.MTF_CONFIRMATION_ENABLED  = False
                config.EMA50_PULLBACK_ENABLED    = False
                config.CANDLE_CONFIRM_ENABLED    = False
                tf.timing_filter.kill_zone_enabled  = False
                tf.timing_filter.rsi50_gate_enabled = False
                extra_changes.append("Timing → `off`")

            # ── Meta-Labeling ML ────────────────────────────────────────────
            if ml == "on":
                config.METALABELING_ENABLED = True
                extra_changes.append("ML Meta-Labeling → `on`")
            elif ml == "off":
                config.METALABELING_ENABLED = False
                extra_changes.append("ML Meta-Labeling → `off`")

            # ── QUANT MODE ──────────────────────────────────────────────────
            if quant == "on":
                config.QUANT_MODE = True
                config.LIVERMORE_ENABLED = False
                extra_changes.append("QUANT_MODE → `on` (Livermore désactivé auto)")
            elif quant == "off":
                config.QUANT_MODE = False
                extra_changes.append("QUANT_MODE → `off`")

            # ── CPO ─────────────────────────────────────────────────────────
            if cpo == "on":
                config.CPO_ENABLED = True
                extra_changes.append("CPO TP dynamique → `on`")
            elif cpo == "off":
                config.CPO_ENABLED = False
                extra_changes.append("CPO → `off`")

            # ── PANIC ────────────────────────────────────────────────────────
            if panic is not None:
                config.PANIC_MODE = panic
                extra_changes.append(f"Panic mode → `{panic}`")

            # ── CASCADE FALLBACK ─────────────────────────────────────────────
            if cascade == "on":
                config.CASCADE_FALLBACK_ENABLED = True
                extra_changes.append("Cascade fallback → `on`")
            elif cascade == "off":
                config.CASCADE_FALLBACK_ENABLED = False
                extra_changes.append("Cascade fallback → `off`")

            # ── TRAILING STOP ────────────────────────────────────────────────
            if trailing == "on":
                config.TRAILING_STOP_ENABLED = True
                extra_changes.append("Trailing stop → `on`")
            elif trailing == "off":
                config.TRAILING_STOP_ENABLED = False
                extra_changes.append("Trailing stop → `off`")

            # ── MEASURED MOVE ────────────────────────────────────────────────
            if measuredmove == "on":
                config.MEASURED_MOVE_ENABLED = True
                extra_changes.append("Measured Move TP → `on`")
            elif measuredmove == "off":
                config.MEASURED_MOVE_ENABLED = False
                extra_changes.append("Measured Move TP → `off`")

            # ── LIVERMORE ────────────────────────────────────────────────────
            if livermore == "on":
                config.LIVERMORE_ENABLED = True
                if config.QUANT_MODE:
                    config.QUANT_MODE = False
                    extra_changes.append("Livermore → `on` (QUANT_MODE désactivé auto)")
                else:
                    extra_changes.append("Livermore scaling-in → `on`")
            elif livermore == "off":
                config.LIVERMORE_ENABLED = False
                extra_changes.append("Livermore → `off`")

            # ── Activation automatique des flags MTF selon la stratégie ─────
            if strategie == "fractal_smc":
                config.SMC_FRACTAL_ENABLED = True
                config.MTF_SMC_ENABLED     = True   # partage le chargement multi-TF
                extra_changes.append("Fractal SMC → `activé` (H4+H1+M30+M5/M1, Circuit Breaker)")
            elif strategie == "mtfsmc":
                config.MTF_SMC_ENABLED = True
                extra_changes.append("MTF-SMC → `activé` (H4→H1 consensus)")
            elif strategie not in (None, "fractal_smc", "mtfsmc"):
                # Désactiver les modes MTF si on revient à une stratégie classique
                config.SMC_FRACTAL_ENABLED = False

            # ── Démarrage effectif ─────────────────────────────────────────
            invert_bool = (
                True  if invert == "on"  else
                False if invert == "off" else
                None
            )
            result, changes = bot_c.start(
                mode      = mode,
                strategy  = strategie,
                risk      = risk,
                timeframe = timeframe,
                pair      = paire,
                invert    = invert_bool,
            )
            all_changes = changes + extra_changes

            # ── Reset tableau live au démarrage ────────────────────────────
            self._table_msg          = None
            self._trade_rows         = {}
            self._session_closed_pnl = 0.0
            self._trade_counter      = 0

            embed = discord.Embed(
                title=f"Bot démarré — {config.BOT_VERSION}",
                description=_tg_to_discord(result),
                color=_COL_WIN,
            )
            if preset_label:
                embed.add_field(name="Preset", value=f"`{preset_label}`", inline=False)
            embed.add_field(name="Mode",      value=f"`{bot_c.engine.active_mode}`",     inline=True)
            embed.add_field(name="Stratégie", value=f"`{bot_c.engine.active_strategy}`", inline=True)
            embed.add_field(name="Timeframe", value=f"`{bot_c.active_timeframe}`",        inline=True)
            embed.add_field(name="DD jour",   value=f"`{rm.max_dd_pct:.0f}%`" if rm.max_dd_pct < 999 else "`off`", inline=True)
            embed.add_field(name="DD total",  value=f"`{rm.total_dd_pct:.0f}%`" if rm.total_dd_pct < 999 else "`off`", inline=True)
            embed.add_field(name="Régime",    value="🟢" if config.REGIME_DETECTION_ENABLED else "🔴", inline=True)
            embed.add_field(name="Saisonnier",value="🟢" if config.SEASONAL_ENABLED else "🔴", inline=True)
            embed.add_field(name="Brooks PA", value="🟢" if config.BROOKS_H2L2_ENABLED else "🔴", inline=True)
            embed.add_field(name="Kill Zone", value="🟢" if config.TIMING_KILL_ZONE_ENABLED else "🔴", inline=True)
            embed.add_field(name="QUANT",     value="🟢" if config.QUANT_MODE else "🔴", inline=True)
            embed.add_field(name="Trailing",  value="🟢" if config.TRAILING_STOP_ENABLED else "🔴", inline=True)
            embed.add_field(name="Cascade",   value="🟢" if config.CASCADE_FALLBACK_ENABLED else "🔴", inline=True)
            embed.add_field(name="Livermore",    value="🟢" if config.LIVERMORE_ENABLED    else "🔴", inline=True)
            embed.add_field(name="MTF-SMC",      value="🟢" if config.MTF_SMC_ENABLED      else "🔴", inline=True)
            embed.add_field(name="Fractal SMC",  value="🟢" if config.SMC_FRACTAL_ENABLED  else "🔴", inline=True)
            if config.SMC_FRACTAL_ENABLED:
                embed.add_field(
                    name="⚡ Fractal",
                    value=(
                        f"No-SL : `{'on' if config.SMC_FRACTAL_NO_SL_ALIGNED else 'off'}` | "
                        f"M30 Exploit : `{'on' if config.SMC_FRACTAL_M30_EXPLOIT else 'off'}` | "
                        f"Circuit Breaker : `{config.SMC_FRACTAL_MAX_DD_PCT}%`"
                    ),
                    inline=False,
                )
            if all_changes:
                embed.add_field(
                    name="⚙️ Paramètres appliqués",
                    value="\n".join(f"• {c}" for c in all_changes),
                    inline=False,
                )
            _footer(embed)
            await _reply_e(ix, embed)
            about_body = _tg_to_discord(result)
            if all_changes:
                about_body += "\n" + " · ".join(all_changes)
            await self._send_about("Bot démarré", about_body, _COL_WIN)

        # ── /stop ─────────────────────────────────────────────────────────
        @tree.command(name="stop", description="Arrêter le bot (positions conservées)")
        async def cmd_stop(ix: discord.Interaction):
            result = bot_c.stop()
            await _reply(ix, f"Bot arrêté.\n{result}")
            await self._send_about("Bot arrêté", result, _COL_WARN)

        # ── /resume ───────────────────────────────────────────────────────
        @tree.command(name="resume", description="Réactiver le bot après arrêt automatique")
        async def cmd_resume(ix: discord.Interaction):
            bot_c.risk_manager.resume()
            bot_c.resume_panic()
            await _reply(ix, "Bot réactivé manuellement.", color=_COL_WIN)

        # ── /resetdd ──────────────────────────────────────────────────────
        @tree.command(name="resetdd", description="Remettre à zéro le drawdown et réactiver le bot")
        async def cmd_resetdd(ix: discord.Interaction):
            rm = bot_c.risk_manager
            balance = bot_c.executor.get_balance()

            # Snapshot avant reset pour afficher dans le message
            prev_daily_pnl  = rm.daily_pnl
            prev_consec     = rm.consecutive_losses
            prev_peak       = rm.peak_balance

            rm.reset_drawdown(balance)

            embed = discord.Embed(
                title="🔄 Drawdown reset",
                color=_COL_WIN,
            )
            embed.add_field(name="Balance actuelle",   value=f"`{balance:.2f}$`",           inline=True)
            embed.add_field(name="Nouveau peak",       value=f"`{rm.peak_balance:.2f}$`",   inline=True)
            embed.add_field(name="\u200b",             value="\u200b",                      inline=True)
            embed.add_field(name="Daily PnL remis à 0",value=f"`{prev_daily_pnl:+.2f}$`",  inline=True)
            embed.add_field(name="Pertes consec. remises à 0", value=f"`{prev_consec}`",    inline=True)
            embed.add_field(name="Statut",             value="🟢 Bot actif",                inline=True)
            _footer(embed)
            await _reply_e(ix, embed)

        # ── /status ───────────────────────────────────────────────────────
        @tree.command(name="status", description="Statut complet du bot")
        async def cmd_status(ix: discord.Interaction):
            await _reply(ix, bot_c.get_status())

        # ── /balance ──────────────────────────────────────────────────────
        @tree.command(name="balance", description="Solde actuel du compte")
        async def cmd_balance(ix: discord.Interaction):
            bal = bot_c.executor.get_balance()
            await _reply(ix, f"Balance : `{bal:.2f}$`")

        # ── /profit ───────────────────────────────────────────────────────
        @tree.command(name="profit", description="PnL journalier")
        async def cmd_profit(ix: discord.Interaction):
            await _reply(ix, bot_c.tracker.format_daily_summary())

        # ── /dashboard ────────────────────────────────────────────────────
        @tree.command(name="dashboard", description="Vue d'ensemble (balance, trades, news)")
        async def cmd_dashboard(ix: discord.Interaction):
            await _reply(ix, bot_c.get_dashboard())

        # ── /stats ────────────────────────────────────────────────────────
        @tree.command(name="stats", description="Statistiques globales")
        async def cmd_stats(ix: discord.Interaction):
            msg = bot_c.tracker.format_full_stats()
            embed = discord.Embed(description=_tg_to_discord(msg), color=_COL_NEUTRAL)
            embed.set_author(name=f"TRADO {config.BOT_VERSION}  ·  Statistiques")
            await _reply_e(ix, embed)
            await self.send_stats(msg)   # aussi dans le canal mode

        # ── /weekly ───────────────────────────────────────────────────────
        @tree.command(name="weekly", description="Résumé hebdomadaire de performance")
        async def cmd_weekly(ix: discord.Interaction):
            msg = bot_c.tracker.format_weekly_summary()
            await _reply(ix, msg)
            await self.send_stats(msg)

        # ── /trades ───────────────────────────────────────────────────────
        @tree.command(name="trades", description="Positions ouvertes en cours")
        async def cmd_trades(ix: discord.Interaction):
            open_trades = bot_c.executor.get_open_trades()
            if not open_trades:
                await _reply(ix, "Aucun trade ouvert.", ephemeral=True)
                return
            embed = discord.Embed(
                title=f"Trades ouverts ({len(open_trades)})",
                color=_COL_NEUTRAL,
            )
            for t in open_trades:
                icon = "📈" if t.direction == "buy" else "📉"
                embed.add_field(
                    name=f"{icon}  {t.pair}  —  {t.direction.upper()}",
                    value=(
                        f"Entrée `{t.entry}` · SL `{t.stop_loss}` · TP `{t.take_profit}`\n"
                        f"Lot `{t.lot_size}` · `{t.strategy}`"
                    ),
                    inline=False,
                )
            await _reply_e(ix, embed)

        # ── /mode ─────────────────────────────────────────────────────────
        @tree.command(name="mode", description="Changer le mode de trading")
        @app_commands.describe(mode="Mode")
        @app_commands.choices(mode=[
            app_commands.Choice(name="Scalping  (M1/M5)",  value="scalping"),
            app_commands.Choice(name="Daytrading (M15/H1)", value="intraday"),
            app_commands.Choice(name="Swing      (H4/D1)",  value="swing"),
        ])
        async def cmd_mode(ix: discord.Interaction, mode: str):
            _tf = {"scalping": "M5", "intraday": "H1", "swing": "H4"}
            bot_c.engine.set_mode(mode)
            bot_c.active_timeframe = _tf[mode]
            icons = {"scalping": "⚡", "intraday": "📊", "swing": "🌊"}
            cat   = _MODE_CATEGORY.get(mode, mode)
            msg   = f"{icons[mode]} Mode **{mode.upper()}** activé ({_tf[mode]}) → canal `#{config.BOT_VERSION.lower()}` dans `{cat}`"
            await _reply(ix, msg, color=_COL_WIN)

        # ── /preset ───────────────────────────────────────────────────────
        @tree.command(name="preset", description="Activer un preset de configuration TRADO")
        @app_commands.describe(name="Nom du preset (ou 'list' pour voir les disponibles)")
        @app_commands.choices(name=[
            app_commands.Choice(name="📋 Lister les presets",                        value="list"),
            app_commands.Choice(name="⚡ scalping_quant — Auto-cascade M1",          value="scalping_quant"),
            app_commands.Choice(name="🎯 hft_sniper — Micro-scalping HA+H1",         value="hft_sniper"),
            app_commands.Choice(name="🔭 stalking_mtf — Sniper H1→M1 NR7",          value="stalking_mtf"),
            app_commands.Choice(name="🏛️ swing_institutional — SMC/ICT H4",          value="swing_institutional"),
            app_commands.Choice(name="📉 range_mean_reversion — BB+RSI",             value="range_mean_reversion"),
            app_commands.Choice(name="🪙 crypto_flow — 8 cryptos routage par paire", value="crypto_flow"),
            app_commands.Choice(name="⚡ alpha_mode — Micro-profit sub-20s",         value="alpha_mode"),
            app_commands.Choice(name="🚀 trado_velocity — HFT Hybride 24/7",         value="trado_velocity"),
            app_commands.Choice(name="🧠 omega — ICT×SMC OB fresh, sweep, Livermore", value="omega"),
            app_commands.Choice(name="💥 microburst — H4 biais, M1 StatArb, EQH/EQL SL", value="microburst"),
        ])
        async def cmd_preset(ix: discord.Interaction, name: str):
            from presets import apply_preset, list_presets, preset_diff, PRESETS
            import config as cfg

            if name == "list":
                lines = []
                current = getattr(cfg, "ACTIVE_PRESET", "")
                for p in list_presets():
                    marker = " ◀ actif" if p["name"] == current else ""
                    lines.append(f"**`{p['name']}`**{marker}\n*{p['label']}*\n{p['description']}\n")
                embed = discord.Embed(
                    title="Presets TRADO disponibles",
                    description="\n".join(lines),
                    color=_COL_NEUTRAL,
                )
                await _reply_e(ix, embed)
                return

            if name not in PRESETS:
                await _reply(ix, f"Preset inconnu : `{name}`", ephemeral=True)
                return

            # Prévisualisation des changements avant application
            diffs = preset_diff(name)
            try:
                result = apply_preset(name)
                # Synchroniser les attributs d'instance de l'engine avec les nouveaux config.*
                self.bot.engine.active_strategy = cfg.ACTIVE_STRATEGY
                self.bot.engine.active_mode     = cfg.ACTIVE_MODE
            except Exception as exc:
                await _reply(ix, f"Erreur lors de l'application : {exc}", ephemeral=True)
                return

            lines = [f"**Preset `{result['label']}` appliqué**"]
            if result["warnings"]:
                lines.append("\n⚠️ **Conflits détectés :**")
                lines += [f"• {w}" for w in result["warnings"]]
            lines.append(f"\n✅ **{len(result['applied'])} paramètre(s) modifié(s)**")
            if result["applied"]:
                # Afficher les 10 premiers changements max
                shown = result["applied"][:10]
                lines += [f"• `{c}`" for c in shown]
                if len(result["applied"]) > 10:
                    lines.append(f"*… et {len(result['applied']) - 10} autres*")

            embed = discord.Embed(
                title=f"Preset activé : {result['label']}",
                description="\n".join(lines),
                color=_COL_LOSS if result["warnings"] else _COL_WIN,
            )
            await _reply_e(ix, embed)

        # ── /risk ─────────────────────────────────────────────────────────
        @tree.command(name="risk", description="Risque par trade en %")
        @app_commands.describe(pct="Pourcentage (0.1 – 2.0)")
        async def cmd_risk(ix: discord.Interaction, pct: float):
            if bot_c.risk_manager.set_risk(pct):
                await _reply(ix, f"Risque mis à jour : `{pct}%` / trade", color=_COL_WIN)
            else:
                await _reply(ix, f"Invalide. Min 0.1% — Max {config.MAX_RISK_PERCENT}%", ephemeral=True)

        # ── /timeframe ────────────────────────────────────────────────────
        @tree.command(name="timeframe", description="Changer le timeframe")
        @app_commands.describe(tf="Timeframe")
        @app_commands.choices(tf=[
            app_commands.Choice(name=x, value=x)
            for x in ["M1", "M5", "M15", "H1", "H4", "D1"]
        ])
        async def cmd_timeframe(ix: discord.Interaction, tf: str):
            bot_c.active_timeframe = tf
            await _reply(ix, f"Timeframe : `{tf}`")

        # ── /pairs ────────────────────────────────────────────────────────
        @tree.command(name="pairs", description="Liste des paires actives")
        async def cmd_pairs(ix: discord.Interaction):
            active = bot_c.active_pairs
            embed = discord.Embed(
                title=f"Paires actives ({len(active)}/{bot_c.max_open_pairs})",
                description="\n".join(f"• `{p}`" for p in active) or "*Aucune*",
                color=_COL_NEUTRAL,
            )
            await _reply_e(ix, embed)

        # ── /pair ─────────────────────────────────────────────────────────
        @tree.command(name="pair", description="Ajouter ou retirer une paire")
        @app_commands.describe(action="Action", symbol="Symbole ex: XAUUSD")
        @app_commands.choices(action=[
            app_commands.Choice(name="Ajouter",  value="add"),
            app_commands.Choice(name="Retirer",  value="remove"),
        ])
        async def cmd_pair(ix: discord.Interaction, action: str, symbol: str):
            pair = symbol.upper()
            if config.SILVER_MODE_ENABLED:
                pair = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
                bot_c.active_pairs = [pair]
                config.ACTIVE_PAIRS = [pair]
                await _reply(ix, f"Silver Mode actif : seule paire autorisée `{pair}`.", ephemeral=True)
                return
            if pair not in config.ASSET_CONFIG:
                await _reply(ix, f"Paire inconnue : `{pair}`", ephemeral=True)
                return
            if action == "add":
                if pair in bot_c.active_pairs:
                    await _reply(ix, f"`{pair}` est déjà active.", ephemeral=True)
                elif len(bot_c.active_pairs) >= bot_c.max_open_pairs:
                    await _reply(ix, f"Maximum {bot_c.max_open_pairs} paires atteint.", ephemeral=True)
                else:
                    bot_c.active_pairs.append(pair)
                    await _reply(ix, f"`{pair}` ajoutée. Actives : `{', '.join(bot_c.active_pairs)}`", color=_COL_WIN)
            else:
                if pair not in bot_c.active_pairs:
                    await _reply(ix, f"`{pair}` n'est pas active.", ephemeral=True)
                else:
                    bot_c.active_pairs.remove(pair)
                    rest = ", ".join(bot_c.active_pairs) if bot_c.active_pairs else "Aucune"
                    await _reply(ix, f"`{pair}` retirée. Actives : `{rest}`", color=_COL_WIN)

        # ── /news ─────────────────────────────────────────────────────────
        @tree.command(name="news", description="Filtre actualités économiques")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Voir les prochains événements", value="show"),
            app_commands.Choice(name="Activer le filtre",             value="on"),
            app_commands.Choice(name="Désactiver le filtre",          value="off"),
        ])
        async def cmd_news(ix: discord.Interaction, action: str = "show"):
            if action == "off":
                bot_c.news_filter.enabled = False
                await _reply(ix, "Filtre news **désactivé**.")
            elif action == "on":
                bot_c.news_filter.enabled = True
                await _reply(ix, "Filtre news **activé**.", color=_COL_WIN)
            else:
                await _reply(ix, bot_c.news_filter.format_upcoming())

        # ── /strategy ─────────────────────────────────────────────────────
        @tree.command(name="strategy", description="Voir ou changer la stratégie active")
        @app_commands.describe(name="Stratégie (laisser vide = voir la liste)")
        @app_commands.choices(name=[
            app_commands.Choice(name=v, value=k)
            for k, v in _STRAT_LABELS.items()
        ])
        async def cmd_strategy(ix: discord.Interaction, name: Optional[str] = None):
            if name is None:
                active = bot_c.engine.active_strategy
                embed  = discord.Embed(title="Stratégies disponibles", color=_COL_NEUTRAL)
                for k, v in _STRAT_LABELS.items():
                    marker = "  **← actif**" if k == active else ""
                    embed.add_field(name=f"`{k}`", value=v + marker, inline=True)
                await _reply_e(ix, embed)
                return
            if bot_c.engine.set_strategy(name):
                label = _STRAT_LABELS.get(name, name)
                extra = ""
                if name == "pairs" and len(bot_c.active_pairs) < 2:
                    extra = "\n⚠️ Pairs trading : au moins 2 paires actives nécessaires (`/pairs`)."
                await _reply(ix, f"Stratégie : **{label}**{extra}", color=_COL_WIN)
            else:
                await _reply(ix, f"Stratégie inconnue : `{name}`", ephemeral=True)

        # ── /stratblock ───────────────────────────────────────────────────
        @tree.command(
            name="stratblock",
            description="Bloquer / débloquer une stratégie (y compris dans les fallbacks)",
        )
        @app_commands.describe(
            action="Action à effectuer",
            strategie="Stratégie cible",
        )
        @app_commands.choices(
            action=[
                app_commands.Choice(name="disable — bloquer",       value="disable"),
                app_commands.Choice(name="enable  — débloquer",     value="enable"),
                app_commands.Choice(name="status  — voir la liste", value="status"),
            ],
            strategie=[
                app_commands.Choice(name=v, value=k)
                for k, v in _STRAT_LABELS.items()
                if k not in ("auto", "pairs")
            ],
        )
        async def cmd_stratblock(
            ix: discord.Interaction,
            action: str = "status",
            strategie: Optional[str] = None,
        ):
            disabled = config.DISABLED_STRATEGIES

            if action == "status":
                if not disabled:
                    await _reply(ix, "Aucune stratégie bloquée — toutes actives.")
                    return
                embed = discord.Embed(title="🚫 Stratégies bloquées", color=_COL_LOSS)
                blocked_lines = "\n".join(
                    f"`{k}` — {_STRAT_LABELS.get(k, k)}" for k in sorted(disabled)
                )
                embed.description = blocked_lines
                _footer(embed)
                await _reply_e(ix, embed)
                return

            if strategie is None:
                await _reply(ix, "Précise une stratégie avec le paramètre `strategie`.", ephemeral=True)
                return

            if action == "disable":
                if strategie == bot_c.engine.active_strategy:
                    await _reply(
                        ix,
                        f"⚠️ `{strategie}` est la stratégie **active** — change d'abord la stratégie avec `/strategy`.",
                        ephemeral=True,
                    )
                    return
                disabled.add(strategie)
                label = _STRAT_LABELS.get(strategie, strategie)
                await _reply(ix, f"🚫 `{strategie}` (**{label}**) bloqué — ignoré y compris dans les fallbacks.", color=_COL_LOSS)

            elif action == "enable":
                if strategie not in disabled:
                    await _reply(ix, f"`{strategie}` n'était pas bloqué.", ephemeral=True)
                    return
                disabled.discard(strategie)
                label = _STRAT_LABELS.get(strategie, strategie)
                await _reply(ix, f"✅ `{strategie}` (**{label}**) débloqué.", color=_COL_WIN)

        # ── /volatility ───────────────────────────────────────────────────
        @tree.command(name="volatility", description="Analyse HV + GARCH + régime + straddle")
        @app_commands.describe(symbol="Paire ex: XAUUSD")
        async def cmd_volatility(ix: discord.Interaction, symbol: Optional[str] = None):
            pair = (symbol or "").upper() or (bot_c.active_pairs[0] if bot_c.active_pairs else "XAUUSD")
            if not await _safe_defer(ix):
                return
            result = await asyncio.get_event_loop().run_in_executor(
                None, lambda: _run_vol(pair)
            )
            embed = discord.Embed(
                title=f"Volatilité — {pair}",
                description=_tg_to_discord(result),
                color=_COL_NEUTRAL,
            )
            await _reply_e(ix, embed)

        def _run_vol(pair):
            try:
                df = bot_c.get_market_data(pair, bot_c.active_timeframe, bars=100)
                if df is None or len(df) < 30:
                    return "Données insuffisantes."
                model    = bot_c.engine.options_model
                regime   = model.analyze_vol_regime(df, cache_key=f"{pair}_dc")
                sigma    = regime.hv_current / 100
                T        = config.VOL_OPTION_DAYS / 365.0
                close    = float(df["close"].iloc[-1])
                greeks   = model.black_scholes_greeks(close, close, T, sigma, "call")
                straddle = model.straddle_atm(close, sigma, T)
                return model.format_vol_report(pair, regime, greeks, straddle)
            except Exception as e:
                return f"Erreur : {e}"

        # ── /greeks ───────────────────────────────────────────────────────
        @tree.command(name="greeks", description="Grecs Black-Scholes ATM synthétiques")
        @app_commands.describe(symbol="Paire ex: XAUUSD")
        async def cmd_greeks(ix: discord.Interaction, symbol: Optional[str] = None):
            pair = (symbol or "").upper() or (bot_c.active_pairs[0] if bot_c.active_pairs else "XAUUSD")
            if not await _safe_defer(ix):
                return
            try:
                df = bot_c.get_market_data(pair, bot_c.active_timeframe, bars=60)
                if df is None or len(df) < 25:
                    await ix.followup.send("Données insuffisantes.")
                    return
                model    = bot_c.engine.options_model
                close    = float(df["close"].iloc[-1])
                hv_ser   = model.historical_volatility(df["close"], 20)
                sigma    = float(hv_ser.dropna().iloc[-1]) / 100 if len(hv_ser.dropna()) > 0 else 0.15
                T        = config.VOL_OPTION_DAYS / 365.0
                call     = model.black_scholes_greeks(close, close, T, sigma, "call")
                put      = model.black_scholes_greeks(close, close, T, sigma, "put")
                straddle = model.straddle_atm(close, sigma, T)
                if call is None:
                    await ix.followup.send("Calcul BS impossible (scipy requis).")
                    return
                embed = discord.Embed(title=f"Grecs Black-Scholes — {pair}", color=_COL_NEUTRAL)
                embed.add_field(name="Spot",          value=f"`{close:.5f}`",                  inline=True)
                embed.add_field(name="σ annualisé",   value=f"`{sigma*100:.1f}%`",             inline=True)
                embed.add_field(name="Horizon",       value=f"`{config.VOL_OPTION_DAYS}j`",    inline=True)
                embed.add_field(name="CALL Δ",        value=f"`{call.delta:+.4f}`",            inline=True)
                embed.add_field(name="CALL Γ",        value=f"`{call.gamma:.2e}`",             inline=True)
                embed.add_field(name="CALL V",        value=f"`{call.vega:+.5f}`",             inline=True)
                embed.add_field(name="CALL Θ",        value=f"`{call.theta:+.5f}`",            inline=True)
                embed.add_field(name="PUT  Δ",        value=f"`{put.delta:+.4f}`",             inline=True)
                embed.add_field(name="Straddle haut", value=f"`{straddle.breakeven_up:.5f}`",  inline=True)
                embed.add_field(name="Straddle bas",  value=f"`{straddle.breakeven_down:.5f}`",inline=True)
                embed.add_field(name="Move attendu",  value=f"`±{straddle.expected_move_pct:.2f}%`", inline=True)
                await _reply_e(ix, embed)
            except Exception as e:
                await ix.followup.send(f"Erreur : {e}")

        # ── /backtest ─────────────────────────────────────────────────────
        @tree.command(name="backtest", description="Backtest sur données historiques")
        @app_commands.describe(symbol="Paire", strategy="Stratégie", bars="Barres (100–10000)")
        async def cmd_backtest(
            ix: discord.Interaction,
            symbol: Optional[str] = None,
            strategy: Optional[str] = None,
            bars: int = 500,
        ):
            pair  = (symbol or "").upper() or (bot_c.active_pairs[0] if bot_c.active_pairs else "XAUUSD")
            strat = (strategy or "").lower() or bot_c.engine.active_strategy
            bars  = min(max(bars, 100), 10000)
            if not await _safe_defer(ix):
                return
            embed_w = discord.Embed(
                description=f"Backtest en cours...\n**{pair}** · `{strat}` · `{bars}` barres",
                color=_COL_NEUTRAL,
            )
            _footer(embed_w)
            await ix.followup.send(embed=embed_w)
            result_text = await asyncio.get_event_loop().run_in_executor(
                None, lambda: bot_c.run_backtest(pair, strat, bars)
            )
            embed_r = discord.Embed(
                title=f"Backtest — {pair} [{strat}]",
                description=_tg_to_discord(result_text),
                color=_COL_NEUTRAL,
            )
            embed_r.set_author(name=f"TRADO {config.BOT_VERSION}")
            _footer(embed_r)
            await ix.channel.send(embed=embed_r)

        # ── /walkforward ──────────────────────────────────────────────────
        @tree.command(name="walkforward", description="Walk-forward validation (rolling windows)")
        @app_commands.describe(symbol="Paire", strategy="Stratégie", splits="Fenêtres (3–10)")
        async def cmd_walkforward(
            ix: discord.Interaction,
            symbol: Optional[str] = None,
            strategy: Optional[str] = None,
            splits: int = 5,
        ):
            pair   = (symbol or "").upper() or (bot_c.active_pairs[0] if bot_c.active_pairs else "XAUUSD")
            strat  = (strategy or "").lower() or bot_c.engine.active_strategy
            splits = max(3, min(splits, 10))
            bars   = config.BACKTEST_BARS
            if not await _safe_defer(ix):
                return
            embed_w = discord.Embed(
                description=f"Walk-Forward...\n**{pair}** · `{strat}` · {splits} fenêtres",
                color=_COL_NEUTRAL,
            )
            _footer(embed_w)
            await ix.followup.send(embed=embed_w)

            def _run():
                df = bot_c.get_market_data(pair, bot_c.active_timeframe, bars=bars)
                if df is None or len(df) < 200:
                    return "Données insuffisantes (min 200 barres)."
                bot_c.engine.set_strategy(strat)
                return bot_c.backtester.walk_forward(df, bot_c.engine, pair, strat, n_splits=splits)

            result = await asyncio.get_event_loop().run_in_executor(None, _run)
            embed_r = discord.Embed(
                title=f"Walk-Forward — {pair} [{strat}]",
                description=_tg_to_discord(result),
                color=_COL_NEUTRAL,
            )
            embed_r.set_author(name=f"TRADO {config.BOT_VERSION}")
            _footer(embed_r)
            await ix.channel.send(embed=embed_r)

        # ── /backtestall ──────────────────────────────────────────────────
        @tree.command(name="backtestall", description="Backtest global : toutes paires × toutes stratégies")
        @app_commands.describe(bars="Barres (100–1000)", max_pairs="Paires max (1–20)")
        async def cmd_backtestall(
            ix: discord.Interaction,
            bars: int = 300,
            max_pairs: int = 8,
        ):
            bars      = min(max(bars, 100), 1000)
            max_pairs = min(max(max_pairs, 1), 20)
            strats    = [s for s in bot_c.engine.VALID_STRATEGIES if s not in ("pairs", "auto")]
            pairs_pre = bot_c.active_pairs[:max_pairs]
            if not await _safe_defer(ix):
                return
            embed_w = discord.Embed(
                description=(
                    f"Backtest Global en cours...\n"
                    f"**{len(pairs_pre)} paires** × **{len(strats)} stratégies**\n"
                    f"`{bars}` barres | TF `{bot_c.active_timeframe}`\n"
                    "*Cela peut prendre quelques minutes...*"
                ),
                color=_COL_NEUTRAL,
            )
            _footer(embed_w)
            await ix.followup.send(embed=embed_w)
            result_text = await asyncio.get_event_loop().run_in_executor(
                None, lambda: bot_c.run_backtest_global(bars, max_pairs)
            )
            embed_r = discord.Embed(
                title="Backtest Global",
                description=_tg_to_discord(result_text),
                color=_COL_NEUTRAL,
            )
            embed_r.set_author(name=f"TRADO {config.BOT_VERSION}")
            _footer(embed_r)
            await ix.channel.send(embed=embed_r)

        # ── /optimize ─────────────────────────────────────────────────────
        @tree.command(name="optimize", description="Optimisation des paramètres d'une stratégie")
        @app_commands.describe(
            symbol   = "Paire ex: EURUSD",
            strategy = "Stratégie à optimiser",
            method   = "Méthode d'optimisation",
            n_iter   = "Itérations (Random/GA)",
            bars     = "Barres historiques",
        )
        @app_commands.choices(
            strategy=[
                app_commands.Choice(name=s, value=s)
                for s in ["momentum", "meanreversion", "rsimomentum", "rocmomentum", "abcd", "gap"]
            ],
            method=[
                app_commands.Choice(name="Random Search (défaut)", value="random"),
                app_commands.Choice(name="Grid Search (exhaustif)", value="grid"),
                app_commands.Choice(name="Algorithme Génétique",   value="ga"),
            ],
        )
        async def cmd_optimize(
            ix:       discord.Interaction,
            symbol:   Optional[str] = None,
            strategy: Optional[str] = None,
            method:   str = "random",
            n_iter:   int = 50,
            bars:     int = 500,
        ):
            pair  = (symbol or "").upper() or (bot_c.active_pairs[0] if bot_c.active_pairs else "XAUUSD")
            strat = (strategy or "").lower() or bot_c.engine.active_strategy
            bars  = min(max(bars, 150), 2000)
            n_iter = min(max(n_iter, 10), 200)
            method_label = {"grid": "Grid Search", "random": "Random Search", "ga": "Algo Génétique"}.get(method, method)
            if not await _safe_defer(ix):
                return
            embed_w = discord.Embed(
                description=(
                    f"Optimisation en cours...\n"
                    f"**{pair}** · `{strat}` · `{method_label}`\n"
                    f"`{n_iter}` itérations · `{bars}` barres\n"
                    "*Cela peut prendre quelques minutes...*"
                ),
                color=_COL_NEUTRAL,
            )
            _footer(embed_w)
            await ix.followup.send(embed=embed_w)
            result_text = await asyncio.get_event_loop().run_in_executor(
                None, lambda: bot_c.run_optimization(pair, strat, method, n_iter, bars)
            )
            embed_r = discord.Embed(
                title=f"Optimisation — {pair} [{strat}]",
                description=_tg_to_discord(result_text),
                color=_COL_NEUTRAL,
            )
            embed_r.set_author(name=f"TRADO {config.BOT_VERSION}")
            _footer(embed_r)
            await ix.channel.send(embed=embed_r)

        # ── /ml ───────────────────────────────────────────────────────────
        @tree.command(name="ml", description="Meta-Labeler — filtre PoP (Probabilité de Profit)")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut du modèle",                   value="status"),
            app_commands.Choice(name="Re-entraîner sur trades_journal.csv", value="retrain"),
            app_commands.Choice(name="Activer le filtre PoP",              value="on"),
            app_commands.Choice(name="Désactiver le filtre PoP",           value="off"),
        ])
        async def cmd_ml(ix: discord.Interaction, action: str = "status"):
            if action == "retrain":
                if not await _safe_defer(ix):
                    return
                success, msg = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: bot_c.meta_labeler.train(config.LOG_FILE)
                )
                color = _COL_WIN if success else _COL_LOSS
                embed = discord.Embed(
                    title="Meta-Labeler — Re-entraînement",
                    description=_tg_to_discord(msg),
                    color=color,
                )
                _footer(embed)
                await ix.followup.send(embed=embed)

            elif action == "on":
                config.METALABELING_ENABLED = True
                if not bot_c.meta_labeler._trained:
                    await _reply(
                        ix,
                        "⚠️ Meta-Labeler activé mais **non entraîné**.\nUtilisez `/ml retrain` d'abord.",
                        color=_COL_WARN,
                    )
                else:
                    await _reply(ix, "✅ Meta-Labeler **activé** — filtre PoP actif.", color=_COL_WIN)

            elif action == "off":
                config.METALABELING_ENABLED = False
                await _reply(ix, "📴 Meta-Labeler **désactivé** — tous les signaux valides passent.", color=_COL_WARN)

            else:  # status
                enabled_str = "🟢 Activé" if config.METALABELING_ENABLED else "🔴 Désactivé"
                status_msg  = bot_c.meta_labeler.status()
                embed = discord.Embed(
                    title="Meta-Labeler — Statut",
                    description=_tg_to_discord(status_msg) + f"\n\n**Filtre** : {enabled_str}",
                    color=_COL_NEUTRAL if bot_c.meta_labeler._trained else _COL_WARN,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /quant ────────────────────────────────────────────────────────
        @tree.command(name="quant", description="Paramètres du mode quantitatif (SL cap / TP cible)")
        @app_commands.describe(
            parametre="Paramètre à modifier",
            valeur="Valeur en % du capital (ex: 0.6)",
        )
        @app_commands.choices(parametre=[
            app_commands.Choice(name="SL cap  — perte max par trade (%)",   value="sl"),
            app_commands.Choice(name="TP cible — gain cible par trade (%)", value="tp"),
            app_commands.Choice(name="Voir la config actuelle",             value="status"),
        ])
        async def cmd_quant(ix: discord.Interaction, parametre: str, valeur: float = 0.0):
            if parametre == "status":
                embed = discord.Embed(
                    title="Mode Quantitatif — Config",
                    color=_COL_NEUTRAL,
                )
                mode_str = "🟢 Activé" if config.QUANT_MODE else "🔴 Désactivé"
                embed.add_field(name="Mode",    value=mode_str,                        inline=False)
                embed.add_field(name="SL cap",  value=f"`{config.QUANT_SL_PCT}%` du capital → perte max par trade", inline=False)
                embed.add_field(name="TP cible",value=f"`{config.QUANT_TP_PCT}%` du capital → gain cible par trade", inline=False)
                embed.add_field(name="RR implicite", value=f"`{round(config.QUANT_TP_PCT / config.QUANT_SL_PCT, 2)}:1`", inline=False)
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)
                return

            if valeur <= 0 or valeur > 10:
                await _reply(ix, "Valeur invalide. Plage autorisée : `0.01` – `10.0` %", ephemeral=True)
                return

            if parametre == "sl":
                config.QUANT_SL_PCT = round(valeur, 3)
                rr = round(config.QUANT_TP_PCT / config.QUANT_SL_PCT, 2)
                await _reply(
                    ix,
                    f"✅ SL cap mis à jour : `{config.QUANT_SL_PCT}%` du capital\n"
                    f"RR implicite : `{rr}:1`  (TP={config.QUANT_TP_PCT}% / SL={config.QUANT_SL_PCT}%)",
                    color=_COL_WIN,
                )
            elif parametre == "tp":
                config.QUANT_TP_PCT = round(valeur, 3)
                rr = round(config.QUANT_TP_PCT / config.QUANT_SL_PCT, 2)
                await _reply(
                    ix,
                    f"✅ TP cible mis à jour : `{config.QUANT_TP_PCT}%` du capital\n"
                    f"RR implicite : `{rr}:1`  (TP={config.QUANT_TP_PCT}% / SL={config.QUANT_SL_PCT}%)",
                    color=_COL_WIN,
                )

        # ── /mtfsmc ───────────────────────────────────────────────────────
        @tree.command(name="mtfsmc", description="Contrôle de l'analyse SMC Multi-Timeframe (Top-Down)")
        @app_commands.describe(option="Action")
        @app_commands.choices(option=[
            app_commands.Choice(name="Statut — configuration actuelle",              value="status"),
            app_commands.Choice(name="on   — activer la stratégie MTF-SMC",          value="on"),
            app_commands.Choice(name="off  — désactiver MTF-SMC",                    value="off"),
            app_commands.Choice(name="nosl on  — SL structurel pour trades tendance", value="nosl_on"),
            app_commands.Choice(name="nosl off — SL ATR standard sur tous trades",    value="nosl_off"),
        ])
        async def cmd_mtfsmc(ix: discord.Interaction, option: str):
            if option == "status":
                enabled_str = "🟢 Activé" if config.MTF_SMC_ENABLED else "🔴 Désactivé"
                nosl_str    = "🟢 Structurel (large)" if config.MTF_SMC_NO_SL_TREND else "🔴 ATR standard"
                embed = discord.Embed(
                    title="MTF-SMC — Analyse Top-Down Multi-Timeframe",
                    color=_COL_WIN if config.MTF_SMC_ENABLED else _COL_NEUTRAL,
                )
                embed.add_field(name="Statut",         value=enabled_str,     inline=True)
                embed.add_field(name="SL Tendance",    value=nosl_str,        inline=True)
                embed.add_field(name="Couches",        value=" → ".join(config.MTF_SMC_LAYERS), inline=False)
                embed.add_field(name="Exécution",      value=" → ".join(config.MTF_SMC_EXEC_TFS), inline=False)
                embed.add_field(
                    name="Cap SL",
                    value=f"`MTF_SMC_MAX_SL_ATR` = `{config.MTF_SMC_MAX_SL_ATR}`× ATR (protection flash crash)",
                    inline=False,
                )
                embed.add_field(
                    name="Logique SL",
                    value=(
                        "**H4+H1 alignés** → SL = structurel H4 (niveau invalidation macro)\n"
                        "**H1 seul**        → SL = structurel H1 (dernière structure intraday)\n"
                        "**Contre-tendance** → SL = ATR × 1.5"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif option == "on":
                config.MTF_SMC_ENABLED = True
                config.ACTIVE_STRATEGY = "mtfsmc"
                bot_c.engine.active_strategy = "mtfsmc"
                await _reply(
                    ix,
                    "**MTF-SMC activé** — Analyse Top-Down multi-timeframe en ligne.\n"
                    f"Couches : `{'` → `'.join(config.MTF_SMC_LAYERS)}`\n"
                    f"Exécution : `{'` → `'.join(config.MTF_SMC_EXEC_TFS)}`\n"
                    "• BOS H4 → biais macro | H1 → SL structurel | M30 → entrée CHOCH+OB",
                    color=_COL_WIN,
                )

            elif option == "off":
                config.MTF_SMC_ENABLED = False
                config.ACTIVE_STRATEGY = "auto"
                bot_c.engine.active_strategy = "auto"
                await _reply(ix, "MTF-SMC désactivé — retour en mode `auto`.", color=_COL_NEUTRAL)

            elif option == "nosl_on":
                config.MTF_SMC_NO_SL_TREND = True
                await _reply(
                    ix,
                    "**SL structurel activé** pour les trades alignés tendance.\n"
                    "• BUY + H1 haussier → SL = dernier bas structurel H1\n"
                    "• SELL + H1 baissier → SL = dernier haut structurel H1\n"
                    f"• Cap sécurité : `{config.MTF_SMC_MAX_SL_ATR}`× ATR (protection flash crash)",
                    color=_COL_WIN,
                )

            elif option == "nosl_off":
                config.MTF_SMC_NO_SL_TREND = False
                await _reply(ix, "SL retour mode ATR standard (ATR × 1.5) pour tous les trades.", color=_COL_NEUTRAL)

        # ── /smc ──────────────────────────────────────────────────────────
        @tree.command(name="smc", description="Contrôle du moteur H-SMC (mode micro-scalping SMC)")
        @app_commands.describe(option="Action")
        @app_commands.choices(option=[
            app_commands.Choice(name="Statut — voir la configuration H-SMC",     value="status"),
            app_commands.Choice(name="hyper on  — activer le moteur H-SMC M1",   value="hyper_on"),
            app_commands.Choice(name="hyper off — revenir au SMC classique",      value="hyper_off"),
            app_commands.Choice(name="fresh on  — OB vierges uniquement",         value="fresh_on"),
            app_commands.Choice(name="fresh off — accepter les OB retestés",      value="fresh_off"),
        ])
        async def cmd_smc(ix: discord.Interaction, option: str):
            if option == "status":
                hyper_str  = "🟢 Activé"  if config.SMC_HYPER_MODE    else "🔴 Désactivé"
                fresh_str  = "🟢 Activé"  if config.SMC_OB_FRESH_ONLY else "🔴 Désactivé"
                fvg_str    = "🟢 Activé"  if config.SMC_FVG_INSTANT   else "🔴 Désactivé"
                embed = discord.Embed(
                    title="SMC Hyper-Optimisé — Configuration",
                    color=_COL_WIN if config.SMC_HYPER_MODE else _COL_NEUTRAL,
                )
                embed.add_field(name="Mode H-SMC",      value=hyper_str, inline=True)
                embed.add_field(name="OB Vierges",      value=fresh_str, inline=True)
                embed.add_field(name="FVG Instant",     value=fvg_str,   inline=True)
                embed.add_field(
                    name="Paramètres actifs",
                    value=(
                        f"`BOS_PROX_ATR` = `{config.SMC_BOS_PROX_ATR}`× ATR\n"
                        f"`Signal bar`   = `{config.SMC_SIGNAL_BAR_BODY:.0%}` du range\n"
                        f"`Recycler PoP` = `{config.SMC_RECYCLER_INVERT_POP}`\n"
                        f"`Session agnostique` = `{', '.join(sorted(config.SMC_SESSION_AGNOSTIC))}`"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif option == "hyper_on":
                config.SMC_HYPER_MODE = True
                config.QUANT_MODE     = True    # H-SMC exige QUANT_MODE pour la vitesse
                config.LIVERMORE_ENABLED = False
                await _reply(
                    ix,
                    "**H-SMC activé** — Moteur micro-scalping SMC M1 en ligne.\n"
                    "• Chaque BOS M1 = signal immédiat\n"
                    "• FVG Instant entry actif\n"
                    "• QUANT_MODE forcé ON — filtres lents désactivés\n"
                    "• Dead zone désactivée pour métaux/crypto",
                    color=_COL_WIN,
                )

            elif option == "hyper_off":
                config.SMC_HYPER_MODE = False
                await _reply(
                    ix,
                    "H-SMC désactivé — retour au SMC classique (CHOCH + confirmation H1).",
                    color=_COL_NEUTRAL,
                )

            elif option == "fresh_on":
                config.SMC_OB_FRESH_ONLY = True
                await _reply(ix, "OB Fresh Only activé — seuls les Order Blocks vierges sont utilisés.", color=_COL_WIN)

            elif option == "fresh_off":
                config.SMC_OB_FRESH_ONLY = False
                await _reply(ix, "OB Fresh Only désactivé — tous les Order Blocks sont acceptés.", color=_COL_NEUTRAL)

        # ── /smcfractal ───────────────────────────────────────────────────
        @tree.command(
            name="smcfractal",
            description="Architecture SMC Fractale à Biais Directionnel Illimité (H4→H1→M30→M5/M1)",
        )
        @app_commands.describe(option="Action")
        @app_commands.choices(option=[
            app_commands.Choice(name="Statut — configuration actuelle",                     value="status"),
            app_commands.Choice(name="on   — activer la stratégie Fractal SMC",             value="on"),
            app_commands.Choice(name="off  — désactiver Fractal SMC",                       value="off"),
            app_commands.Choice(name="nosl on  — No-SL directionnel (H4+H1 alignés)",      value="nosl_on"),
            app_commands.Choice(name="nosl off — SL structurel H1 standard",               value="nosl_off"),
            app_commands.Choice(name="exploit on  — exploitation CHOCH M30",               value="exploit_on"),
            app_commands.Choice(name="exploit off — désactiver exploit M30",               value="exploit_off"),
            app_commands.Choice(name="scalein on  — pyramidage Livermore sur OB H1",       value="scalein_on"),
            app_commands.Choice(name="scalein off — désactiver scaling-in",                value="scalein_off"),
        ])
        async def cmd_smcfractal(ix: discord.Interaction, option: str):
            if option == "status":
                enabled_str  = "🟢 Activé"  if config.SMC_FRACTAL_ENABLED       else "🔴 Désactivé"
                nosl_str     = "🟢 Actif"   if config.SMC_FRACTAL_NO_SL_ALIGNED  else "🔴 SL standard"
                exploit_str  = "🟢 Actif"   if config.SMC_FRACTAL_M30_EXPLOIT    else "🔴 Désactivé"
                scalein_str  = "🟢 Actif"   if config.SMC_FRACTAL_SCALING_IN     else "🔴 Désactivé"
                eq_str       = "🟢 Actif"   if config.SMC_FRACTAL_EQ_HIGHS_TP   else "🔴 Désactivé"
                embed = discord.Embed(
                    title="SMC Fractal — Architecture à Biais Directionnel Illimité",
                    description=(
                        "**Cascade** : H4 (Ancrage) → H1 (Cerveau) → M30 (Scout) → M5/M1 (Lame)\n"
                        "H4 réinitialise le biais H1 en cas de BOS conflictuel."
                    ),
                    color=_COL_WIN if config.SMC_FRACTAL_ENABLED else _COL_NEUTRAL,
                )
                embed.add_field(name="Stratégie",       value=enabled_str,  inline=True)
                embed.add_field(name="No-SL Direct.",   value=nosl_str,     inline=True)
                embed.add_field(name="Circuit Breaker", value=f"`{config.SMC_FRACTAL_MAX_DD_PCT}%` drawdown max", inline=True)
                embed.add_field(name="M30 Exploit",     value=exploit_str,  inline=True)
                embed.add_field(name="Scaling-In",      value=scalein_str,  inline=True)
                embed.add_field(name="EQ Highs/Lows TP",value=eq_str,       inline=True)
                embed.add_field(
                    name="Logique SL",
                    value=(
                        "**H4+H1 alignés** → `no_sl_fractal` : SL structurel H1 (lot-sizing) — "
                        "bot scale in au lieu de couper ; Circuit Breaker = seul filet réel\n"
                        "**H1 seul**        → `structural_h1` : SL derrière dernier swing H1\n"
                        "**fallback**       → `tight_atr` : ATR × 1.5"
                    ),
                    inline=False,
                )
                embed.add_field(
                    name="Logique TP",
                    value=(
                        "1. Equal Highs/Lows H4 (liquidité institutionnelle macro)\n"
                        "2. Equal Highs/Lows H1\n"
                        "3. Swing structurel H4 → H1 opposé\n"
                        "4. Fallback ATR × 2.5"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif option == "on":
                config.SMC_FRACTAL_ENABLED = True
                config.ACTIVE_STRATEGY     = "fractal_smc"
                bot_c.engine.active_strategy = "fractal_smc"
                await _reply(
                    ix,
                    "**Fractal SMC activé** — Cascade H4→H1→M30→M5/M1\n"
                    f"Circuit Breaker : `{config.SMC_FRACTAL_MAX_DD_PCT}%` drawdown total\n"
                    f"No-SL directionnel : `{'Activé' if config.SMC_FRACTAL_NO_SL_ALIGNED else 'Désactivé'}`\n"
                    f"M30 Exploit : `{'Activé' if config.SMC_FRACTAL_M30_EXPLOIT else 'Désactivé'}`",
                    color=_COL_WIN,
                )

            elif option == "off":
                config.SMC_FRACTAL_ENABLED = False
                config.ACTIVE_STRATEGY     = "auto"
                bot_c.engine.active_strategy = "auto"
                await _reply(ix, "Fractal SMC désactivé — retour en mode `auto`.", color=_COL_NEUTRAL)

            elif option == "nosl_on":
                config.SMC_FRACTAL_NO_SL_ALIGNED = True
                await _reply(
                    ix,
                    "**No-SL directionnel activé** — H4+H1 alignés → bot scale in au lieu de couper.\n"
                    f"Circuit Breaker toujours actif : `{config.SMC_FRACTAL_MAX_DD_PCT}%` drawdown max.",
                    color=_COL_WIN,
                )

            elif option == "nosl_off":
                config.SMC_FRACTAL_NO_SL_ALIGNED = False
                await _reply(
                    ix,
                    "No-SL désactivé — SL structurel H1 standard sur tous les trades Fractal.",
                    color=_COL_NEUTRAL,
                )

            elif option == "exploit_on":
                config.SMC_FRACTAL_M30_EXPLOIT = True
                await _reply(
                    ix,
                    "**M30 Exploit activé** — CHOCH M30 dans la tendance H1 génère des "
                    "trades court-terme jusqu'au prochain OB H1.",
                    color=_COL_WIN,
                )

            elif option == "exploit_off":
                config.SMC_FRACTAL_M30_EXPLOIT = False
                await _reply(ix, "M30 Exploit désactivé.", color=_COL_NEUTRAL)

            elif option == "scalein_on":
                config.SMC_FRACTAL_SCALING_IN = True
                await _reply(
                    ix,
                    f"**Scaling-In Livermore activé** — pyramidage sur OB H1 retesté "
                    f"(max `{config.SMC_FRACTAL_MAX_SCALE_LAYERS}` couches).",
                    color=_COL_WIN,
                )

            elif option == "scalein_off":
                config.SMC_FRACTAL_SCALING_IN = False
                await _reply(ix, "Scaling-In désactivé.", color=_COL_NEUTRAL)

        # ── /silvermode ───────────────────────────────────────────────────
        @tree.command(
            name="silvermode",
            description="Routing dédié XAGUSD : active smc / trap / momentum uniquement, bloque tout le reste.",
        )
        @app_commands.describe(option="Action")
        @app_commands.choices(option=[
            app_commands.Choice(name="status — configuration actuelle",   value="status"),
            app_commands.Choice(name="on     — activer Silver Mode",      value="on"),
            app_commands.Choice(name="off    — désactiver Silver Mode",   value="off"),
        ])
        async def cmd_silvermode(ix: discord.Interaction, option: str):
            from silver_strategy import SILVER_ALLOWED_STRATEGIES, SILVER_PAIRS, _WINDOWS

            if option == "status":
                state = "🟢 Activé" if config.SILVER_MODE_ENABLED else "🔴 Désactivé"
                windows_str = "  ".join(f"`{s:02d}h–{e:02d}h UTC`" for s, e in _WINDOWS)
                embed = discord.Embed(
                    title="Silver Mode — Routing dédié XAGUSD",
                    color=_COL_WIN if config.SILVER_MODE_ENABLED else _COL_NEUTRAL,
                )
                embed.add_field(name="État",             value=state,                                   inline=True)
                embed.add_field(name="Paires ciblées",   value=" / ".join(sorted(SILVER_PAIRS)),        inline=True)
                embed.add_field(name="Fenêtres actives", value=windows_str,                            inline=False)
                embed.add_field(
                    name="Stratégies autorisées",
                    value="\n".join(f"• `{s}`" for s in SILVER_ALLOWED_STRATEGIES),
                    inline=True,
                )
                embed.add_field(
                    name="Logique de routing",
                    value=(
                        "**07–10h UTC (London open)** → `smc` (volatile/trending) ou `trap` (ranging)\n"
                        "**13–16h UTC (NY overlap)**  → `momentum` (forte impulsion) / `trap` (volatile) / `smc`\n"
                        "**Hors fenêtre**             → signal bloqué (aucun trade)"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif option == "on":
                config.SILVER_MODE_ENABLED = True
                config.SMC_FRACTAL_ENABLED = True
                config.ACTIVE_STRATEGY = "fractal_smc"
                config.ACTIVE_PAIR = getattr(config, "SILVER_EXECUTION_PAIR", "XAGUSD").upper()
                config.ACTIVE_PAIRS = [config.ACTIVE_PAIR]
                bot_c.engine.active_strategy = "fractal_smc"
                bot_c.active_pairs = list(config.ACTIVE_PAIRS)
                bot_c.max_open_pairs = 1
                await _reply(
                    ix,
                    "**Silver Mode activé**\n"
                    f"Paires : `{' / '.join(sorted(SILVER_PAIRS))}`\n"
                    f"Stratégies autorisées : `{' | '.join(SILVER_ALLOWED_STRATEGIES)}`\n"
                    f"Fenêtres : `07–10h UTC` et `13–16h UTC` — hors fenêtre = bloqué.",
                    color=_COL_WIN,
                )

            elif option == "off":
                config.SILVER_MODE_ENABLED = False
                await _reply(ix, "Silver Mode désactivé — routing standard réactivé sur XAGUSD.", color=_COL_NEUTRAL)

        # ── /invert ───────────────────────────────────────────────────────
        @tree.command(
            name="invert",
            description="Mode contrarian : inverse BUY↔SELL. Global ou par paire.",
        )
        @app_commands.describe(
            option="Action",
            pair=(
                "Paire ciblée (ex: XAUUSD). Vide = action globale. "
                "Utilisé par on/off uniquement."
            ),
        )
        @app_commands.choices(option=[
            app_commands.Choice(name="Voir l'état actuel",           value="status"),
            app_commands.Choice(name="Activer (global ou paire)",    value="on"),
            app_commands.Choice(name="Désactiver (global ou paire)", value="off"),
            app_commands.Choice(name="Effacer toutes les paires",    value="clear"),
        ])
        async def cmd_invert(
            ix: discord.Interaction,
            option: str,
            pair: Optional[str] = None,
        ):
            sym = pair.upper().strip() if pair else None

            if option == "status":
                global_state  = "🟢 Activé" if config.SIGNAL_INVERT else "🔴 Désactivé"
                pair_list = (
                    ", ".join(f"`{p}`" for p in sorted(config.SIGNAL_INVERT_PAIRS))
                    if config.SIGNAL_INVERT_PAIRS
                    else "*(aucune)*"
                )
                embed = discord.Embed(title="Mode Contrarian — Inversion de signal", color=_COL_NEUTRAL)
                embed.add_field(name="Global (toutes paires)", value=global_state, inline=False)
                embed.add_field(name="Paires inversées individuellement", value=pair_list, inline=False)
                embed.add_field(
                    name="Effet",
                    value="• `BUY` → `SELL`  /  `SELL` → `BUY`\n• `SL` ↔ `TP` échangés",
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif option == "on":
                if sym:
                    config.SIGNAL_INVERT_PAIRS.add(sym)
                    await _reply(
                        ix,
                        f"🔄 Inversion activée pour **{sym}** — signaux de cette paire seront inversés.",
                        color=_COL_WARN,
                    )
                else:
                    config.SIGNAL_INVERT = True
                    await _reply(
                        ix,
                        "🔄 Mode contrarian **global activé** — tous les signaux seront inversés.",
                        color=_COL_WARN,
                    )

            elif option == "off":
                if sym:
                    config.SIGNAL_INVERT_PAIRS.discard(sym)
                    await _reply(
                        ix,
                        f"✅ Inversion désactivée pour **{sym}** — signaux normaux sur cette paire.",
                        color=_COL_WIN,
                    )
                else:
                    config.SIGNAL_INVERT = False
                    await _reply(
                        ix,
                        "✅ Mode contrarian **global désactivé** — signaux normaux.",
                        color=_COL_WIN,
                    )

            elif option == "clear":
                n = len(config.SIGNAL_INVERT_PAIRS)
                config.SIGNAL_INVERT_PAIRS.clear()
                await _reply(
                    ix,
                    f"🗑️ {n} paire(s) retirée(s) de la liste d'inversion. Le flag global reste inchangé.",
                    color=_COL_NEUTRAL,
                )

        # ── /dynamictp ────────────────────────────────────────────────────
        @tree.command(name="dynamictp", description="DynamicTP : réduction progressive du TP si le trade reste en perte")
        @app_commands.describe(
            option="Action",
            timeframe="Timeframe à modifier (set uniquement) : M1 M5 M15 M30 H1 H4 D1",
            delai="Durée en secondes avant déclenchement (set uniquement, entier > 0)",
        )
        @app_commands.choices(option=[
            app_commands.Choice(name="Voir l'état actuel",           value="status"),
            app_commands.Choice(name="Activer",                      value="on"),
            app_commands.Choice(name="Désactiver",                   value="off"),
            app_commands.Choice(name="Modifier le délai d'un TF",   value="set"),
        ])
        async def cmd_dynamictp(
            ix: discord.Interaction,
            option: str,
            timeframe: Optional[str] = None,
            delai: Optional[int] = None,
        ):
            _VALID_TF = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")

            if option == "status":
                state      = "🟢 Activé" if config.DYNAMIC_TP_ENABLED else "🔴 Désactivé"
                active_tf  = getattr(bot, "active_timeframe", "?")
                delays_fmt = "  ".join(
                    f"`{tf}` {config.DYNAMIC_TP_SECONDS.get(tf, '?')}s"
                    for tf in _VALID_TF
                )
                tiers = "\n".join(
                    f"• Tier {i+1} (depth ≤ {int(d*100)}%) — "
                    + (f"TP = entry + {int(f*100)}% du TP original" if f >= 0
                       else f"TP = entry − {int(abs(f)*100)}% du SL-dist")
                    for i, (d, f) in enumerate(config.DYNAMIC_TP_TIERS)
                )
                embed = discord.Embed(title="DynamicTP — Réduction progressive du TP", color=_COL_NEUTRAL)
                embed.add_field(name="Statut",           value=state,                                     inline=True)
                embed.add_field(name="TF actif",         value=f"`{active_tf}`",                          inline=True)
                embed.add_field(name="Délai actif",      value=f"`{config.DYNAMIC_TP_SECONDS.get(active_tf, '?')}s`", inline=True)
                embed.add_field(name="Délais par TF",    value=delays_fmt,                                inline=False)
                embed.add_field(name="Tiers configurés", value=tiers,                                     inline=False)
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif option == "on":
                config.DYNAMIC_TP_ENABLED = True
                active_tf = getattr(bot, "active_timeframe", "?")
                delay     = config.DYNAMIC_TP_SECONDS.get(active_tf, "?")
                await _reply(
                    ix,
                    f"✅ DynamicTP **activé** — réduction du TP après `{delay}s` en perte (`{active_tf}`).",
                    color=_COL_WIN,
                )

            elif option == "off":
                config.DYNAMIC_TP_ENABLED = False
                await _reply(ix, "🔴 DynamicTP **désactivé** — TP fixe jusqu'à nouvel ordre.", color=_COL_NEUTRAL)

            elif option == "set":
                if timeframe is None or delai is None:
                    await _reply(ix, "⚠️ Précise `timeframe` et `delai`. Ex : `/dynamictp set timeframe:M1 delai:15`", color=_COL_WARN)
                    return
                tf_up = timeframe.upper()
                if tf_up not in _VALID_TF:
                    await _reply(ix, f"⚠️ Timeframe `{timeframe}` invalide. Valeurs acceptées : {', '.join(_VALID_TF)}", color=_COL_WARN)
                    return
                if delai <= 0:
                    await _reply(ix, "⚠️ Le délai doit être un entier strictement positif (en secondes).", color=_COL_WARN)
                    return
                old = config.DYNAMIC_TP_SECONDS.get(tf_up, "?")
                config.DYNAMIC_TP_SECONDS[tf_up] = delai
                await _reply(
                    ix,
                    f"✅ DynamicTP `{tf_up}` : délai `{old}s` → `{delai}s`",
                    color=_COL_WIN,
                )

        # ── /schedule ─────────────────────────────────────────────────────
        @tree.command(name="schedule", description="Planifier le démarrage/arrêt automatique du bot")
        @app_commands.describe(
            option="Action",
            debut="Heure UTC de début de plage (0-23)",
            fin="Heure UTC de fin de plage (0-23)",
        )
        @app_commands.choices(option=[
            app_commands.Choice(name="Voir toutes les plages",                            value="status"),
            app_commands.Choice(name="Activer avec les plages par défaut (config.py)",   value="on"),
            app_commands.Choice(name="Désactiver la planification (bot non arrêté)",     value="off"),
            app_commands.Choice(name="Ajouter une plage  [debut] [fin]",                 value="add"),
            app_commands.Choice(name="Supprimer une plage  [debut] [fin]",               value="remove"),
            app_commands.Choice(name="Remettre les plages par défaut (config.py)",       value="reset"),
            app_commands.Choice(name="Supprimer toutes les plages",                      value="clear"),
        ])
        async def cmd_schedule(
            ix: discord.Interaction,
            option: str,
            debut: int = -1,
            fin:   int = -1,
        ):
            from bot import TradingBot as _TB
            bot = self.bot
            now_h = __import__("datetime").datetime.utcnow().hour

            def _periods_text(periods):
                if not periods:
                    return "_Aucune plage définie_"
                lines = []
                for s, e in periods:
                    active = _TB._in_schedule(now_h, [(s, e)])
                    tag = " ◀ actif" if active else ""
                    lines.append(f"`{s:02d}:00 → {e:02d}:00 UTC`{tag}")
                return "\n".join(lines)

            # ── status ──
            if option == "status":
                state = "🟢 Activé" if bot.schedule_enabled else "🔴 Désactivé"
                in_any = _TB._in_schedule(now_h, bot.schedule_periods) if bot.schedule_periods else False
                current = "🕐 Dans une fenêtre active" if in_any else (
                    f"⏳ Prochain démarrage : `{_TB._next_start(now_h, bot.schedule_periods)}`"
                    if bot.schedule_periods else "⏳ Aucune plage configurée"
                )
                embed = discord.Embed(title="Schedule — Planification", color=_COL_NEUTRAL)
                embed.add_field(name="Statut",     value=state,                              inline=True)
                embed.add_field(name="Maintenant", value=current,                            inline=True)
                embed.add_field(name="Plages UTC", value=_periods_text(bot.schedule_periods), inline=False)
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)
                return

            # ── off ──
            if option == "off":
                bot.schedule_enabled = False
                await _reply(ix, "🔴 Planification **désactivée**. Le bot conserve son état actuel.", color=_COL_WARN)
                return

            # ── on ──
            if option == "on":
                bot.schedule_periods = list(config.SCHEDULE_DEFAULT_PERIODS)
                bot.schedule_enabled = True
                await _reply(
                    ix,
                    f"✅ Planification **activée** avec les plages par défaut\n"
                    + _periods_text(bot.schedule_periods),
                    color=_COL_WIN,
                )
                return

            # ── reset ──
            if option == "reset":
                bot.schedule_periods = list(config.SCHEDULE_DEFAULT_PERIODS)
                await _reply(
                    ix,
                    f"🔄 Plages réinitialisées (config.py)\n" + _periods_text(bot.schedule_periods),
                    color=_COL_NEUTRAL,
                )
                return

            # ── clear ──
            if option == "clear":
                bot.schedule_periods = []
                await _reply(ix, "🗑 Toutes les plages ont été supprimées.", color=_COL_WARN)
                return

            # ── add / remove — nécessitent debut et fin ──
            if debut < 0 or fin < 0:
                await _reply(ix, "❌ Précise `debut` et `fin` pour cette action.", ephemeral=True)
                return
            if not (0 <= debut <= 23 and 0 <= fin <= 23):
                await _reply(ix, "❌ Heures invalides. Plage : `0` – `23` (UTC).", ephemeral=True)
                return
            if debut == fin:
                await _reply(ix, "❌ L'heure de début et de fin ne peuvent pas être identiques.", ephemeral=True)
                return

            if option == "add":
                if (debut, fin) in bot.schedule_periods:
                    await _reply(ix, f"⚠️ La plage `{debut:02d}:00 → {fin:02d}:00 UTC` existe déjà.", ephemeral=True)
                    return
                bot.schedule_periods.append((debut, fin))
                bot.schedule_periods.sort()
                bot.schedule_enabled = True
                await _reply(
                    ix,
                    f"✅ Plage `{debut:02d}:00 → {fin:02d}:00 UTC` ajoutée\n\n"
                    + _periods_text(bot.schedule_periods),
                    color=_COL_WIN,
                )

            elif option == "remove":
                if (debut, fin) not in bot.schedule_periods:
                    await _reply(ix, f"❌ Plage `{debut:02d}:00 → {fin:02d}:00 UTC` introuvable.", ephemeral=True)
                    return
                bot.schedule_periods.remove((debut, fin))
                await _reply(
                    ix,
                    f"🗑 Plage `{debut:02d}:00 → {fin:02d}:00 UTC` supprimée\n\n"
                    + _periods_text(bot.schedule_periods),
                    color=_COL_WARN,
                )

        # ── /timing ───────────────────────────────────────────────────────
        @tree.command(name="timing", description="Filtre temporel : Kill Zones, Dead Zone, RSI 50, MTF, Saisonnier")
        @app_commands.describe(option="Action à effectuer")
        @app_commands.choices(option=[
            app_commands.Choice(name="Voir la config actuelle",               value="status"),
            app_commands.Choice(name="Activer toutes les options",            value="on"),
            app_commands.Choice(name="Désactiver toutes les options",         value="off"),
            app_commands.Choice(name="Kill Zone ICT — toggle",                value="killzone"),
            app_commands.Choice(name="Dead Zone (10-13h UTC) — toggle",       value="deadzone"),
            app_commands.Choice(name="RSI 50 gate — toggle",                  value="rsi50"),
            app_commands.Choice(name="MTF confirmation — toggle",             value="mtf"),
            app_commands.Choice(name="EMA50 pullback gate — toggle",          value="ema50"),
            app_commands.Choice(name="Candle confirmation gate — toggle",     value="candle"),
            app_commands.Choice(name="Filtre saisonnier — toggle",            value="seasonal"),
        ])
        async def cmd_timing(ix: discord.Interaction, option: str):
            tf = self.bot

            def _s(flag: bool) -> str:
                return "🟢 ON" if flag else "🔴 OFF"

            if option == "status":
                embed = discord.Embed(title="Timing Filter — Config complète", color=_COL_NEUTRAL)
                embed.add_field(name="Kill Zone ICT",       value=_s(config.TIMING_KILL_ZONE_ENABLED),  inline=True)
                embed.add_field(name="Dead Zone (10-13h)",  value=_s(config.DEAD_ZONE_ENABLED),         inline=True)
                embed.add_field(name="RSI 50% gate",        value=_s(config.TIMING_RSI50_GATE),         inline=True)
                embed.add_field(name="MTF confirmation",    value=_s(config.MTF_CONFIRMATION_ENABLED),  inline=True)
                embed.add_field(name="EMA50 pullback",      value=_s(config.EMA50_PULLBACK_ENABLED),    inline=True)
                embed.add_field(name="Candle confirm",      value=_s(config.CANDLE_CONFIRM_ENABLED),    inline=True)
                embed.add_field(name="Saisonnier",          value=_s(config.SEASONAL_ENABLED),          inline=True)
                embed.add_field(name="Hard block saison.",  value=_s(config.SEASONAL_HARD_BLOCK),       inline=True)
                embed.add_field(name="Weekend protect.",    value=_s(config.FRIDAY_CLOSE_ENABLED),      inline=True)
                embed.add_field(
                    name="Plages actives (default)",
                    value=f"`{config.SCHEDULE_DEFAULT_PERIODS}` UTC\n"
                          f"Vendredi off à `{config.FRIDAY_CLOSE_UTC}h` UTC · "
                          f"Dimanche reprise `{config.SUNDAY_RESUME_UTC}h` UTC",
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)
                return

            if option == "on":
                config.TIMING_KILL_ZONE_ENABLED  = True
                config.TIMING_RSI50_GATE         = True
                config.DEAD_ZONE_ENABLED         = True
                config.SEASONAL_ENABLED          = True
                config.PAIR_SCHEDULE_ENABLED     = True
                tf.timing_filter.kill_zone_enabled  = True
                tf.timing_filter.rsi50_gate_enabled = True
                await _reply(ix, "✅ Timing Filter **activé** (Kill Zone + Dead Zone + RSI 50 + Saisonnier)", color=_COL_WIN)

            elif option == "off":
                config.TIMING_KILL_ZONE_ENABLED  = False
                config.TIMING_RSI50_GATE         = False
                config.MTF_CONFIRMATION_ENABLED  = False
                config.DEAD_ZONE_ENABLED         = False
                config.SEASONAL_ENABLED          = False
                config.EMA50_PULLBACK_ENABLED    = False
                config.CANDLE_CONFIRM_ENABLED    = False
                config.PAIR_SCHEDULE_ENABLED     = False
                tf.timing_filter.kill_zone_enabled  = False
                tf.timing_filter.rsi50_gate_enabled = False
                await _reply(ix, "🔴 Timing Filter **désactivé** (toutes les options)", color=_COL_WARN)

            elif option == "killzone":
                config.TIMING_KILL_ZONE_ENABLED = not config.TIMING_KILL_ZONE_ENABLED
                tf.timing_filter.kill_zone_enabled = config.TIMING_KILL_ZONE_ENABLED
                state = "🟢 activé" if config.TIMING_KILL_ZONE_ENABLED else "🔴 désactivé"
                await _reply(ix, f"Kill Zone ICT {state}", color=_COL_WIN if config.TIMING_KILL_ZONE_ENABLED else _COL_WARN)

            elif option == "deadzone":
                config.DEAD_ZONE_ENABLED = not config.DEAD_ZONE_ENABLED
                state = "🟢 activé" if config.DEAD_ZONE_ENABLED else "🔴 désactivé"
                await _reply(
                    ix,
                    f"Dead Zone (10-13h UTC) {state}",
                    color=_COL_WIN if config.DEAD_ZONE_ENABLED else _COL_WARN,
                )

            elif option == "rsi50":
                config.TIMING_RSI50_GATE = not config.TIMING_RSI50_GATE
                tf.timing_filter.rsi50_gate_enabled = config.TIMING_RSI50_GATE
                state = "🟢 activé" if config.TIMING_RSI50_GATE else "🔴 désactivé"
                await _reply(ix, f"RSI 50% gate {state}", color=_COL_WIN if config.TIMING_RSI50_GATE else _COL_WARN)

            elif option == "mtf":
                config.MTF_CONFIRMATION_ENABLED = not config.MTF_CONFIRMATION_ENABLED
                state = "🟢 activé" if config.MTF_CONFIRMATION_ENABLED else "🔴 désactivé"
                await _reply(ix, f"MTF confirmation {state}", color=_COL_WIN if config.MTF_CONFIRMATION_ENABLED else _COL_WARN)

            elif option == "ema50":
                config.EMA50_PULLBACK_ENABLED = not config.EMA50_PULLBACK_ENABLED
                state = "🟢 activé" if config.EMA50_PULLBACK_ENABLED else "🔴 désactivé"
                await _reply(
                    ix,
                    f"EMA50 pullback gate {state} (proximity {config.EMA50_PULLBACK_PCT*100:.1f}%)",
                    color=_COL_WIN if config.EMA50_PULLBACK_ENABLED else _COL_WARN,
                )

            elif option == "candle":
                config.CANDLE_CONFIRM_ENABLED = not config.CANDLE_CONFIRM_ENABLED
                state = "🟢 activé" if config.CANDLE_CONFIRM_ENABLED else "🔴 désactivé"
                await _reply(
                    ix,
                    f"Candle confirmation {state} ({config.CANDLE_CONFIRM_BARS} barres)",
                    color=_COL_WIN if config.CANDLE_CONFIRM_ENABLED else _COL_WARN,
                )

            elif option == "seasonal":
                config.SEASONAL_ENABLED = not config.SEASONAL_ENABLED
                state = "🟢 activé" if config.SEASONAL_ENABLED else "🔴 désactivé"
                await _reply(ix, f"Filtre saisonnier {state}", color=_COL_WIN if config.SEASONAL_ENABLED else _COL_WARN)

        # ── /streakstop ───────────────────────────────────────────────────
        @tree.command(
            name="streakstop",
            description="Arrêt automatique après N pertes consécutives — activer, désactiver ou régler le seuil",
        )
        @app_commands.describe(
            action="Action à effectuer",
            seuil="Nombre de pertes consécutives avant arrêt (1 – 20)",
        )
        @app_commands.choices(action=[
            app_commands.Choice(name="status  — voir l'état actuel",              value="status"),
            app_commands.Choice(name="on      — activer l'arrêt automatique",     value="on"),
            app_commands.Choice(name="off     — désactiver l'arrêt automatique",  value="off"),
            app_commands.Choice(name="set     — changer le seuil de pertes",      value="set"),
            app_commands.Choice(name="reset   — remettre le compteur à zéro",     value="reset"),
        ])
        async def cmd_streakstop(
            ix:     discord.Interaction,
            action: str   = "status",
            seuil:  Optional[int] = None,
        ):
            rm = bot_c.risk_manager

            if action == "status":
                state = "🟢 activé" if rm.consec_stop_enabled else "🔴 désactivé"
                embed = discord.Embed(title="🛑 Streak Stop", color=_COL_NEUTRAL)
                embed.add_field(name="État",              value=state,                                     inline=True)
                embed.add_field(name="Seuil",             value=f"`{rm.max_consec_losses}` pertes",        inline=True)
                embed.add_field(name="Pertes en cours",   value=f"`{rm.consecutive_losses}`",              inline=True)
                embed.add_field(
                    name="Bot actif",
                    value="🟢 oui" if rm.bot_active else "🔴 non (arrêté par streak ou drawdown)",
                    inline=False,
                )
                _footer(embed)
                await _reply_e(ix, embed)
                return

            if action == "on":
                rm.consec_stop_enabled = True
                await _reply(
                    ix,
                    f"🟢 Streak Stop **activé** — arrêt après `{rm.max_consec_losses}` pertes consécutives.",
                    color=_COL_WIN,
                )
                return

            if action == "off":
                rm.consec_stop_enabled = False
                await _reply(
                    ix,
                    "🔴 Streak Stop **désactivé** — le bot ignorera les pertes consécutives.",
                    color=_COL_WARN,
                )
                return

            if action == "reset":
                rm.consecutive_losses = 0
                if not rm.bot_active and rm.consec_stop_enabled:
                    rm.bot_active = True
                await _reply(
                    ix,
                    f"🔄 Compteur remis à zéro (`0/{rm.max_consec_losses}`)."
                    + (" Bot réactivé." if rm.bot_active else ""),
                    color=_COL_WIN,
                )
                return

            # action == "set"
            if seuil is None:
                await _reply(ix, "Préciser le paramètre `seuil` (1 – 20).", ephemeral=True)
                return
            if seuil < 1 or seuil > 20:
                await _reply(ix, "Seuil invalide — plage autorisée : 1 – 20.", ephemeral=True)
                return
            rm.max_consec_losses = seuil
            await _reply(
                ix,
                f"⚙️ Seuil mis à jour : arrêt après **{seuil}** pertes consécutives.\n"
                f"Compteur actuel : `{rm.consecutive_losses}/{seuil}`",
                color=_COL_WIN,
            )

        # ── /lot ──────────────────────────────────────────────────────────
        @tree.command(name="lot", description="Fixer ou désactiver le lot manuel")
        @app_commands.describe(
            action="Action à effectuer",
            valeur="Taille du lot (ex: 0.01, 0.1, 1.0)",
        )
        @app_commands.choices(action=[
            app_commands.Choice(name="Fixer le lot manuellement",                value="set"),
            app_commands.Choice(name="Désactiver — revenir au sizing dynamique", value="off"),
            app_commands.Choice(name="Voir le lot actuel",                       value="status"),
        ])
        async def cmd_lot(ix: discord.Interaction, action: str, valeur: float = 0.0):
            if action == "status":
                if config.FIXED_LOT_ENABLED:
                    desc  = f"Lot fixe actif : `{config.FIXED_LOT}` lot(s)\nSizing dynamique : désactivé"
                    color = _COL_WIN
                else:
                    desc  = f"Sizing dynamique actif (risque={bot_c.risk_manager.risk_pct}%)\nLot fixe : désactivé"
                    color = _COL_NEUTRAL
                await _reply(ix, desc, color=color)
                return

            if action == "off":
                config.FIXED_LOT_ENABLED = False
                await _reply(ix, "Lot fixe désactivé — sizing dynamique actif.", color=_COL_NEUTRAL)
                return

            # action == "set"
            if valeur <= 0 or valeur > 100:
                await _reply(ix, "Valeur invalide. Plage : `0.01` – `100.0`", ephemeral=True)
                return
            config.FIXED_LOT         = round(valeur, 2)
            config.FIXED_LOT_ENABLED = True
            await _reply(
                ix,
                f"Lot fixe activé : `{config.FIXED_LOT}` lot(s) par trade\n"
                f"Le sizing dynamique est suspendu jusqu'à `/lot off`.",
                color=_COL_WIN,
            )

        # ── /modifytrade ──────────────────────────────────────────────────
        @tree.command(name="modifytrade", description="Modifier le SL et/ou TP d'un trade actif")
        @app_commands.describe(
            trade_id="ID du trade (visible dans /trades)",
            sl="Nouveau Stop-Loss (prix exact)",
            tp="Nouveau Take-Profit (prix exact)",
        )
        async def cmd_modifytrade(
            ix: discord.Interaction,
            trade_id: str,
            sl: Optional[float] = None,
            tp: Optional[float] = None,
        ):
            if sl is None and tp is None:
                await _reply(ix, "Spécifier au moins `sl` ou `tp`.", ephemeral=True)
                return

            trade = bot_c.executor.open_trades.get(trade_id)
            if trade is None:
                await _reply(ix, f"Trade `{trade_id}` introuvable.", ephemeral=True)
                return

            new_sl = sl if sl is not None else trade.stop_loss
            new_tp = tp if tp is not None else trade.take_profit

            trade.stop_loss   = new_sl
            trade.take_profit = new_tp
            bot_c.executor.update_sltp_on_broker(trade, new_sl, new_tp)

            parts = []
            if sl is not None:
                parts.append(f"SL → `{new_sl}`")
            if tp is not None:
                parts.append(f"TP → `{new_tp}`")
            await _reply(
                ix,
                f"Trade `{trade_id}` (`{trade.pair}` {trade.direction.upper()}) modifié : "
                + " · ".join(parts),
                color=_COL_WIN,
            )

        # ── /drawdown ─────────────────────────────────────────────────────
        @tree.command(
            name="drawdown",
            description="Gérer les limites de drawdown journalier et total",
        )
        @app_commands.describe(
            journalier="Drawdown journalier max en % — valeur numérique, 'on' ou 'off'",
            total="Drawdown total max en % — valeur numérique, 'on' ou 'off'",
        )
        async def cmd_drawdown(
            ix: discord.Interaction,
            journalier: Optional[str] = None,
            total: Optional[str] = None,
        ):
            rm   = bot_c.risk_manager
            msgs = []

            def _parse(raw: str, attr: str, label: str):
                nonlocal msgs
                r = raw.strip().lower()
                if r == "off":
                    setattr(rm, attr, 999.0)
                    msgs.append(f"{label} : **désactivé**")
                elif r == "on":
                    # Restaurer la valeur config par défaut
                    default = (
                        config.MAX_DAILY_DRAWDOWN_PCT if attr == "max_dd_pct"
                        else config.MAX_TOTAL_DRAWDOWN_PCT
                    )
                    setattr(rm, attr, default)
                    msgs.append(f"{label} : **activé** (`{default}%`)")
                else:
                    try:
                        val = float(r)
                        if val <= 0:
                            raise ValueError
                        setattr(rm, attr, val)
                        msgs.append(f"{label} → `{val}%`")
                    except ValueError:
                        msgs.append(f"{label} : valeur invalide (`{raw}`)")

            if journalier is not None:
                _parse(journalier, "max_dd_pct", "Drawdown journalier")
            if total is not None:
                _parse(total, "total_dd_pct", "Drawdown total")

            if not msgs:
                # Afficher l'état actuel
                j_state = "désactivé" if rm.max_dd_pct >= 999 else f"`{rm.max_dd_pct}%`"
                t_state = "désactivé" if rm.total_dd_pct >= 999 else f"`{rm.total_dd_pct}%`"
                await _reply(
                    ix,
                    f"📉 **Drawdown journalier** : {j_state}\n"
                    f"📊 **Drawdown total**      : {t_state}",
                )
                return

            await _reply(ix, "\n".join(msgs), color=_COL_WIN)

        # ── /sltp ─────────────────────────────────────────────────────────
        @tree.command(
            name="sltp",
            description="Fixer SL/TP en % du prix d'entrée ou repasser en mode auto",
        )
        @app_commands.describe(
            sl="SL en % du prix d'entrée (ex: 0.5) ou 'off' pour mode auto",
            tp="TP en % du prix d'entrée (ex: 1.0) ou 'off' pour mode auto",
        )
        async def cmd_sltp(
            ix: discord.Interaction,
            sl: Optional[str] = None,
            tp: Optional[str] = None,
        ):
            msgs = []

            def _parse_pct(raw: str, attr: str, label: str):
                nonlocal msgs
                r = raw.strip().lower()
                if r == "off":
                    setattr(bot_c, attr, None)
                    msgs.append(f"{label} : **auto** (stratégie)")
                else:
                    try:
                        val = float(r)
                        if val <= 0 or val > 20:
                            raise ValueError
                        setattr(bot_c, attr, val)
                        msgs.append(f"{label} → `{val}%` du prix d'entrée")
                    except ValueError:
                        msgs.append(f"{label} : valeur invalide (`{raw}`) — plage 0.01–20%")

            if sl is not None:
                _parse_pct(sl, "override_sl_pct", "SL")
            if tp is not None:
                _parse_pct(tp, "override_tp_pct", "TP")

            if not msgs:
                sl_state = f"`{bot_c.override_sl_pct}%`" if bot_c.override_sl_pct else "auto"
                tp_state = f"`{bot_c.override_tp_pct}%`" if bot_c.override_tp_pct else "auto"
                await _reply(ix, f"SL : {sl_state}  |  TP : {tp_state}")
                return

            await _reply(ix, "\n".join(msgs), color=_COL_WIN)

        # ── /timetp ───────────────────────────────────────────────────────
        @tree.command(
            name="timetp",
            description="Réduction automatique du TP basée sur le temps écoulé",
        )
        @app_commands.describe(
            etat="Activer ou désactiver le Time-TP",
            action_tp="Action déclenchée après le délai",
            secondes="Délai en secondes avant déclenchement (10 – 86400)",
            retrace="Déclencher seulement si le prix a reculé de X% depuis le TP ('off' = toujours)",
            tp_cible="Pour reduce_to_pct : cible en % de la distance entry→TP (ex: 0.5 = 50%)",
        )
        @app_commands.choices(
            etat=[
                app_commands.Choice(name="Activer",   value="on"),
                app_commands.Choice(name="Désactiver", value="off"),
                app_commands.Choice(name="Statut",    value="status"),
            ],
            action_tp=[
                app_commands.Choice(name="reduce_to_price — déplacer TP au prix actuel",        value="reduce_to_price"),
                app_commands.Choice(name="halve         — couper le TP de 50%",                  value="halve"),
                app_commands.Choice(name="reduce_to_pct — réduire à X% de la distance entry→TP", value="reduce_to_pct"),
                app_commands.Choice(name="close         — fermer le trade immédiatement",         value="close"),
            ],
        )
        async def cmd_timetp(
            ix: discord.Interaction,
            etat: str = "status",
            action_tp: Optional[str] = None,
            secondes: Optional[int] = None,
            retrace: Optional[str] = None,
            tp_cible: Optional[float] = None,
        ):
            bot = bot_c

            if etat == "status":
                state = "🟢 activé" if bot.timetp_enabled else "🔴 désactivé"
                ret   = f"`{bot.timetp_retrace}%`" if bot.timetp_retrace is not None else "off"
                embed = discord.Embed(title="⏱ Time-TP", color=_COL_NEUTRAL)
                embed.add_field(name="État",      value=state,                         inline=True)
                embed.add_field(name="Action",    value=f"`{bot.timetp_action}`",       inline=True)
                embed.add_field(name="Délai",     value=f"`{bot.timetp_seconds}s`",     inline=True)
                embed.add_field(name="Retrace",   value=ret,                           inline=True)
                embed.add_field(name="TP cible",  value=f"`{bot.timetp_tp_cible*100:.0f}%`", inline=True)
                _footer(embed)
                await _reply_e(ix, embed)
                return

            if etat == "off":
                bot.timetp_enabled = False
                await _reply(ix, "Time-TP **désactivé**.")
                return

            # etat == "on"
            if action_tp is not None:
                bot.timetp_action = action_tp
            if secondes is not None:
                if secondes < 10 or secondes > 86400:
                    await _reply(ix, "Délai invalide (10 – 86400 secondes).", ephemeral=True)
                    return
                bot.timetp_seconds = secondes
            if retrace is not None:
                r = retrace.strip().lower()
                if r == "off":
                    bot.timetp_retrace = None
                else:
                    try:
                        bot.timetp_retrace = float(r)
                    except ValueError:
                        await _reply(ix, f"Retrace invalide : `{retrace}`", ephemeral=True)
                        return
            if tp_cible is not None:
                if tp_cible <= 0 or tp_cible >= 1:
                    await _reply(ix, "tp_cible doit être entre 0.0 et 1.0 (ex: 0.5 = 50%).", ephemeral=True)
                    return
                bot.timetp_tp_cible = tp_cible

            bot.timetp_enabled = True
            ret_str = f"`{bot.timetp_retrace}%`" if bot.timetp_retrace is not None else "toujours"
            await _reply(
                ix,
                f"⏱ Time-TP **activé**\n"
                f"Action : `{bot.timetp_action}` · Délai : `{bot.timetp_seconds}s`"
                + (f" · Retrace : {ret_str}" if bot.timetp_retrace is not None else "")
                + (f" · TP cible : `{bot.timetp_tp_cible*100:.0f}%`" if bot.timetp_action == "reduce_to_pct" else ""),
                color=_COL_WIN,
            )

        # ── /timesl ───────────────────────────────────────────────────────
        @tree.command(
            name="timesl",
            description="Resserrement automatique du SL basé sur le temps écoulé",
        )
        @app_commands.describe(
            etat="Activer ou désactiver le Time-SL",
            action_sl="Action déclenchée après le délai",
            secondes="Délai en secondes avant déclenchement (10 – 86400)",
            advance="Déclencher seulement si le prix a avancé de X% vers le TP ('off' = toujours)",
            sl_cible="Pour reduce_to_pct : cible en % de la distance entry→SL (ex: 0.5 = 50%)",
        )
        @app_commands.choices(
            etat=[
                app_commands.Choice(name="Activer",    value="on"),
                app_commands.Choice(name="Désactiver", value="off"),
                app_commands.Choice(name="Statut",     value="status"),
            ],
            action_sl=[
                app_commands.Choice(name="breakeven       — déplacer SL au prix d'entrée",           value="breakeven"),
                app_commands.Choice(name="reduce_to_price — déplacer SL au prix actuel",              value="reduce_to_price"),
                app_commands.Choice(name="halve           — couper la distance entry→SL de 50%",      value="halve"),
                app_commands.Choice(name="reduce_to_pct   — réduire à X% de la distance entry→SL",   value="reduce_to_pct"),
                app_commands.Choice(name="close           — fermer le trade immédiatement",            value="close"),
            ],
        )
        async def cmd_timesl(
            ix: discord.Interaction,
            etat: str = "status",
            action_sl: Optional[str] = None,
            secondes: Optional[int] = None,
            advance: Optional[str] = None,
            sl_cible: Optional[float] = None,
        ):
            bot = bot_c

            if etat == "status":
                state = "🟢 activé" if bot.timesl_enabled else "🔴 désactivé"
                adv   = f"`{bot.timesl_advance}%`" if bot.timesl_advance is not None else "off"
                embed = discord.Embed(title="⏱ Time-SL", color=_COL_NEUTRAL)
                embed.add_field(name="État",      value=state,                              inline=True)
                embed.add_field(name="Action",    value=f"`{bot.timesl_action}`",            inline=True)
                embed.add_field(name="Délai",     value=f"`{bot.timesl_seconds}s`",          inline=True)
                embed.add_field(name="Advance",   value=adv,                                inline=True)
                embed.add_field(name="SL cible",  value=f"`{bot.timesl_sl_cible*100:.0f}%`", inline=True)
                _footer(embed)
                await _reply_e(ix, embed)
                return

            if etat == "off":
                bot.timesl_enabled = False
                await _reply(ix, "Time-SL **désactivé**.")
                return

            # etat == "on"
            if action_sl is not None:
                bot.timesl_action = action_sl
            if secondes is not None:
                if secondes < 10 or secondes > 86400:
                    await _reply(ix, "Délai invalide (10 – 86400 secondes).", ephemeral=True)
                    return
                bot.timesl_seconds = secondes
            if advance is not None:
                a = advance.strip().lower()
                if a == "off":
                    bot.timesl_advance = None
                else:
                    try:
                        bot.timesl_advance = float(a)
                    except ValueError:
                        await _reply(ix, f"Advance invalide : `{advance}`", ephemeral=True)
                        return
            if sl_cible is not None:
                if sl_cible <= 0 or sl_cible >= 1:
                    await _reply(ix, "sl_cible doit être entre 0.0 et 1.0 (ex: 0.5 = 50%).", ephemeral=True)
                    return
                bot.timesl_sl_cible = sl_cible

            bot.timesl_enabled = True
            adv_str = f"`{bot.timesl_advance}%`" if bot.timesl_advance is not None else "toujours"
            await _reply(
                ix,
                f"⏱ Time-SL **activé**\n"
                f"Action : `{bot.timesl_action}` · Délai : `{bot.timesl_seconds}s`"
                + (f" · Advance : {adv_str}" if bot.timesl_advance is not None else "")
                + (f" · SL cible : `{bot.timesl_sl_cible*100:.0f}%`" if bot.timesl_action == "reduce_to_pct" else ""),
                color=_COL_WIN,
            )

        # ── /trailing ─────────────────────────────────────────────────────
        @tree.command(name="trailing", description="Trailing stop adaptatif basé sur ATR")
        @app_commands.describe(
            action    = "Action à effectuer",
            min_profit= "Profit minimum (% du prix) avant activation du trailing (ex: 0.3)",
            atr_mult  = "Distance de trail = ATR × ce multiplicateur (ex: 1.5)",
        )
        @app_commands.choices(action=[
            app_commands.Choice(name="status — voir l'état actuel",   value="status"),
            app_commands.Choice(name="on     — activer le trailing",  value="on"),
            app_commands.Choice(name="off    — désactiver",           value="off"),
        ])
        async def cmd_trailing(
            ix:         discord.Interaction,
            action:     str            = "status",
            min_profit: Optional[float] = None,
            atr_mult:   Optional[float] = None,
        ):
            if action == "status":
                embed = discord.Embed(title="📈 Trailing Stop", color=_COL_NEUTRAL)
                embed.add_field(name="État",       value="🟢 activé" if config.TRAILING_STOP_ENABLED else "🔴 désactivé", inline=True)
                embed.add_field(name="Min profit", value=f"`{config.TRAILING_STOP_MIN_PROFIT_PCT}%`",  inline=True)
                embed.add_field(name="ATR mult",   value=f"`×{config.TRAILING_STOP_ATR_MULT}`",        inline=True)
                embed.add_field(name="Breakeven",  value=f"`{config.TRAILING_BREAKEVEN_RR}×SL`",       inline=True)
                _footer(embed)
                await _reply_e(ix, embed)
                return
            if action == "on":
                config.TRAILING_STOP_ENABLED = True
            elif action == "off":
                config.TRAILING_STOP_ENABLED = False
            msgs = [f"Trailing stop → `{'activé' if config.TRAILING_STOP_ENABLED else 'désactivé'}`"]
            if min_profit is not None:
                if min_profit < 0 or min_profit > 5:
                    await _reply(ix, "min_profit invalide (0.0 – 5.0%).", ephemeral=True)
                    return
                config.TRAILING_STOP_MIN_PROFIT_PCT = min_profit
                msgs.append(f"Min profit → `{min_profit}%`")
            if atr_mult is not None:
                if atr_mult < 0.1 or atr_mult > 10:
                    await _reply(ix, "atr_mult invalide (0.1 – 10).", ephemeral=True)
                    return
                config.TRAILING_STOP_ATR_MULT = atr_mult
                msgs.append(f"ATR mult → `×{atr_mult}`")
            await _reply(ix, "\n".join(msgs), color=_COL_WIN)

        # ── /cascade ──────────────────────────────────────────────────────
        @tree.command(name="cascade", description="Cascade fallback, recycler, rejection trap et Will-Tell")
        @app_commands.describe(
            action   = "Action à effectuer",
            depth    = "Profondeur max de la cascade (1 – 10)",
            recycler = "Perpetual Recycler — recyclage ciblé post-cascade (on/off)",
            trap     = "Rejection Trap — signal trap après mouvement échoué (on/off)",
            willtell = "Filtre Will-Tell — épuisement de swing (on/off)",
        )
        @app_commands.choices(
            action=[
                app_commands.Choice(name="status — voir l'état actuel",       value="status"),
                app_commands.Choice(name="on     — activer la cascade",       value="on"),
                app_commands.Choice(name="off    — désactiver la cascade",    value="off"),
            ],
            recycler=[
                app_commands.Choice(name="on  — activer",   value="on"),
                app_commands.Choice(name="off — désactiver", value="off"),
            ],
            trap=[
                app_commands.Choice(name="on  — activer",   value="on"),
                app_commands.Choice(name="off — désactiver", value="off"),
            ],
            willtell=[
                app_commands.Choice(name="on  — activer",   value="on"),
                app_commands.Choice(name="off — désactiver", value="off"),
            ],
        )
        async def cmd_cascade(
            ix:       discord.Interaction,
            action:   str           = "status",
            depth:    Optional[int]  = None,
            recycler: Optional[str]  = None,
            trap:     Optional[str]  = None,
            willtell: Optional[str]  = None,
        ):
            if action == "status":
                embed = discord.Embed(title="🔗 Cascade & Recycler", color=_COL_NEUTRAL)
                embed.add_field(name="Cascade",         value="🟢" if config.CASCADE_FALLBACK_ENABLED else "🔴",  inline=True)
                embed.add_field(name="Profondeur max",  value=f"`{config.CASCADE_FALLBACK_MAX_DEPTH}`",           inline=True)
                embed.add_field(name="Recycler",        value="🟢" if config.PERPETUAL_RECYCLER_ENABLED else "🔴", inline=True)
                embed.add_field(name="Rejection Trap",  value="🟢" if config.REJECTION_TRAP_ENABLED else "🔴",    inline=True)
                embed.add_field(name="Will-Tell",       value="🟢" if config.WILL_TELL_ENABLED else "🔴",         inline=True)
                embed.add_field(
                    name="Conf min trap",
                    value=f"`{config.REJECTION_TRAP_MIN_CONF:.0%}`",
                    inline=True,
                )
                _footer(embed)
                await _reply_e(ix, embed)
                return
            msgs = []
            if action == "on":
                config.CASCADE_FALLBACK_ENABLED = True
                msgs.append("Cascade → `activée`")
            elif action == "off":
                config.CASCADE_FALLBACK_ENABLED = False
                msgs.append("Cascade → `désactivée`")
            if depth is not None:
                if depth < 1 or depth > 10:
                    await _reply(ix, "Profondeur invalide (1 – 10).", ephemeral=True)
                    return
                config.CASCADE_FALLBACK_MAX_DEPTH = depth
                msgs.append(f"Profondeur → `{depth}`")
            if recycler == "on":
                config.PERPETUAL_RECYCLER_ENABLED = True
                msgs.append("Recycler → `on`")
            elif recycler == "off":
                config.PERPETUAL_RECYCLER_ENABLED = False
                msgs.append("Recycler → `off`")
            if trap == "on":
                config.REJECTION_TRAP_ENABLED = True
                msgs.append("Rejection Trap → `on`")
            elif trap == "off":
                config.REJECTION_TRAP_ENABLED = False
                msgs.append("Rejection Trap → `off`")
            if willtell == "on":
                config.WILL_TELL_ENABLED = True
                msgs.append("Will-Tell → `on`")
            elif willtell == "off":
                config.WILL_TELL_ENABLED = False
                msgs.append("Will-Tell → `off`")
            if not msgs:
                await _reply(ix, "Aucun changement effectué.", ephemeral=True)
                return
            await _reply(ix, "\n".join(msgs), color=_COL_WIN)

        # ── /livermore ────────────────────────────────────────────────────
        @tree.command(name="livermore", description="Scaling-in Livermore — lot divisé en 3 tranches progressives")
        @app_commands.describe(
            action  = "Action à effectuer",
            t2_atr  = "Tranche 2 : avance minimale en ATR (ex: 0.5)",
            t3_atr  = "Tranche 3 : avance minimale en ATR (ex: 1.0)",
        )
        @app_commands.choices(action=[
            app_commands.Choice(name="status — voir l'état actuel",              value="status"),
            app_commands.Choice(name="on     — activer le scaling-in",           value="on"),
            app_commands.Choice(name="off    — désactiver (lot plein d'entrée)", value="off"),
        ])
        async def cmd_livermore(
            ix:     discord.Interaction,
            action: str            = "status",
            t2_atr: Optional[float] = None,
            t3_atr: Optional[float] = None,
        ):
            if action == "status":
                embed = discord.Embed(title="🏛️ Livermore Scaling-In", color=_COL_NEUTRAL)
                embed.add_field(name="État",            value="🟢 activé" if config.LIVERMORE_ENABLED else "🔴 désactivé", inline=True)
                embed.add_field(name="Tranches",        value=f"`{config.LIVERMORE_TRANCHES}`",                            inline=True)
                embed.add_field(name="Poids",           value="`" + " / ".join(f"{w:.0%}" for w in config.LIVERMORE_WEIGHTS) + "`", inline=True)
                embed.add_field(name="T2 seuil ATR",    value=f"`×{config.LIVERMORE_TRANCHE2_ATR}`",                       inline=True)
                embed.add_field(name="T3 seuil ATR",    value=f"`×{config.LIVERMORE_TRANCHE3_ATR}`",                       inline=True)
                if config.QUANT_MODE:
                    embed.add_field(name="⚠️ Note", value="QUANT_MODE actif — Livermore désactivé auto", inline=False)
                _footer(embed)
                await _reply_e(ix, embed)
                return
            msgs = []
            if action == "on":
                if config.QUANT_MODE:
                    config.QUANT_MODE = False
                    msgs.append("QUANT_MODE → `off` (incompatible avec Livermore)")
                config.LIVERMORE_ENABLED = True
                msgs.append("Livermore scaling-in → `activé`")
            elif action == "off":
                config.LIVERMORE_ENABLED = False
                msgs.append("Livermore → `désactivé` (lot plein à l'entrée)")
            if t2_atr is not None:
                if t2_atr <= 0 or t2_atr > 5:
                    await _reply(ix, "t2_atr invalide (0.1 – 5.0).", ephemeral=True)
                    return
                config.LIVERMORE_TRANCHE2_ATR = t2_atr
                msgs.append(f"T2 seuil → `×{t2_atr} ATR`")
            if t3_atr is not None:
                if t3_atr <= 0 or t3_atr > 10:
                    await _reply(ix, "t3_atr invalide (0.1 – 10.0).", ephemeral=True)
                    return
                config.LIVERMORE_TRANCHE3_ATR = t3_atr
                msgs.append(f"T3 seuil → `×{t3_atr} ATR`")
            if not msgs:
                await _reply(ix, "Aucun changement effectué.", ephemeral=True)
                return
            await _reply(ix, "\n".join(msgs), color=_COL_WIN)

        # ── /session ──────────────────────────────────────────────────────
        @tree.command(name="session", description="Session Router — routage stratégie par heure UTC et paire")
        @app_commands.describe(
            action = "Action à effectuer",
            nexus  = "Matrice Nexus (routing pair-spécifique) — on/off",
        )
        @app_commands.choices(
            action=[
                app_commands.Choice(name="status — voir l'état actuel",          value="status"),
                app_commands.Choice(name="on     — activer le session router",   value="on"),
                app_commands.Choice(name="off    — désactiver",                  value="off"),
            ],
            nexus=[
                app_commands.Choice(name="on  — matrice Nexus (pair-spécifique)", value="on"),
                app_commands.Choice(name="off — comportement standard (sessions)", value="off"),
            ],
        )
        async def cmd_session(
            ix:     discord.Interaction,
            action: str           = "status",
            nexus:  Optional[str]  = None,
        ):
            if action == "status":
                embed = discord.Embed(title="🕐 Session Router", color=_COL_NEUTRAL)
                embed.add_field(name="Session Router", value="🟢" if config.SESSION_ROUTER_ENABLED else "🔴", inline=True)
                embed.add_field(name="Nexus Matrix",   value="🟢" if config.NEXUS_ROUTER_ENABLED else "🔴",  inline=True)
                embed.add_field(
                    name="Info",
                    value=(
                        "Le Session Router sélectionne automatiquement la stratégie "
                        "la plus adaptée selon l'heure UTC (London Open, NY Open, Overlap, etc.).\n"
                        "La matrice **Nexus** affine le routing par paire (XAU, FX, indices)."
                    ),
                    inline=False,
                )
                _footer(embed)
                await _reply_e(ix, embed)
                return
            msgs = []
            if action == "on":
                config.SESSION_ROUTER_ENABLED = True
                msgs.append("Session Router → `activé`")
            elif action == "off":
                config.SESSION_ROUTER_ENABLED = False
                msgs.append("Session Router → `désactivé`")
            if nexus == "on":
                config.NEXUS_ROUTER_ENABLED = True
                msgs.append("Nexus Matrix → `on`")
            elif nexus == "off":
                config.NEXUS_ROUTER_ENABLED = False
                msgs.append("Nexus Matrix → `off` (routing sessions standard)")
            if not msgs:
                await _reply(ix, "Aucun changement effectué.", ephemeral=True)
                return
            await _reply(ix, "\n".join(msgs), color=_COL_WIN)

        # ── /perf ─────────────────────────────────────────────────────────
        @tree.command(name="perf", description="Métriques quantitatives : IC, IR, VaR 95%")
        async def cmd_perf(ix: discord.Interaction):
            await ix.response.defer(ephemeral=True)
            text = bot_c.tracker.format_quant_stats()
            embed = discord.Embed(
                title="📐 Métriques Quantitatives",
                description=text,
                color=_COL_NEUTRAL,
            )
            _footer(embed)
            await ix.followup.send(embed=embed, ephemeral=True)

        # ── /panic ────────────────────────────────────────────────────────
        @tree.command(name="panic", description="Circuit breaker / mode contrarian sur détection de panique")
        @app_commands.describe(action="Action à effectuer")
        @app_commands.choices(action=[
            app_commands.Choice(name="status",              value="status"),
            app_commands.Choice(name="off (reset)",         value="off"),
            app_commands.Choice(name="mode circuit_breaker", value="mode_circuit_breaker"),
            app_commands.Choice(name="mode contrarian",     value="mode_contrarian"),
            app_commands.Choice(name="mode off",            value="mode_off"),
        ])
        async def cmd_panic(ix: discord.Interaction, action: str = "status"):
            await ix.response.defer(ephemeral=True)
            pd_inst = bot_c.panic_detector
            import config as cfg

            if action == "off":
                msg = bot_c.resume_panic()
                embed = discord.Embed(title="✅ Panic reset", description=msg, color=_COL_WIN)
            elif action == "mode_circuit_breaker":
                cfg.PANIC_MODE = "circuit_breaker"
                embed = discord.Embed(title="⚙️ Mode Panic", description="Mode → `circuit_breaker` (bot stoppé à la prochaine panique)", color=_COL_NEUTRAL)
            elif action == "mode_contrarian":
                cfg.PANIC_MODE = "contrarian"
                embed = discord.Embed(title="⚙️ Mode Panic", description="Mode → `contrarian` (signaux inversés pendant la panique)", color=_COL_NEUTRAL)
            elif action == "mode_off":
                cfg.PANIC_MODE = "off"
                embed = discord.Embed(title="⚙️ Mode Panic", description="Mode → `off` (détection désactivée)", color=_COL_NEUTRAL)
            else:  # status
                icon = "🔴" if pd_inst.is_active else "🟢"
                lines = [
                    f"**Mode** : `{cfg.PANIC_MODE}`",
                    f"**État** : {icon} {'Actif' if pd_inst.is_active else 'Normal'}",
                    f"**Seuil RSI** : `< {cfg.PANIC_RSI_THRESHOLD}`",
                    f"**Vol spike** : `≥ {cfg.PANIC_VOL_MULT}×`",
                    f"**Sentiment** : `< {cfg.PANIC_SENTIMENT_THRESHOLD}`",
                    f"**Min critères** : `{cfg.PANIC_MIN_CRITERIA}`",
                    f"**Contrarian restant** : `{pd_inst.contrarian_bars_remaining} barres`",
                ]
                embed = discord.Embed(
                    title="🚨 Panic Detector — Statut",
                    description="\n".join(lines),
                    color=_COL_LOSS if pd_inst.is_active else _COL_NEUTRAL,
                )
            _footer(embed)
            await ix.followup.send(embed=embed, ephemeral=True)

        # ── /cpo ──────────────────────────────────────────────────────────
        @tree.command(name="cpo", description="CPO — TP dynamique ML selon conditions de marché")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut du modèle",                  value="status"),
            app_commands.Choice(name="Re-entraîner (50+ trades requis)",  value="retrain"),
            app_commands.Choice(name="Activer le TP dynamique",           value="on"),
            app_commands.Choice(name="Désactiver (retour QUANT_TP_PCT)",  value="off"),
        ])
        async def cmd_cpo(ix: discord.Interaction, action: str = "status"):
            cpo = bot_c.cpo

            if action == "retrain":
                if not await _safe_defer(ix):
                    return
                success, msg = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: cpo.train(config.LOG_FILE)
                )
                color = _COL_WIN if success else _COL_LOSS
                embed = discord.Embed(
                    title="CPO — Re-entraînement",
                    description=_tg_to_discord(msg),
                    color=color,
                )
                _footer(embed)
                await ix.followup.send(embed=embed)

            elif action == "on":
                config.CPO_ENABLED = True
                if not cpo._trained:
                    await _reply(
                        ix,
                        "⚠️ CPO activé mais **non entraîné**.\nUtilisez `/cpo retrain` après 50+ trades.",
                        color=_COL_WARN,
                    )
                else:
                    await _reply(ix, "✅ CPO **activé** — TP dynamique ML actif.", color=_COL_WIN)

            elif action == "off":
                config.CPO_ENABLED = False
                await _reply(
                    ix,
                    f"📴 CPO **désactivé** — TP fixe `{config.QUANT_TP_PCT}%` (QUANT_TP_PCT).",
                    color=_COL_WARN,
                )

            else:  # status
                enabled_str = "🟢 Activé" if config.CPO_ENABLED else "🔴 Désactivé"
                embed = discord.Embed(
                    title="CPO — Conditional Parameter Optimization",
                    description=_tg_to_discord(cpo.status()) + f"\n\n**Module** : {enabled_str}",
                    color=_COL_NEUTRAL if cpo._trained else _COL_WARN,
                )
                embed.add_field(name="TP min", value=f"`{config.CPO_TP_MIN_PCT}%`", inline=True)
                embed.add_field(name="TP max", value=f"`{config.CPO_TP_MAX_PCT}%`", inline=True)
                embed.add_field(name="Retrain", value=f"toutes `{config.CPO_RETRAIN_HOURS}h`", inline=True)
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /seasonal ─────────────────────────────────────────────────────
        @tree.command(name="seasonal", description="Filtre saisonnier Gold (Strauss / Larry Williams)")
        @app_commands.describe(
            action="Action",
            pair="Paire à analyser (défaut : XAUUSD)",
        )
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",              value="status"),
            app_commands.Choice(name="Rapport détaillé (paire)",   value="report"),
            app_commands.Choice(name="Activer",                    value="on"),
            app_commands.Choice(name="Désactiver",                 value="off"),
            app_commands.Choice(name="Hard block — activer",       value="hardblock_on"),
            app_commands.Choice(name="Hard block — désactiver",    value="hardblock_off"),
        ])
        async def cmd_seasonal(
            ix: discord.Interaction,
            action: str = "status",
            pair: str = "XAUUSD",
        ):
            from gold_seasonality import GoldSeasonality
            from datetime import datetime, timezone
            gs  = GoldSeasonality()
            now = datetime.now(timezone.utc).replace(tzinfo=None)

            if action == "report":
                report = gs.report(pair.upper(), now)
                embed  = discord.Embed(
                    title=f"Saisonnalité — {pair.upper()}",
                    description=f"```\n{report}\n```",
                    color=_COL_NEUTRAL,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

            elif action == "on":
                config.SEASONAL_ENABLED = True
                await _reply(ix, "✅ Filtre saisonnier **activé**.", color=_COL_WIN)

            elif action == "off":
                config.SEASONAL_ENABLED = False
                await _reply(ix, "📴 Filtre saisonnier **désactivé**.", color=_COL_WARN)

            elif action == "hardblock_on":
                config.SEASONAL_HARD_BLOCK = True
                await _reply(
                    ix,
                    f"🔒 Hard block saisonnier **activé** (seuil `{config.SEASONAL_HARD_BLOCK_THR}`)",
                    color=_COL_WARN,
                )

            elif action == "hardblock_off":
                config.SEASONAL_HARD_BLOCK = False
                await _reply(ix, "🔓 Hard block saisonnier **désactivé** (mode modifieur).", color=_COL_WIN)

            else:  # status
                score  = gs.get_score(pair.upper(), now)
                fav_b  = gs.is_favorable(pair.upper(), "buy",  now, config.SEASONAL_HARD_BLOCK_THR)
                fav_s  = gs.is_favorable(pair.upper(), "sell", now, config.SEASONAL_HARD_BLOCK_THR)
                embed  = discord.Embed(title="Saisonnalité — Config", color=_COL_NEUTRAL)
                embed.add_field(name="Module",       value="🟢 ON" if config.SEASONAL_ENABLED else "🔴 OFF", inline=True)
                embed.add_field(name="Hard block",   value="🟢 ON" if config.SEASONAL_HARD_BLOCK else "🔴 OFF", inline=True)
                embed.add_field(name="Seuil block",  value=f"`{config.SEASONAL_HARD_BLOCK_THR}`", inline=True)
                embed.add_field(name=f"Score {pair.upper()}", value=f"`{score:+.2f}`", inline=True)
                embed.add_field(name="Buy favorable", value="✅" if fav_b else "❌", inline=True)
                embed.add_field(name="Sell favorable", value="✅" if fav_s else "❌", inline=True)
                embed.add_field(
                    name="Poids",
                    value=f"Mensuel `{config.SEASONAL_MONTHLY_W}` · "
                          f"DOW `{config.SEASONAL_DOW_W}` · "
                          f"TDM `{config.SEASONAL_TDM_W}`",
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /regime ───────────────────────────────────────────────────────
        @tree.command(name="regime", description="Régime de marché — Dow Theory + Ernest Chan (GMM/HMM/Rules)")
        @app_commands.describe(
            action="Action",
            pair="Paire à analyser (défaut : XAUUSD)",
        )
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",            value="status"),
            app_commands.Choice(name="Détecter (paire)",         value="detect"),
            app_commands.Choice(name="Activer la détection",     value="on"),
            app_commands.Choice(name="Désactiver",               value="off"),
            app_commands.Choice(name="Auto-stratégie — activer", value="auto_on"),
            app_commands.Choice(name="Auto-stratégie — désact.", value="auto_off"),
            app_commands.Choice(name="Méthode GMM",              value="gmm"),
            app_commands.Choice(name="Méthode HMM",              value="hmm"),
            app_commands.Choice(name="Méthode Rules (fallback)", value="rules"),
        ])
        async def cmd_regime(
            ix: discord.Interaction,
            action: str = "status",
            pair: str = "XAUUSD",
        ):
            rd = bot_c.regime_detector

            if action == "detect":
                if not await _safe_defer(ix):
                    return
                df = bot_c.get_market_data(pair.upper(), bot_c.active_timeframe, bars=250)
                if df is None or len(df) < 30:
                    await ix.followup.send("Données insuffisantes pour détecter le régime.", ephemeral=True)
                    return
                state  = rd.detect(df, pair.upper())
                report = rd.report(state, pair.upper())
                color  = {
                    "participation": _COL_WIN,
                    "accumulation":  _COL_NEUTRAL,
                    "distribution":  _COL_WARN,
                    "panic":         _COL_LOSS,
                    "range":         _COL_SYSTEM,
                }.get(state.name, _COL_NEUTRAL)
                embed = discord.Embed(
                    title=f"Régime — {pair.upper()}",
                    description=f"```\n{report}\n```",
                    color=color,
                )
                _footer(embed)
                await ix.followup.send(embed=embed, ephemeral=True)

            elif action == "on":
                config.REGIME_DETECTION_ENABLED = True
                await _reply(ix, "✅ Détection de régime **activée**.", color=_COL_WIN)

            elif action == "off":
                config.REGIME_DETECTION_ENABLED = False
                await _reply(ix, "📴 Détection de régime **désactivée**.", color=_COL_WARN)

            elif action == "auto_on":
                config.REGIME_AUTO_STRATEGY = True
                await _reply(ix, "✅ Auto-stratégie selon régime **activée**.", color=_COL_WIN)

            elif action == "auto_off":
                config.REGIME_AUTO_STRATEGY = False
                await _reply(ix, "📴 Auto-stratégie **désactivée** (stratégie fixe).", color=_COL_WARN)

            elif action in ("gmm", "hmm", "rules"):
                config.REGIME_METHOD = action
                rd.method = action
                await _reply(ix, f"Méthode régime → `{action}`", color=_COL_NEUTRAL)

            else:  # status
                embed = discord.Embed(title="Régime de marché — Config", color=_COL_NEUTRAL)
                embed.add_field(name="Module",        value="🟢 ON" if config.REGIME_DETECTION_ENABLED else "🔴 OFF", inline=True)
                embed.add_field(name="Méthode",       value=f"`{config.REGIME_METHOD}`",           inline=True)
                embed.add_field(name="Auto-stratégie",value="🟢 ON" if config.REGIME_AUTO_STRATEGY else "🔴 OFF", inline=True)
                embed.add_field(name="Circuit breaker panic", value="🟢 ON" if config.REGIME_CIRCUIT_BREAKER else "🔴 OFF", inline=True)
                embed.add_field(name="Confiance min", value=f"`{config.REGIME_CONFIDENCE_MIN:.0%}`", inline=True)
                embed.add_field(name="Lookback GMM",  value=f"`{config.REGIME_GMM_LOOKBACK}` barres", inline=True)
                embed.add_field(
                    name="Profils de régime",
                    value=(
                        "`participation` TP×1.2 SL×1.0 Size×1.0 → ICT\n"
                        "`accumulation`  TP×0.8 SL×0.8 Size×0.8 → Supply/Demand\n"
                        "`distribution`  TP×0.9 SL×1.1 Size×0.7 → Supply/Demand\n"
                        "`panic`         TP×1.5 SL×1.5 Size×0.3 → circuit breaker\n"
                        "`range`         TP×0.7 SL×0.7 Size×0.9 → Mean Reversion"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /brooks ───────────────────────────────────────────────────────
        @tree.command(name="brooks", description="Filtres Al Brooks Price Action (H2/L2, spike, micro-gap)")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",                        value="status"),
            app_commands.Choice(name="Tout activer",                         value="on"),
            app_commands.Choice(name="Tout désactiver",                      value="off"),
            app_commands.Choice(name="Always-In filter — toggle",            value="always_in"),
            app_commands.Choice(name="H2/L2 counting — toggle",              value="h2l2"),
            app_commands.Choice(name="Signal bar filter — toggle",           value="signal_bar"),
            app_commands.Choice(name="Spike detection — toggle",             value="spike"),
            app_commands.Choice(name="Micro-gap (breakouts) — toggle",       value="gap"),
            app_commands.Choice(name="Measured Move TP (Leg1=Leg2) — toggle", value="measured_move"),
        ])
        async def cmd_brooks(ix: discord.Interaction, action: str = "status"):
            def _s(flag: bool) -> str:
                return "🟢 ON" if flag else "🔴 OFF"

            if action == "on":
                config.BROOKS_ALWAYS_IN_FILTER  = True
                config.BROOKS_H2L2_ENABLED      = True
                config.BROOKS_SIGNAL_BAR_FILTER = True
                config.BROOKS_SPIKE_FILTER      = True
                config.BROOKS_MICRO_GAP_FILTER  = True
                await _reply(ix, "✅ Tous les filtres Brooks **activés**.", color=_COL_WIN)

            elif action == "off":
                config.BROOKS_ALWAYS_IN_FILTER  = False
                config.BROOKS_H2L2_ENABLED      = False
                config.BROOKS_SIGNAL_BAR_FILTER = False
                config.BROOKS_SPIKE_FILTER      = False
                config.BROOKS_MICRO_GAP_FILTER  = False
                config.BROOKS_MEASURED_MOVE_TP  = False
                await _reply(ix, "📴 Tous les filtres Brooks **désactivés**.", color=_COL_WARN)

            elif action == "always_in":
                config.BROOKS_ALWAYS_IN_FILTER = not config.BROOKS_ALWAYS_IN_FILTER
                state = "🟢 activé" if config.BROOKS_ALWAYS_IN_FILTER else "🔴 désactivé"
                await _reply(ix, f"Always-In filter {state}", color=_COL_WIN if config.BROOKS_ALWAYS_IN_FILTER else _COL_WARN)

            elif action == "h2l2":
                config.BROOKS_H2L2_ENABLED = not config.BROOKS_H2L2_ENABLED
                state = "🟢 activé" if config.BROOKS_H2L2_ENABLED else "🔴 désactivé"
                await _reply(ix, f"H2/L2 counting {state} (fenêtre={config.BROOKS_H2L2_WINDOW} barres)", color=_COL_WIN if config.BROOKS_H2L2_ENABLED else _COL_WARN)

            elif action == "signal_bar":
                config.BROOKS_SIGNAL_BAR_FILTER = not config.BROOKS_SIGNAL_BAR_FILTER
                state = "🟢 activé" if config.BROOKS_SIGNAL_BAR_FILTER else "🔴 désactivé"
                await _reply(ix, f"Signal bar filter {state}", color=_COL_WIN if config.BROOKS_SIGNAL_BAR_FILTER else _COL_WARN)

            elif action == "spike":
                config.BROOKS_SPIKE_FILTER = not config.BROOKS_SPIKE_FILTER
                state = "🟢 activé" if config.BROOKS_SPIKE_FILTER else "🔴 désactivé"
                await _reply(ix, f"Spike detection {state} (min={config.BROOKS_SPIKE_MIN_BARS} barres)", color=_COL_WIN if config.BROOKS_SPIKE_FILTER else _COL_WARN)

            elif action == "gap":
                config.BROOKS_MICRO_GAP_FILTER = not config.BROOKS_MICRO_GAP_FILTER
                state = "🟢 activé" if config.BROOKS_MICRO_GAP_FILTER else "🔴 désactivé"
                await _reply(ix, f"Micro-gap filter {state}", color=_COL_WIN if config.BROOKS_MICRO_GAP_FILTER else _COL_WARN)

            elif action == "measured_move":
                config.BROOKS_MEASURED_MOVE_TP = not config.BROOKS_MEASURED_MOVE_TP
                state = "🟢 activé" if config.BROOKS_MEASURED_MOVE_TP else "🔴 désactivé"
                await _reply(ix, f"Measured Move TP (Leg1=Leg2) {state}", color=_COL_WIN if config.BROOKS_MEASURED_MOVE_TP else _COL_WARN)

            else:  # status
                embed = discord.Embed(
                    title="Al Brooks Price Action — Filtres",
                    color=_COL_NEUTRAL,
                )
                embed.add_field(name="Always-In direction",  value=_s(config.BROOKS_ALWAYS_IN_FILTER),  inline=True)
                embed.add_field(name="H2/L2 counting",       value=_s(config.BROOKS_H2L2_ENABLED),      inline=True)
                embed.add_field(name="Signal bar",           value=_s(config.BROOKS_SIGNAL_BAR_FILTER), inline=True)
                embed.add_field(name="Spike detection",      value=_s(config.BROOKS_SPIKE_FILTER),      inline=True)
                embed.add_field(name="Micro-gap (breakout)", value=_s(config.BROOKS_MICRO_GAP_FILTER),  inline=True)
                embed.add_field(name="Measured Move TP",     value=_s(config.BROOKS_MEASURED_MOVE_TP),  inline=True)
                embed.add_field(
                    name="Paramètres",
                    value=(
                        f"H2/L2 fenêtre : `{config.BROOKS_H2L2_WINDOW}` barres\n"
                        f"Spike min bars : `{config.BROOKS_SPIKE_MIN_BARS}`\n"
                        f"Applicable sur stratégie : `priceaction`"
                    ),
                    inline=False,
                )
                embed.add_field(
                    name="Logique",
                    value=(
                        "**Always-In** : bloque contre le flux institutionnel (EMA21/50)\n"
                        "**H2/L2** : n'entre qu'à la 2e tentative de reprise (correction ABC)\n"
                        "**Signal bar** : bougie précédant l'entrée = trend bar (corps ≥50%)\n"
                        "**Spike** : impulsion institutionnelle requise avant le pullback\n"
                        "**Micro-gap** : breakout sans gap refusé (force insuffisante)\n"
                        "**Measured Move** : TP = Leg1 amplitude depuis l'entrée"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /stalking ──────────────────────────────────────────────────────
        @tree.command(name="stalking", description="Stratégie Stalking Ultime H1→M1 (NR7 + Brooks + filtre institutionnel)")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",                              value="status"),
            app_commands.Choice(name="Activer la stratégie stalking",              value="on"),
            app_commands.Choice(name="Désactiver → retour auto",                  value="off"),
            app_commands.Choice(name="Kill Zone obligatoire — toggle",             value="killzone"),
            app_commands.Choice(name="Couches H1 minimum (3→4→5→3)",              value="htf_layers"),
            app_commands.Choice(name="Extension Fib TP 1.0×→1.618×",             value="fib_ext"),
            app_commands.Choice(name="RR minimum 3→4→5→3",                       value="rr_min"),
            app_commands.Choice(name="NR7→NR4 (période compression)",             value="nr_period"),
        ])
        async def cmd_stalking(ix: discord.Interaction, action: str = "status"):
            def _s(flag: bool) -> str:
                return "🟢 ON" if flag else "🔴 OFF"

            if action == "on":
                self.bot.engine.set_strategy("stalking")
                await _reply(ix, "🎯 Stratégie **Stalking Ultime** activée.\nTimeframe conseillé : `M1` · HTF chargé : `H1`", color=_COL_WIN)

            elif action == "off":
                self.bot.engine.set_strategy("auto")
                await _reply(ix, "📴 Stalking désactivé → stratégie **`auto`** (sélection selon régime de marché).", color=_COL_WARN)

            elif action == "killzone":
                config.STALKING_KILL_ZONE_REQ = not config.STALKING_KILL_ZONE_REQ
                state = "obligatoire (London 7-10h / NY 13-16h UTC)" if config.STALKING_KILL_ZONE_REQ else "désactivée (entrée 24h)"
                await _reply(ix, f"Kill Zone : {state}", color=_COL_WIN if config.STALKING_KILL_ZONE_REQ else _COL_WARN)

            elif action == "htf_layers":
                cycle = {3: 4, 4: 5, 5: 3}
                config.STALKING_MIN_HTF_LAYERS = cycle.get(config.STALKING_MIN_HTF_LAYERS, 3)
                await _reply(ix,
                    f"Couches H1 minimum → `{config.STALKING_MIN_HTF_LAYERS}/5`\n"
                    f"Plus strict = moins de faux signaux, moins de trades.",
                    color=_COL_NEUTRAL)

            elif action == "fib_ext":
                config.STALKING_BROOKS_BODY = 0.50   # reset signal bar
                old = getattr(config, "_stalking_fib_ext_toggle", 1.0)
                new_ext = 1.618 if old == 1.0 else 1.0
                config._stalking_fib_ext_toggle = new_ext
                # Recréer l'instance avec le nouvel extension (via mm_engine)
                self.bot.engine.stalking_strat.validator  # accès rapide pour vérifier
                await _reply(ix,
                    f"Extension Fibonacci TP : `×{new_ext:.3f}`\n"
                    f"(`1.0` = symétrie AB=CD · `1.618` = Vague 3 Elliott)",
                    color=_COL_NEUTRAL)

            elif action == "rr_min":
                cycle = {3.0: 4.0, 4.0: 5.0, 5.0: 3.0}
                config.STALKING_RR_MIN = cycle.get(config.STALKING_RR_MIN, 3.0)
                await _reply(ix,
                    f"RR minimum stalking → `1:{config.STALKING_RR_MIN:.0f}`\n"
                    f"SL M1 micro / TP structurel H1.",
                    color=_COL_NEUTRAL)

            elif action == "nr_period":
                config.STALKING_NR_PERIOD = 4 if config.STALKING_NR_PERIOD == 7 else 7
                await _reply(ix,
                    f"Compression → `NR{config.STALKING_NR_PERIOD}`\n"
                    f"(`NR7` = Toby Crabel standard · `NR4` = plus sensible, plus de setups)",
                    color=_COL_NEUTRAL)

            else:  # status
                embed = discord.Embed(
                    title="🎯 Stalking Ultime — Statut",
                    description=(
                        "Stratégie Multi-Timeframe Sniper : H1 définit le biais institutionnel "
                        "(EMA200, EMA30/150, Dow, RSI, MACD), M1 fournit l'entrée chirurgicale "
                        f"via NR{config.STALKING_NR_PERIOD} + Brooks Signal Bar."
                    ),
                    color=_COL_NEUTRAL,
                )
                active = self.bot.engine.active_strategy == "stalking"
                embed.add_field(name="Stratégie active",      value="🟢 stalking" if active else "⚪ (autre)", inline=True)
                embed.add_field(name="Kill Zone requis",      value=_s(config.STALKING_KILL_ZONE_REQ),           inline=True)
                embed.add_field(name="HTF",                   value=f"`{config.STALKING_HTF_TIMEFRAME}` ({config.STALKING_HTF_BARS} barres)", inline=True)
                embed.add_field(name="EMA Institutional",     value=f"`EMA{config.STALKING_EMA_INST}`",          inline=True)
                embed.add_field(name="Golden Cross",          value=f"`EMA{config.STALKING_EMA_FAST}/{config.STALKING_EMA_SLOW}`", inline=True)
                embed.add_field(name="Couches H1 min",        value=f"`{config.STALKING_MIN_HTF_LAYERS}/5`",     inline=True)
                embed.add_field(name="RSI seuils",            value=f"Bull `>{config.STALKING_RSI_BULL_THR}` Bear `<{config.STALKING_RSI_BEAR_THR}`", inline=True)
                embed.add_field(name="Compression M1",        value=f"`NR{config.STALKING_NR_PERIOD}`",          inline=True)
                embed.add_field(name="Brooks Signal Bar",     value=f"corps `≥{config.STALKING_BROOKS_BODY:.0%}`", inline=True)
                embed.add_field(name="RR minimum",            value=f"`1:{config.STALKING_RR_MIN:.0f}`",         inline=True)
                embed.add_field(name="SL ATR mult",           value=f"`×{config.STALKING_SL_ATR_MULT}`",         inline=True)
                embed.add_field(name="Range NR max",          value=f"`{config.STALKING_MAX_RANGE_ATR}×ATR`",    inline=True)
                embed.add_field(
                    name="Flow d'exécution",
                    value=(
                        "① Biais H1 (5 couches) → ② Kill Zone "
                        "→ ③ NR7 M1 → ④ Brooks SB "
                        "→ ⑤ Entry Stop → ⑥ SL micro / TP H1"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /measuredmove ──────────────────────────────────────────────────
        @tree.command(name="measuredmove", description="Moteur de TP par symétrie AB=CD (Measured Move)")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",                              value="status"),
            app_commands.Choice(name="Activer / Désactiver — toggle",             value="toggle"),
            app_commands.Choice(name="Extension Fibonacci 1.0×↔1.618×",          value="fib_ext"),
            app_commands.Choice(name="Validation Fibonacci BC stricte↔souple",   value="fib_strict"),
            app_commands.Choice(name="Arrondi institutionnel (XAUUSD) — toggle", value="round"),
            app_commands.Choice(name="RR minimum 1.5→2.0→2.5→1.5",              value="rr_min"),
        ])
        async def cmd_measuredmove(ix: discord.Interaction, action: str = "status"):
            def _s(flag: bool) -> str:
                return "🟢 ON" if flag else "🔴 OFF"
            def _ext_label(v: float) -> str:
                return "1.0× (AB=CD standard)" if v == 1.0 else "1.618× (Elliott Vague 3)"

            if action == "toggle":
                config.MEASURED_MOVE_ENABLED = not config.MEASURED_MOVE_ENABLED
                state = "activé" if config.MEASURED_MOVE_ENABLED else "désactivé"
                await _reply(ix,
                    f"Measured Move TP **{state}**.\n"
                    f"{'Chaque signal valide peut voir son TP amélioré si AB=CD détecté.' if config.MEASURED_MOVE_ENABLED else 'TP de la stratégie utilisé tel quel.'}",
                    color=_COL_WIN if config.MEASURED_MOVE_ENABLED else _COL_WARN)

            elif action == "fib_ext":
                old = config.MEASURED_MOVE_FIB_EXT
                config.MEASURED_MOVE_FIB_EXT = 1.618 if old == 1.0 else 1.0
                self.bot.engine.mm_engine.fib_extension = config.MEASURED_MOVE_FIB_EXT
                await _reply(ix,
                    f"Extension Fibonacci → `×{config.MEASURED_MOVE_FIB_EXT:.3f}` ({_ext_label(config.MEASURED_MOVE_FIB_EXT)})\n"
                    f"**1.618×** = cible Vague 3 Elliott, ratios RR massifs mais moins fréquents.",
                    color=_COL_NEUTRAL)

            elif action == "fib_strict":
                # Alterné entre strict (38.2-61.8%) et souple (30-78.6%)
                if config.MEASURED_MOVE_FIB_BC_MAX == 0.618:
                    config.MEASURED_MOVE_FIB_BC_MIN = 0.300
                    config.MEASURED_MOVE_FIB_BC_MAX = 0.786
                    label = "souple (30%–78.6%)"
                else:
                    config.MEASURED_MOVE_FIB_BC_MIN = 0.382
                    config.MEASURED_MOVE_FIB_BC_MAX = 0.618
                    label = "strict (38.2%–61.8%)"
                self.bot.engine.mm_engine.fib_bc_min = config.MEASURED_MOVE_FIB_BC_MIN
                self.bot.engine.mm_engine.fib_bc_max = config.MEASURED_MOVE_FIB_BC_MAX
                await _reply(ix,
                    f"Validation Fibonacci BC → **{label}**\n"
                    f"Strict = moins de patterns mais plus haute probabilité.",
                    color=_COL_NEUTRAL)

            elif action == "round":
                config.MEASURED_MOVE_ROUND_NUMBERS = not config.MEASURED_MOVE_ROUND_NUMBERS
                self.bot.engine.mm_engine.round_numbers = config.MEASURED_MOVE_ROUND_NUMBERS
                state = "activé" if config.MEASURED_MOVE_ROUND_NUMBERS else "désactivé"
                await _reply(ix,
                    f"Arrondi institutionnel **{state}**.\n"
                    f"XAUUSD → ±10$ · NAS100 → ±50pts · US500 → ±5pts",
                    color=_COL_WIN if config.MEASURED_MOVE_ROUND_NUMBERS else _COL_WARN)

            elif action == "rr_min":
                cycle = {1.5: 2.0, 2.0: 2.5, 2.5: 1.5}
                config.MEASURED_MOVE_RR_MIN = cycle.get(config.MEASURED_MOVE_RR_MIN, 1.5)
                self.bot.engine.mm_engine.rr_min = config.MEASURED_MOVE_RR_MIN
                await _reply(ix,
                    f"RR minimum Measured Move → `{config.MEASURED_MOVE_RR_MIN}x`\n"
                    f"Override TP uniquement si MM RR > TP stratégie + 0.5.",
                    color=_COL_NEUTRAL)

            else:  # status
                embed = discord.Embed(
                    title="📐 Measured Move TP — Statut",
                    description=(
                        "Améliore automatiquement le TP de chaque signal valide "
                        "si un pattern AB=CD est détecté. Trois méthodes : "
                        "**ABCD symétrie** · **Range Breakout** · **Measuring Gap**."
                    ),
                    color=_COL_NEUTRAL,
                )
                embed.add_field(name="Activé",                value=_s(config.MEASURED_MOVE_ENABLED),          inline=True)
                embed.add_field(name="Extension Fibonacci",   value=f"`×{config.MEASURED_MOVE_FIB_EXT:.3f}`",  inline=True)
                embed.add_field(name="Validation BC",         value=f"`{config.MEASURED_MOVE_FIB_BC_MIN:.1%}–{config.MEASURED_MOVE_FIB_BC_MAX:.1%}`", inline=True)
                embed.add_field(name="Arrondi institutionnel", value=_s(config.MEASURED_MOVE_ROUND_NUMBERS),   inline=True)
                embed.add_field(name="RR minimum override",   value=f"`{config.MEASURED_MOVE_RR_MIN}x`",       inline=True)
                embed.add_field(name="Seuil d'amélioration",  value="`MM.rr > strat.rr + 0.5`",               inline=True)
                embed.add_field(name="Pivot lookback",        value=f"`{config.MEASURED_MOVE_PIVOT_LB}` barres", inline=True)
                embed.add_field(name="Gap minimum",           value=f"`{config.MEASURED_MOVE_GAP_ATR}×ATR`",   inline=True)
                embed.add_field(name="Range max (breakout)",  value=f"`{config.MEASURED_MOVE_RANGE_ATR}×ATR`", inline=True)
                embed.add_field(
                    name="Stratégies exemptées",
                    value=f"`{', '.join(sorted(config.MEASURED_MOVE_EXEMPT))}`\n(calculent déjà leur projection interne)",
                    inline=False,
                )
                embed.add_field(
                    name="Méthodes de projection",
                    value=(
                        "**ABCD** : pivots A→B→C détectés, D = C + (B−A) × ext\n"
                        "**Range Breakout** : hauteur consolidation projetée depuis la cassure\n"
                        "**Measuring Gap** : amplitude pré-gap reportée au-delà du gap"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /emaslope ──────────────────────────────────────────────────────
        @tree.command(name="emaslope", description="Filtre de pente EMA (évite HL2/AlwaysIn sur EMA plate)")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",                             value="status"),
            app_commands.Choice(name="Activer / Désactiver — toggle",            value="toggle"),
            app_commands.Choice(name="Seuil pente : 0.010%→0.015%→0.025%→0.010%", value="threshold"),
            app_commands.Choice(name="Lookback 3→5→8→3 barres",                  value="lookback"),
        ])
        async def cmd_emaslope(ix: discord.Interaction, action: str = "status"):
            def _s(flag: bool) -> str:
                return "🟢 ON" if flag else "🔴 OFF"

            if action == "toggle":
                config.EMA_SLOPE_FILTER_ENABLED = not config.EMA_SLOPE_FILTER_ENABLED
                state = "activé" if config.EMA_SLOPE_FILTER_ENABLED else "désactivé"
                await _reply(ix,
                    f"Filtre pente EMA **{state}**.\n"
                    f"Stratégies filtrées : `hl2`, `alwaysin`.",
                    color=_COL_WIN if config.EMA_SLOPE_FILTER_ENABLED else _COL_WARN)

            elif action == "threshold":
                cycle = {0.010: 0.015, 0.015: 0.025, 0.025: 0.010}
                config.EMA_SLOPE_MIN_PCT = cycle.get(
                    round(config.EMA_SLOPE_MIN_PCT, 3), 0.015
                )
                await _reply(ix,
                    f"Seuil pente minimum → `{config.EMA_SLOPE_MIN_PCT:.3f}%` sur `{config.EMA_SLOPE_LOOKBACK}` barres\n"
                    f"En dessous = EMA trop plate → HL2/AlwaysIn bloqués.",
                    color=_COL_NEUTRAL)

            elif action == "lookback":
                cycle = {3: 5, 5: 8, 8: 3}
                config.EMA_SLOPE_LOOKBACK = cycle.get(config.EMA_SLOPE_LOOKBACK, 5)
                await _reply(ix,
                    f"Lookback pente → `{config.EMA_SLOPE_LOOKBACK}` barres\n"
                    f"Plus court = plus réactif · Plus long = moins de faux rejets.",
                    color=_COL_NEUTRAL)

            else:  # status
                embed = discord.Embed(
                    title="📐 Filtre Pente EMA — Statut",
                    description=(
                        f"Mesure la variation `%` de `EMA{config.EMA_FAST}` sur les `{config.EMA_SLOPE_LOOKBACK}` "
                        f"dernières barres. Si `|pente| < {config.EMA_SLOPE_MIN_PCT:.3f}%`, "
                        "les stratégies **HL2** et **AlwaysIn** sont bloquées "
                        "(phase de range déguisée, pente insuffisante)."
                    ),
                    color=_COL_NEUTRAL,
                )
                embed.add_field(name="Activé",              value=_s(config.EMA_SLOPE_FILTER_ENABLED), inline=True)
                embed.add_field(name="EMA analysée",        value=f"`EMA{config.EMA_FAST}`",            inline=True)
                embed.add_field(name="Lookback",            value=f"`{config.EMA_SLOPE_LOOKBACK}` barres", inline=True)
                embed.add_field(name="Pente min",           value=f"`{config.EMA_SLOPE_MIN_PCT:.3f}%`", inline=True)
                embed.add_field(name="Stratégies filtrées", value="`hl2`, `alwaysin`",                  inline=True)
                embed.add_field(name="Direction",           value="Positif = haussier · Négatif = baissier", inline=True)
                embed.add_field(
                    name="Logique",
                    value=(
                        "Évite les entrées Brooks sur une EMA quasi-horizontale où "
                        "H2/L2 et Spike génèrent des whipsaws. "
                        "Une pente ≥ 0.015% sur 5 barres ≈ direction institutionnelle claire."
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /hft ───────────────────────────────────────────────────────────
        @tree.command(name="hft", description="HFT Micro-Scalping (Momentum Ignition / Market Making / StatArb)")
        @app_commands.describe(action="Action")
        @app_commands.choices(action=[
            app_commands.Choice(name="Statut actuel",                                    value="status"),
            app_commands.Choice(name="Activer la stratégie HFT",                        value="on"),
            app_commands.Choice(name="Désactiver → retour auto",                        value="off"),
            app_commands.Choice(name="Mode : momentum_ignition↔market_making↔statarb", value="mode"),
            app_commands.Choice(name="Spread max : 0.0004%→0.0006%→0.0002%→0.0004%",  value="spread"),
            app_commands.Choice(name="Kill switch : reset drawdown + pertes consécutives", value="reset"),
            app_commands.Choice(name="Slippage factor : 0.3→0.5→0.7→0.3",             value="slippage"),
            app_commands.Choice(name="Filtre Heikin-Ashi — toggle",                    value="ha"),
            app_commands.Choice(name="RSI 50 Gate — toggle",                           value="rsi50"),
            app_commands.Choice(name="Volume spike requis — toggle",                   value="volume"),
        ])
        async def cmd_hft(ix: discord.Interaction, action: str = "status"):
            def _s(flag: bool) -> str:
                return "🟢 ON" if flag else "🔴 OFF"
            def _mode_label(m: str) -> str:
                labels = {
                    "momentum_ignition": "Momentum Ignition (HA + RSI50 + Volume)",
                    "market_making":     "Market Making (capture spread basse vol)",
                    "statarb":           "StatArb (Z-Score retour à la moyenne)",
                }
                return labels.get(m, m)

            if action == "on":
                config.HFT_ENABLED = True
                self.bot.engine.set_strategy("hft")
                await _reply(
                    ix,
                    f"⚡ Stratégie **HFT Micro-Scalping** activée.\n"
                    f"Mode actif : `{config.HFT_MODE}` — {_mode_label(config.HFT_MODE)}\n"
                    f"Kill switches : DD journalier `{config.HFT_KILL_DAILY_DD_PCT}%` · "
                    f"Pertes consécutives `{config.HFT_KILL_CONSEC_LOSSES}`",
                    color=_COL_WIN,
                )

            elif action == "off":
                config.HFT_ENABLED = False
                self.bot.engine.set_strategy("auto")
                await _reply(
                    ix,
                    "📴 HFT désactivé → stratégie **`auto`** (sélection selon régime de marché).",
                    color=_COL_WARN,
                )

            elif action == "mode":
                cycle = {
                    "momentum_ignition": "market_making",
                    "market_making":     "statarb",
                    "statarb":           "momentum_ignition",
                }
                config.HFT_MODE = cycle.get(config.HFT_MODE, "momentum_ignition")
                self.bot.engine.hft_strat.mode = config.HFT_MODE
                await _reply(
                    ix,
                    f"Mode HFT → `{config.HFT_MODE}`\n"
                    f"{_mode_label(config.HFT_MODE)}",
                    color=_COL_NEUTRAL,
                )

            elif action == "spread":
                cycle = {0.0004: 0.0006, 0.0006: 0.0002, 0.0002: 0.0004}
                config.HFT_MAX_SPREAD_PCT = cycle.get(
                    round(config.HFT_MAX_SPREAD_PCT, 5), 0.0004
                )
                self.bot.engine.hft_strat.max_spread_pct = config.HFT_MAX_SPREAD_PCT
                await _reply(
                    ix,
                    f"Spread max autorisé → `{config.HFT_MAX_SPREAD_PCT:.4%}`\n"
                    f"Au-delà : trade ignoré (coût trop élevé vs profit cible).",
                    color=_COL_NEUTRAL,
                )

            elif action == "reset":
                self.bot.engine.hft_strat.reset_kill_switch()
                await _reply(
                    ix,
                    "🔄 Kill switches HFT réinitialisés.\n"
                    "Drawdown journalier et pertes consécutives remis à zéro.",
                    color=_COL_WIN,
                )

            elif action == "slippage":
                cycle = {0.3: 0.5, 0.5: 0.7, 0.7: 0.3}
                config.HFT_SLIPPAGE_FACTOR = cycle.get(
                    round(config.HFT_SLIPPAGE_FACTOR, 1), 0.5
                )
                self.bot.engine.hft_strat.slippage_factor = config.HFT_SLIPPAGE_FACTOR
                await _reply(
                    ix,
                    f"Slippage factor → `{config.HFT_SLIPPAGE_FACTOR}`\n"
                    f"Slippage estimé = spread × {config.HFT_SLIPPAGE_FACTOR}. "
                    f"Plus élevé = TP ajusté plus conservateur.",
                    color=_COL_NEUTRAL,
                )

            elif action == "ha":
                config.HFT_HA_FILTER = not config.HFT_HA_FILTER
                self.bot.engine.hft_strat.ha_filter = config.HFT_HA_FILTER
                state = "activé" if config.HFT_HA_FILTER else "désactivé"
                await _reply(
                    ix,
                    f"Filtre Heikin-Ashi **{state}**.\n"
                    f"{'3 bougies HA consécutives requises avant entrée.' if config.HFT_HA_FILTER else 'Direction basée sur la dernière bougie standard.'}",
                    color=_COL_WIN if config.HFT_HA_FILTER else _COL_WARN,
                )

            elif action == "rsi50":
                config.HFT_RSI50_GATE = not config.HFT_RSI50_GATE
                self.bot.engine.hft_strat.rsi50_gate = config.HFT_RSI50_GATE
                state = "activé" if config.HFT_RSI50_GATE else "désactivé"
                await _reply(
                    ix,
                    f"RSI 50 Gate **{state}**.\n"
                    f"{'BUY uniquement si RSI>50, SELL si RSI<50.' if config.HFT_RSI50_GATE else 'Gate RSI désactivé — direction basée sur HA uniquement.'}",
                    color=_COL_WIN if config.HFT_RSI50_GATE else _COL_WARN,
                )

            elif action == "volume":
                config.HFT_VOLUME_CONFIRM = not config.HFT_VOLUME_CONFIRM
                self.bot.engine.hft_strat.volume_confirm = config.HFT_VOLUME_CONFIRM
                state = "requis" if config.HFT_VOLUME_CONFIRM else "désactivé"
                await _reply(
                    ix,
                    f"Volume spike **{state}**.\n"
                    f"{'Volume ≥ {:.1f}× moyenne 20 barres requis.'.format(config.HFT_VOLUME_MULT) if config.HFT_VOLUME_CONFIRM else 'Entrée sans confirmation de volume.'}",
                    color=_COL_WIN if config.HFT_VOLUME_CONFIRM else _COL_WARN,
                )

            else:  # status
                ks = self.bot.engine.hft_strat.kill_status
                active = self.bot.engine.active_strategy == "hft"

                embed = discord.Embed(
                    title="⚡ HFT Micro-Scalping — Statut",
                    description=(
                        "Micro-scalping haute fréquence sur barres OHLCV. "
                        "Trois modes : **Momentum Ignition** (HA+RSI50+Volume) · "
                        "**Market Making** (spread basse vol) · **StatArb** (Z-Score). "
                        "Kill switches automatiques sur drawdown et pertes consécutives."
                    ),
                    color=_COL_WIN if (active and not ks["triggered"]) else (
                        _COL_WARN if not active else _COL_LOSS
                    ),
                )
                embed.add_field(
                    name="Stratégie active",
                    value="🟢 hft" if active else "⚪ (autre)",
                    inline=True,
                )
                embed.add_field(name="Activé (config)",  value=_s(config.HFT_ENABLED),   inline=True)
                embed.add_field(name="Mode",             value=f"`{config.HFT_MODE}`",    inline=True)
                embed.add_field(name="Heikin-Ashi",      value=_s(config.HFT_HA_FILTER), inline=True)
                embed.add_field(name="RSI 50 Gate",      value=_s(config.HFT_RSI50_GATE), inline=True)
                embed.add_field(name="Volume spike",     value=_s(config.HFT_VOLUME_CONFIRM), inline=True)
                embed.add_field(name="Spread max",       value=f"`{config.HFT_MAX_SPREAD_PCT:.4%}`", inline=True)
                embed.add_field(name="Slippage factor",  value=f"`{config.HFT_SLIPPAGE_FACTOR}`", inline=True)
                embed.add_field(name="Scan interval",    value=f"`{config.HFT_LOOP_INTERVAL}s`", inline=True)
                embed.add_field(name="SL ATR mult",      value=f"`×{config.HFT_ATR_SL_MULT}`",   inline=True)
                embed.add_field(name="TP ATR mult",      value=f"`×{config.HFT_ATR_TP_MULT}`",   inline=True)
                embed.add_field(name="Corps min",        value=f"`{config.HFT_MIN_BODY_PCT:.0%}`", inline=True)
                embed.add_field(
                    name="Kill Switch — État",
                    value=(
                        f"{'🔴 DÉCLENCHÉ' if ks['triggered'] else '🟢 OK'}\n"
                        f"DD journalier : `{ks['daily_loss_pct']:.2f}%` / `{ks['dd_limit']:.1f}%`\n"
                        f"Pertes consécutives : `{ks['consec_losses']}` / `{ks['losses_limit']}`"
                    ),
                    inline=False,
                )
                embed.add_field(
                    name="Modes disponibles",
                    value=(
                        "`momentum_ignition` — HA 3× + RSI50 + volume spike\n"
                        "`market_making` — range étroit + capture spread implicite\n"
                        "`statarb` — Z-Score >1.8 → retour à la moyenne"
                    ),
                    inline=False,
                )
                _footer(embed)
                await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /rapport ──────────────────────────────────────────────────────
        @tree.command(name="rapport", description="Rapport de session : trades, PnL, win rate par stratégie")
        async def cmd_rapport(ix: discord.Interaction):
            rows   = list(self._trade_rows.values())
            closed = [r for r in rows if r["status"] in ("win", "loss")]
            total  = len(closed)

            if total == 0:
                await _reply(ix, "Aucun trade fermé pour cette session.", ephemeral=True)
                return

            wins   = [r for r in closed if r["status"] == "win"]
            losses = [r for r in closed if r["status"] == "loss"]
            profit = sum(r["pnl"] for r in wins)
            loss   = sum(r["pnl"] for r in losses)
            wr     = len(wins) / total * 100

            # ── par stratégie ─────────────────────────────────────────────
            strat_stats: dict = {}
            for r in closed:
                s = r.get("strategy", "?")
                if s not in strat_stats:
                    strat_stats[s] = {"w": 0, "l": 0}
                if r["status"] == "win":
                    strat_stats[s]["w"] += 1
                else:
                    strat_stats[s]["l"] += 1

            # ── Stats par stratégie ───────────────────────────────────────
            strat_data = defaultdict(lambda: {"total": 0, "wins": 0, "pnl": 0.0})
            for t in closed:
                s = (t.strategy or "?").lower()
                strat_data[s]["total"] += 1
                strat_data[s]["pnl"]   += t.pnl
                if t.pnl > 0:
                    strat_data[s]["wins"] += 1

            # Trier par nombre de trades décroissant
            sorted_strats = sorted(strat_data.items(), key=lambda x: x[1]["total"], reverse=True)

            # ── Embed principal ───────────────────────────────────────────
            pnl_color = _COL_WIN if total_pnl >= 0 else _COL_LOSS
            embed = discord.Embed(
                title=f"Rapport de session — {total} trade{'s' if total > 1 else ''}",
                color=_COL_WIN if profit + loss >= 0 else _COL_LOSS,
            )
            embed.add_field(name="Trades",  value=f"`{total}`",                inline=True)
            embed.add_field(name="Wins",    value=f"`{len(wins)}`",            inline=True)
            embed.add_field(name="Losses",  value=f"`{len(losses)}`",          inline=True)
            embed.add_field(name="Profits", value=f"`+{profit:.2f}$`",         inline=True)
            embed.add_field(name="Pertes",  value=f"`{loss:.2f}$`",            inline=True)
            embed.add_field(name="Win rate",value=f"`{wr:.1f}%`",              inline=True)
            embed.add_field(name="Net",     value=f"`{profit + loss:+.2f}$`",  inline=True)

            if strat_stats:
                lines = []
                for s, d in sorted(strat_stats.items()):
                    t2  = d["w"] + d["l"]
                    wr2 = d["w"] / t2 * 100
                    lines.append(f"`{s:<16}` {d['w']}W / {d['l']}L  →  **{wr2:.0f}%**")
                embed.add_field(
                    name="Stratégies",
                    value="\n".join(lines),
                    inline=False,
                )

            # Best / worst
            best  = max(closed, key=lambda t: t.pnl)
            worst = min(closed, key=lambda t: t.pnl)
            embed.add_field(
                name="🏆 Meilleur trade",
                value=f"`{best.pair}` {best.direction.upper()} · `{best.pnl:+.2f}$`",
                inline=True,
            )
            embed.add_field(
                name="💔 Pire trade",
                value=f"`{worst.pair}` {worst.direction.upper()} · `{worst.pnl:+.2f}$`",
                inline=True,
            )

            _footer(embed)
            await ix.response.send_message(embed=embed, ephemeral=True)

        # ── /help ─────────────────────────────────────────────────────────
        @tree.command(name="help", description="Liste des commandes disponibles")
        async def cmd_help(ix: discord.Interaction):
            embed = discord.Embed(
                title=f"🤖 TRADO {config.BOT_VERSION.upper()}  ·  Aide & Commandes",
                color=_COL_NEUTRAL,
            )

            embed.add_field(
                name="🟢 Contrôle du bot",
                value=(
                    "`/start [preset] [mode] [strategie] [risk] [timeframe] [paire]`\n"
                    "  `[invert] [drawdown_j] [drawdown_t] [regime] [seasonal] [brooks]`\n"
                    "  `[streakstop] [timing] [ml] [quant] [cpo] [panic] [cascade]`\n"
                    "  `[trailing] [measuredmove] [livermore]`\n"
                    "  Stratégies MTF : `mtfsmc` (top-down H4→H1), `fractal_smc` (biais illimité + EQ TP)\n"
                    "`/stop` — Arrêter (positions conservées)\n"
                    "`/resume` — Réactiver après arrêt automatique\n"
                    "`/resetdd` — Reset drawdown + pertes consécutives → bot reprend\n"
                    "`/schedule [on|off|add|remove|reset|clear|status]` — Planifier les plages d'activité\n"
                    "`/invert [on|off|status]` — Mode contrarian (inverse BUY↔SELL et SL↔TP)\n"
                    "`/dynamictp [on|off|status|set]` — DynamicTP : réduction progressive du TP si trade en perte (set tf:M1 delai:15)\n"
                    "`/status` — Statut complet (mode, strat, paires, broker)\n"
                    "`/dashboard` — Vue synthétique (balance, trades ouverts, news)"
                ),
                inline=False,
            )
            embed.add_field(
                name="💰 Compte & Performance",
                value=(
                    "`/balance` — Solde actuel du compte\n"
                    "`/profit` — PnL de la journée\n"
                    "`/rapport` — Rapport de session : trades, PnL, win rate par stratégie\n"
                    "`/stats` — Statistiques globales (WR, PF, Sharpe, DD)\n"
                    "`/perf` — Métriques quant : IC, IR, VaR 95%\n"
                    "`/weekly` — Résumé hebdomadaire\n"
                    "`/trades` — Positions ouvertes en cours\n"
                    "`/modifytrade [id] [sl] [tp]` — Modifier SL/TP d'un trade actif"
                ),
                inline=False,
            )
            embed.add_field(
                name="⚙️ Configuration",
                value=(
                    "`/mode [scalping|intraday|swing]` — Changer le mode de trading\n"
                    "`/preset [nom|list]` — Activer un preset de configuration (scalping_quant, hft_sniper, stalking_mtf…)\n"
                    "`/risk [%]` — Risque par trade (0.1 – 2.0%)\n"
                    "`/lot [set|off|status] [valeur]` — Lot fixe manuel (désactive le sizing dynamique)\n"
                    "`/timeframe [M1|M5|M15|H1|H4|D1]` — Changer le timeframe\n"
                    "`/pair [add|remove] [SYMBOL]` — Gérer les paires actives\n"
                    "`/pairs` — Voir toutes les paires actives\n"
                    "`/news [show|on|off]` — Filtre actualités économiques\n"
                    f"`/quant [sl|tp|status] [%]` — SL cap ({config.QUANT_SL_PCT}%) / TP cible ({config.QUANT_TP_PCT}%)"
                ),
                inline=False,
            )
            embed.add_field(
                name="⚙️ Filtres avancés",
                value=(
                    "`/timing [status|on|off|killzone|deadzone|rsi50|mtf|ema50|candle|seasonal]` — Filtres temporels ICT\n"
                    "`/seasonal [status|report|on|off|hardblock_on|off] [pair]` — Saisonnalité Gold\n"
                    "`/regime [status|detect|on|off|auto_on|auto_off|gmm|hmm|rules] [pair]` — Régime de marché\n"
                    "`/brooks [status|on|off|always_in|h2l2|signal_bar|spike|gap|measured_move]` — Filtres Al Brooks PA\n"
                    "`/emaslope [status|toggle|threshold|lookback]` — Pente EMA (filtre range déguisé HL2/AlwaysIn)\n"
                    "`/streakstop [on|off|set|reset|status] [seuil]` — Arrêt auto après N pertes consécutives\n"
                    "`/drawdown [journalier:X|on|off] [total:X|on|off]` — Limites drawdown journalier/total\n"
                    "`/sltp [sl:X|off] [tp:X|off]` — Override SL/TP en % du prix d'entrée (off = auto)\n"
                    "`/timetp [etat] [action_tp] [secondes] [retrace] [tp_cible]` — Réduction auto du TP par le temps\n"
                    "`/timesl [etat] [action_sl] [secondes] [advance] [sl_cible]` — Resserrement auto du SL par le temps\n"
                    "`/trailing [status|on|off] [min_profit] [atr_mult]` — Trailing stop adaptatif ATR\n"
                    "`/cascade [status|on|off] [depth] [recycler] [trap] [willtell]` — Cascade fallback + recycler + Will-Tell\n"
                    "`/livermore [status|on|off] [t2_atr] [t3_atr]` — Scaling-in Livermore (3 tranches)\n"
                    "`/session [status|on|off] [nexus]` — Session Router UTC + matrice Nexus\n"
                    "`/panic [status|off|mode_*]` — Circuit breaker / contrarian sur détection de panique"
                ),
                inline=False,
            )
            embed.add_field(
                name="🎯 Nouvelles fonctionnalités",
                value=(
                    "`/stalking [status|on|off|killzone|htf_layers|fib_ext|rr_min|nr_period]`\n"
                    "  → **Stalking Ultime** : sniper H1→M1, NR7 + Brooks Signal Bar\n"
                    "  → Biais H1 (EMA200, EMA30/150, Dow, RSI, MACD) × Kill Zone × RR 1:5+\n\n"
                    "`/measuredmove [status|toggle|fib_ext|fib_strict|round|rr_min]`\n"
                    "  → **Measured Move TP** : améliore auto le TP via symétrie AB=CD\n"
                    "  → 3 méthodes : ABCD · Range Breakout · Measuring Gap\n"
                    "  → Extension 1.0× (standard) ou 1.618× (Elliott Vague 3)\n\n"
                    "`/emaslope [status|toggle|threshold|lookback]`\n"
                    "  → **Filtre Pente EMA** : bloque HL2/AlwaysIn si EMA trop plate\n\n"
                    "`/hft [status|on|off|mode|spread|reset|slippage|ha|rsi50|volume]`\n"
                    "  → **HFT Micro-Scalping** : 3 modes vectorisés NumPy\n"
                    "  → `momentum_ignition` : HA 3× + RSI50 + volume spike\n"
                    "  → `market_making` : capture spread en basse volatilité\n"
                    "  → `statarb` : Z-Score >1.8 → retour à la moyenne\n"
                    "  → Kill switches auto : DD journalier + pertes consécutives"
                ),
                inline=False,
            )
            embed.add_field(
                name="📊 Stratégies",
                value=(
                    "`/strategy [nom]` — Voir ou changer la stratégie active\n"
                    "`/stratblock [disable|enable|status] [strategie]` — Bloquer/débloquer une stratégie (y compris fallbacks)\n"
                    "Stratégies disponibles :\n"
                    "```\n"
                    "smc          Smart Money Concepts (OB, FVG, BOS)\n"
                    "ict          Inner Circle Trader (OTE, Kill Zones, Judas)\n"
                    "supplydemand Zones offre / demande institutionnelles\n"
                    "priceaction  Patterns bougies & structure de marché\n"
                    "momentum     Croisement SMA / ALMA\n"
                    "meanreversion Bollinger Bands + RSI\n"
                    "rsimomentum  RSI divergences anti look-ahead\n"
                    "rocmomentum  Rate of Change percentile\n"
                    "volatility   Régime vol + straddle synthétique\n"
                    "abcd         Pattern harmonique ABCD (Fibonacci)\n"
                    "gap          Gap fill / continuation + ATR\n"
                    "trap         Bull/Bear Trap (faux breakout)\n"
                    "nr7          Narrow Range 7 (compression vol)\n"
                    "virginpoc    Virgin POC (zone institutionnelle)\n"
                    "hl2          H2/L2 Brooks (2e signal pullback)\n"
                    "alwaysin     Always-In Spike (impulsion inst.)\n"
                    "stalking     Stalking Ultime H1→M1 NR7+Brooks  ★\n"
                    "hft          HFT Micro-Scalping (3 modes)      ★ NEW\n"
                    "pairs        Statistical Arbitrage (Z-Score)\n"
                    "auto         Sélection automatique selon régime\n"
                    "```"
                ),
                inline=False,
            )
            embed.add_field(
                name="🔬 Analyse",
                value=(
                    "`/volatility [SYMBOL]` — HV, GARCH, régime vol, straddle\n"
                    "`/greeks [SYMBOL]` — Greeks Black-Scholes ATM synthétiques (Δ, Γ, Θ, Vega)"
                ),
                inline=False,
            )
            embed.add_field(
                name="📈 Backtesting & Optimisation",
                value=(
                    "`/backtest [paire] [strat] [barres]` — Backtest sur données historiques\n"
                    "`/backtestall [barres]` — Backtest global toutes paires × toutes strats\n"
                    "`/walkforward [paire] [strat] [splits]` — Walk-forward rolling windows\n"
                    "`/optimize [paire] [strat] [méthode]` — Optimisation paramètres\n"
                    "Méthodes : `random` (rapide) · `grid` (exhaustif) · `ga` (algo génétique)"
                ),
                inline=False,
            )
            embed.add_field(
                name="🧠 IA Corrective & Adaptative",
                value=(
                    "`/ml [status|retrain|on|off]` — Meta-Labeler PoP (filtre probabilité de profit)\n"
                    "`/cpo [status|retrain|on|off]` — CPO : TP dynamique ML (GradientBoosting)\n"
                    "`/regime [status|detect|on|off|auto_on|auto_off|gmm|hmm|rules]` — Régime Dow/Chan\n"
                    "Entraîné sur `trades_journal.csv` — relancer après 50+ trades."
                ),
                inline=False,
            )
            embed.add_field(
                name="📁 Structure des canaux",
                value=(
                    "```\n"
                    "📁 about      → alertes système, /help\n"
                    "📁 scalping   → trades M1/M5\n"
                    "📁 daytrading → trades M15/H1\n"
                    "📁 swing      → trades H4/D1\n"
                    f"   └─ #{config.BOT_VERSION.lower()}  (ce bot)\n"
                    "```"
                ),
                inline=False,
            )
            _footer(embed)
            await ix.response.send_message(embed=embed, ephemeral=True)
