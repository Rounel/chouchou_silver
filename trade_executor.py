"""
trade_executor.py
Exécution des trades sur broker réel (MT5, Binance, OANDA) ou en mode demo.
Gère l'ouverture, fermeture, et suivi des positions.
"""

import logging
import uuid
from datetime import datetime, timezone

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
from dataclasses import dataclass, field
from typing import Optional, List, Dict

import config

logger = logging.getLogger(__name__)


@dataclass
class Trade:
    id: str
    pair: str
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    lot_size: float
    open_time: datetime
    close_time: Optional[datetime] = None
    close_price: Optional[float] = None
    pnl: Optional[float] = None
    status: str = "open"        # "open" | "closed" | "cancelled"
    strategy: str = ""
    setup_type: str = ""
    broker_ticket: Optional[str] = None
    # ── Champs de contexte (journalisés dans le CSV) ──
    session: str = ""           # "asian" | "london" | "overlap" | "new_york" | "off_hours"
    regime: str = ""            # régime de marché au moment de l'ouverture
    atr_entry: float = 0.0      # ATR (volatilité) au moment de l'entrée
    timetp_triggered: bool = False       # True si Time-TP a modifié le TP pendant le trade
    timesl_triggered: bool = False       # True si Time-SL a modifié le SL pendant le trade
    midpoint_sl_triggered: bool = False  # True si le SL a été déplacé au mi-chemin TP
    close_reason: str = ""      # "sl" | "tp" | "timetp" | "timesl" | "manual"
    # ── DynamicTP ──────────────────────────────────────────────────────────
    take_profit_original: float = 0.0   # TP à l'ouverture (référence immuable pour les tiers)
    loss_start_time: Optional[float] = None  # time.time() quand le prix entre en perte
    dynamic_tp_tier: int = 0            # Tier déjà appliqué (0=aucun, 1-4)
    # ── Inversion & métriques planifiées ──────────────────────────────────────
    inverted: bool = False              # True si le signal a été inversé (temporel/setup/paire)
    invert_reason: str = ""             # "temporal_hour:03" | "setup:BEARISH_RETEST" | "pair:NZDUSD"
    rr_planned: float = 0.0            # |TP-entry| / |entry-SL| calculé à l'ouverture


class TradeExecutor:
    """
    Interface d'exécution unifiée.
    Dispatcher selon le broker configuré.
    """

    def __init__(self):
        self.broker = config.BROKER
        self.open_trades: Dict[str, Trade] = {}
        self._balance = config.INITIAL_BALANCE
        self._broker_client = None
        self._at_disabled = False   # True quand MT5 AutoTrading est OFF (retcode 10027)
        self._init_broker()

    # ──────────────────────────────────────────
    # INITIALISATION BROKER
    # ──────────────────────────────────────────

    def _init_broker(self):
        if self.broker == "mt5":
            self._init_mt5()
        elif self.broker == "binance":
            self._init_binance()
        elif self.broker == "oanda":
            self._init_oanda()
        else:
            logger.info("[Executor] Mode DEMO activé")

    def _init_mt5(self):
        try:
            import MetaTrader5 as mt5
            if not mt5.initialize():
                err = mt5.last_error()
                raise ConnectionError(f"MT5 initialize() failed : {err}")
            login_ok = mt5.login(
                config.MT5_LOGIN,
                password=config.MT5_PASSWORD,
                server=config.MT5_SERVER,
            )
            if not login_ok:
                err = mt5.last_error()
                mt5.shutdown()
                raise ConnectionError(f"MT5 login failed (login={config.MT5_LOGIN}, server={config.MT5_SERVER}) : {err}")
            self._broker_client = mt5
            info = mt5.account_info()
            logger.info(f"[Executor] MT5 connecté | Compte={info.login} | Balance={info.balance} | Serveur={info.server}")
        except ImportError:
            logger.warning("[Executor] Package MetaTrader5 non installé — fallback demo")
            self.broker = "demo"
        except ConnectionError as e:
            logger.error(f"[Executor] Connexion MT5 impossible : {e}")
            logger.warning("[Executor] Fallback demo activé")
            self.broker = "demo"
        except Exception as e:
            logger.error(f"[Executor] Erreur inattendue MT5 : {e}")
            self.broker = "demo"

    def _init_binance(self):
        try:
            from binance.client import Client
            self._broker_client = Client(config.BINANCE_API_KEY, config.BINANCE_API_SECRET)
            info = self._broker_client.get_account()
            logger.info(f"[Executor] Binance connecté | Status={info['accountType']}")
        except ImportError:
            logger.warning("[Executor] binance non installé, fallback demo")
            self.broker = "demo"

    def _init_oanda(self):
        try:
            import oandapyV20
            import oandapyV20.endpoints.accounts as accounts
            self._broker_client = oandapyV20.API(access_token=config.OANDA_API_KEY)
            logger.info("[Executor] OANDA connecté")
        except ImportError:
            logger.warning("[Executor] oandapyV20 non installé, fallback demo")
            self.broker = "demo"

    # ──────────────────────────────────────────
    # SPREAD BID-ASK
    # ──────────────────────────────────────────

    def get_spread_pct(self, pair: str) -> float:
        """
        Retourne le spread courant en % du mid-price.
        Utilisé comme filtre de microstructure (Strauss SOR).

        En demo ou si non disponible : retourne 0.0 (pas de filtre).
        """
        try:
            if self.broker == "mt5" and self._broker_client:
                mt5   = self._broker_client
                tick  = mt5.symbol_info_tick(pair)
                if tick and tick.ask > 0 and tick.bid > 0:
                    mid    = (tick.ask + tick.bid) / 2
                    spread = (tick.ask - tick.bid) / mid
                    return float(spread)

            elif self.broker == "binance" and self._broker_client:
                ob = self._broker_client.get_order_book(
                    symbol=pair.replace("USD", "USDT"), limit=5
                )
                best_ask = float(ob["asks"][0][0])
                best_bid = float(ob["bids"][0][0])
                if best_ask > 0:
                    return (best_ask - best_bid) / ((best_ask + best_bid) / 2)

        except Exception as e:
            logger.debug(f"[Executor] get_spread_pct({pair}) : {e}")

        return 0.0   # Demo ou non disponible

    # ──────────────────────────────────────────
    # BALANCE
    # ──────────────────────────────────────────

    def get_balance(self) -> float:
        if self.broker == "demo":
            return self._balance
        elif self.broker == "mt5":
            mt5 = self._broker_client
            info = mt5.account_info()
            return info.balance if info else self._balance
        elif self.broker == "binance":
            info = self._broker_client.get_asset_balance(asset="USDT")
            return float(info["free"])
        elif self.broker == "oanda":
            import oandapyV20.endpoints.accounts as accts
            r = accts.AccountDetails(config.OANDA_ACCOUNT_ID)
            self._broker_client.request(r)
            return float(r.response["account"]["balance"])
        return self._balance

    # ──────────────────────────────────────────
    # OUVERTURE DE TRADE
    # ──────────────────────────────────────────

    def open_trade(
        self,
        pair: str,
        direction: str,
        entry: float,
        stop_loss: float,
        take_profit: float,
        lot_size: float,
        strategy: str = "",
        setup_type: str = "",
        session: str = "",
        regime: str = "",
        atr_entry: float = 0.0,
        inverted: bool = False,
        invert_reason: str = "",
    ) -> Optional[Trade]:
        # Anti-duplication : bloquer si un trade identique a été ouvert récemment
        _now_ts = datetime.now(timezone.utc).timestamp()
        for _t in self.open_trades.values():
            if (
                _t.pair == pair
                and _t.direction == direction
                and (_now_ts - _t.open_time.replace(tzinfo=timezone.utc).timestamp()
                     if _t.open_time.tzinfo is None
                     else _now_ts - _t.open_time.timestamp()) < config.DEDUP_WINDOW_SEC
            ):
                logger.warning(
                    f"[Executor] Doublon ignoré : {direction} {pair} "
                    f"(trade {_t.id} ouvert il y a <{config.DEDUP_WINDOW_SEC}s)"
                )
                return None

        trade_id = str(uuid.uuid4())[:8]
        ticket = None

        # Circuit-breaker : AutoTrading désactivé dans MT5
        if self.broker == "mt5" and self._at_disabled:
            mt5 = self._broker_client
            if mt5:
                term = mt5.terminal_info()
                if term and term.trade_allowed:
                    self._at_disabled = False
                    logger.info("[Executor] AutoTrading MT5 réactivé — reprise des ordres")
                else:
                    logger.debug("[Executor] AutoTrading toujours désactivé dans MT5, skip")
                    return None
            else:
                return None

        try:
            if self.broker == "mt5":
                ticket = self._mt5_open(pair, direction, lot_size, entry, stop_loss, take_profit)
            elif self.broker == "binance":
                ticket = self._binance_open(pair, direction, lot_size)
            elif self.broker == "oanda":
                ticket = self._oanda_open(pair, direction, lot_size, stop_loss, take_profit)
            else:
                # Mode demo : simuler l'ouverture
                ticket = f"DEMO_{trade_id}"
                logger.info(f"[Demo] Trade ouvert : {direction} {lot_size} {pair} @ {entry}")

        except Exception as e:
            err = str(e)
            if "AUTOTRADING_DISABLED" in err:
                if not self._at_disabled:
                    logger.warning(
                        "[Executor] ⚠️ AutoTrading désactivé dans le terminal MT5 "
                        "— activez le bouton AutoTrading pour reprendre les ordres"
                    )
                    self._at_disabled = True
            elif "MARKET_CLOSED" in err:
                logger.warning(
                    f"[Executor] {pair} marché fermé (10018) — trade ignoré "
                    f"(pause journalière broker ou weekend)"
                )
            else:
                logger.error(f"[Executor] Erreur ouverture trade : {e}")
            return None

        trade = Trade(
            id=trade_id,
            pair=pair,
            direction=direction,
            entry=entry,
            stop_loss=stop_loss,
            take_profit=take_profit,
            lot_size=lot_size,
            open_time=_utcnow(),
            status="open",
            strategy=strategy,
            setup_type=setup_type,
            broker_ticket=ticket,
            session=session,
            regime=regime,
            atr_entry=atr_entry,
            take_profit_original=take_profit,
            inverted=inverted,
            invert_reason=invert_reason,
            rr_planned=round(
                abs(take_profit - entry) / max(abs(entry - stop_loss), 1e-10), 3
            ),
        )
        self.open_trades[trade_id] = trade
        logger.info(f"[Executor] Trade {trade_id} ouvert : {direction} {lot_size}L {pair}")
        return trade

    def _mt5_open(self, pair, direction, lot, entry, sl, tp):
        mt5 = self._broker_client
        import MetaTrader5 as mt5_lib

        # ── Validation stops level ─────────────────────────────────────────
        info = mt5.symbol_info(pair)
        if info is None:
            raise RuntimeError(f"MT5 symbol_info introuvable pour {pair}")

        point        = info.point
        stop_level   = info.trade_stops_level    # en points (0 = dynamique broker)
        freeze_level = info.trade_freeze_level   # en points

        # ── Vérification marché ouvert ──────────────────────────────────────
        # trade_mode 0=DISABLED 3=CLOSEONLY → refuser toute nouvelle position
        if info.trade_mode in (0, 3):
            raise RuntimeError("MARKET_CLOSED")

        tick = mt5.symbol_info_tick(pair)
        bid  = tick.bid if tick else entry
        ask  = tick.ask if tick else entry
        ref_price = ask if direction == "buy" else bid

        # Certains brokers retournent stops_level=0 mais appliquent dynamiquement
        # un minimum basé sur le spread courant (typiquement spread × 1.5 à 2×).
        # On calcule le spread en points et on l'utilise comme plancher de sécurité.
        spread_pts = round((ask - bid) / point) if (point > 0 and ask > bid) else 5
        effective_level = max(stop_level, freeze_level, round(spread_pts * 2), 5)
        min_dist = effective_level * point
        logger.debug(
            f"[Executor] {pair} stops_level={stop_level} spread={spread_pts}pts "
            f"→ effective_min={effective_level}pts ({min_dist:.5f})"
        )

        # Ajuster SL si trop proche du prix de référence
        if abs(ref_price - sl) < min_dist:
            new_sl = ref_price - min_dist if direction == "buy" else ref_price + min_dist
            logger.warning(
                f"[Executor] SL ajusté stops minimum ({min_dist:.5f}) : {sl:.5f} → {new_sl:.5f}"
            )
            sl = new_sl

        # Ajuster TP si trop proche du prix de référence
        if abs(ref_price - tp) < min_dist:
            new_tp = ref_price + min_dist if direction == "buy" else ref_price - min_dist
            logger.warning(
                f"[Executor] TP ajusté stops minimum ({min_dist:.5f}) : {tp:.5f} → {new_tp:.5f}"
            )
            tp = new_tp

        # Vérifier AutoTrading avant d'envoyer l'ordre
        term = mt5.terminal_info()
        if term and not term.trade_allowed:
            raise RuntimeError("AUTOTRADING_DISABLED")

        order_type = mt5_lib.ORDER_TYPE_BUY if direction == "buy" else mt5_lib.ORDER_TYPE_SELL
        req = {
            "action":       mt5_lib.TRADE_ACTION_DEAL,
            "symbol":       pair,
            "volume":       lot,
            "type":         order_type,
            "price":        ask if direction == "buy" else bid,
            "sl":           sl,
            "tp":           tp,
            "deviation":    10,
            "magic":        20250101,
            "comment":      "TradingBot",
            "type_time":    mt5_lib.ORDER_TIME_GTC,
            "type_filling": mt5_lib.ORDER_FILLING_IOC,
        }
        result = mt5.order_send(req)
        if result.retcode == 10027:
            raise RuntimeError("AUTOTRADING_DISABLED")

        # 10016 = INVALID_STOPS : stops trop proches (minimum dynamique broker)
        # Retry avec élargissement progressif × 1.5 par tentative (max 3 essais).
        # Chaque retry re-fetch le tick pour un prix frais (évite wrong-side stops).
        if result.retcode == 10016:
            for _attempt in range(1, 4):
                min_dist *= 1.5
                # Re-fetch tick — le spread et le prix peuvent avoir changé
                fresh = mt5.symbol_info_tick(pair)
                if fresh and fresh.ask > 0:
                    ref_price = fresh.ask if direction == "buy" else fresh.bid
                    req["price"] = fresh.ask if direction == "buy" else fresh.bid
                req["sl"] = ref_price - min_dist if direction == "buy" else ref_price + min_dist
                req["tp"] = ref_price + min_dist if direction == "buy" else ref_price - min_dist
                logger.warning(
                    f"[Executor] 10016 retry #{_attempt} — min_dist élargi à {min_dist:.5f} "
                    f"SL={req['sl']:.5f} TP={req['tp']:.5f}"
                )
                result = mt5.order_send(req)
                if result.retcode == mt5_lib.TRADE_RETCODE_DONE:
                    break
                if result.retcode == 10027:
                    raise RuntimeError("AUTOTRADING_DISABLED")
                if result.retcode == 10018:
                    raise RuntimeError("MARKET_CLOSED")   # Marché fermé — arrêter les retries

        if result.retcode != mt5_lib.TRADE_RETCODE_DONE:
            raise RuntimeError(f"MT5 order failed: {result.retcode}")
        return str(result.order)

    def _binance_open(self, pair, direction, lot):
        side = "BUY" if direction == "buy" else "SELL"
        order = self._broker_client.create_order(
            symbol=pair, side=side, type="MARKET", quantity=lot
        )
        return str(order["orderId"])

    def _oanda_open(self, pair, direction, lot, sl, tp):
        import oandapyV20.endpoints.orders as orders
        units = lot if direction == "buy" else -lot
        data = {
            "order": {
                "type": "MARKET",
                "instrument": pair,
                "units": str(int(units * 10000)),
                "stopLossOnFill": {"price": str(round(sl, 5))},
                "takeProfitOnFill": {"price": str(round(tp, 5))},
            }
        }
        r = orders.OrderCreate(config.OANDA_ACCOUNT_ID, data=data)
        self._broker_client.request(r)
        return r.response["orderFillTransaction"]["tradeOpened"]["tradeID"]

    # ──────────────────────────────────────────
    # FERMETURE DE TRADE
    # ──────────────────────────────────────────

    def close_trade(self, trade_id: str, current_price: float, reason: str = "manual") -> Optional[Trade]:
        trade = self.open_trades.get(trade_id)
        if not trade or trade.status != "open":
            return None
        if not trade.close_reason:
            trade.close_reason = reason

        try:
            if self.broker != "demo":
                self._close_on_broker(trade, current_price)
        except Exception as e:
            logger.error(f"[Executor] Erreur fermeture : {e}")

        # Calcul PnL
        contract = config.ASSET_CONFIG.get(trade.pair, {}).get("contract_size", 100000)
        pip_size = config.ASSET_CONFIG.get(trade.pair, {}).get("pip_size", 0.0001)

        if trade.direction == "buy":
            pnl = (current_price - trade.entry) / pip_size * pip_size * contract * trade.lot_size
        else:
            pnl = (trade.entry - current_price) / pip_size * pip_size * contract * trade.lot_size

        trade.close_price = current_price
        trade.close_time  = _utcnow()
        trade.pnl         = round(pnl, 2)
        trade.status      = "closed"

        if self.broker == "demo":
            self._balance += pnl

        del self.open_trades[trade_id]
        logger.info(f"[Executor] Trade {trade_id} fermé | PnL={pnl:.2f}$")
        return trade

    def _close_on_broker(self, trade: Trade, price: float):
        if self.broker == "mt5":
            mt5 = self._broker_client
            import MetaTrader5 as mt5_lib
            pos = mt5.positions_get(ticket=int(trade.broker_ticket))
            if pos:
                close_type = mt5_lib.ORDER_TYPE_SELL if trade.direction == "buy" else mt5_lib.ORDER_TYPE_BUY
                req = {
                    "action":   mt5_lib.TRADE_ACTION_DEAL,
                    "symbol":   trade.pair,
                    "volume":   trade.lot_size,
                    "type":     close_type,
                    "position": pos[0].ticket,
                    "price":    price,
                    "deviation": 10,
                }
                mt5.order_send(req)

    # ──────────────────────────────────────────
    # SUIVI
    # ──────────────────────────────────────────

    def update_sl_on_broker(self, trade: Trade, new_sl: float) -> bool:
        """
        Envoie la modification du Stop-Loss au broker pour un trade ouvert.
        Retourne True si la mise à jour a réussi (ou si on est en demo).
        """
        if self.broker == "demo" or not self._broker_client:
            return True
        try:
            if self.broker == "mt5":
                mt5 = self._broker_client
                import MetaTrader5 as mt5_lib
                req = {
                    "action":   mt5_lib.TRADE_ACTION_SLTP,
                    "symbol":   trade.pair,
                    "sl":       new_sl,
                    "tp":       trade.take_profit,
                    "position": int(trade.broker_ticket),
                }
                result = mt5.order_send(req)
                if result.retcode != mt5_lib.TRADE_RETCODE_DONE:
                    logger.warning(f"[Executor] update_sl MT5 retcode={result.retcode}")
                    return False
                return True
        except Exception as e:
            logger.debug(f"[Executor] update_sl_on_broker erreur : {e}")
        return False

    def update_sltp_on_broker(self, trade: Trade, new_sl: float, new_tp: float) -> bool:
        """
        Envoie la modification du Stop-Loss ET du Take-Profit au broker pour un trade ouvert.
        Retourne True si la mise à jour a réussi (ou si on est en demo).
        """
        if self.broker == "demo" or not self._broker_client:
            return True
        try:
            if self.broker == "mt5":
                mt5 = self._broker_client
                import MetaTrader5 as mt5_lib
                req = {
                    "action":   mt5_lib.TRADE_ACTION_SLTP,
                    "symbol":   trade.pair,
                    "sl":       new_sl,
                    "tp":       new_tp,
                    "position": int(trade.broker_ticket),
                }
                result = mt5.order_send(req)
                if result.retcode != mt5_lib.TRADE_RETCODE_DONE:
                    logger.warning(f"[Executor] update_sltp MT5 retcode={result.retcode}")
                    return False
                return True
        except Exception as e:
            logger.debug(f"[Executor] update_sltp_on_broker erreur : {e}")
        return False

    def get_open_trades(self) -> List[Trade]:
        return list(self.open_trades.values())

    def check_sl_tp(self, pair: str, current_price: float) -> List[Trade]:
        """Vérifie si SL ou TP est touché pour les trades demo."""
        closed = []
        for tid, trade in list(self.open_trades.items()):
            if trade.pair != pair:
                continue
            if trade.direction == "buy":
                if current_price <= trade.stop_loss:
                    closed.append(self.close_trade(tid, current_price, reason="sl"))
                elif current_price >= trade.take_profit:
                    closed.append(self.close_trade(tid, current_price, reason="tp"))
            else:
                if current_price >= trade.stop_loss:
                    closed.append(self.close_trade(tid, current_price, reason="sl"))
                elif current_price <= trade.take_profit:
                    closed.append(self.close_trade(tid, current_price, reason="tp"))
        return [t for t in closed if t]
