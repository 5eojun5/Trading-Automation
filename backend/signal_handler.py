import asyncio
import logging
import uuid
from datetime import datetime
from typing import Callable, Dict, List, Optional

from .coinbase_client import CoinbaseClient, CoinbaseAPIError
from .models import TradeRecord, TradingSignal, TradingStatus
from .risk_manager import RiskManager

logger = logging.getLogger(__name__)


class SignalHandler:
    def __init__(self, coinbase: CoinbaseClient, risk: RiskManager):
        self.coinbase = coinbase
        self.risk = risk
        self.trades: List[TradeRecord] = []
        self.open_positions: int = 0
        self._open_orders: Dict[str, Dict] = {}
        self._status_cb: Optional[Callable] = None

    def set_status_callback(self, cb: Callable):
        self._status_cb = cb

    async def _emit(self, status: TradingStatus, msg: str, data: dict = None):
        logger.info("[%s] %s", status.value.upper(), msg)
        if self._status_cb:
            await self._status_cb(status, msg, data)

    async def process_signal(self, signal: TradingSignal, product_id: str) -> Optional[TradeRecord]:
        if self.open_positions >= self.risk.max_open_positions:
            await self._emit(
                TradingStatus.WAITING,
                f"Signal received ({signal.action}) but max positions "
                f"({self.risk.max_open_positions}) already open. Skipping.",
            )
            return None

        side = signal.action.upper()
        if side not in ("BUY", "SELL"):
            await self._emit(TradingStatus.ERROR, f"Unknown signal action: {signal.action}")
            return None

        trade_id = str(uuid.uuid4())[:8]
        await self._emit(TradingStatus.TRIGGERED, f"Signal received: {side} {product_id}")

        try:
            # ── Fetch price ──────────────────────────────────────────────────
            await self._emit(TradingStatus.PROCESSING, f"Fetching live price for {product_id}…")
            try:
                entry_price = self.coinbase.get_market_price(product_id, side)
            except Exception:
                entry_price = 0.0

            if not entry_price and signal.price:
                entry_price = signal.price
            if not entry_price:
                raise ValueError("Cannot determine entry price — no market data and no price in signal.")

            # ── Risk calculations ────────────────────────────────────────────
            qty = self.risk.position_size(entry_price)
            tp = self.risk.take_profit_price(entry_price, side)
            sl = self.risk.stop_loss_price(entry_price, side)
            notional = self.risk.notional_value()
            base_size = f"{qty:.8f}"

            await self._emit(
                TradingStatus.PROCESSING,
                f"Placing {side} order | Qty: {qty:.6f} | Entry: ${entry_price:.2f} "
                f"| TP: ${tp:.2f} | SL: ${sl:.2f} | Notional: ${notional:.2f}",
                {
                    "entry_price": entry_price,
                    "qty": qty,
                    "take_profit": tp,
                    "stop_loss": sl,
                    "notional": notional,
                    "leverage": self.risk.leverage,
                },
            )

            # ── Main market order ────────────────────────────────────────────
            if side == "BUY":
                order_id = self.coinbase.create_market_order(
                    product_id, "BUY", quote_size=f"{notional:.2f}"
                )
            else:
                order_id = self.coinbase.create_market_order(
                    product_id, "SELL", base_size=base_size
                )
            await self._emit(TradingStatus.PROCESSING, f"Market order filled: {order_id}")

            # Brief pause to let the fill propagate
            await asyncio.sleep(0.8)

            # ── Take Profit (limit order) ────────────────────────────────────
            close_side = "SELL" if side == "BUY" else "BUY"
            tp_id: Optional[str] = None
            sl_id: Optional[str] = None

            try:
                tp_id = self.coinbase.create_limit_gtc(
                    product_id, close_side, base_size, f"{tp:.2f}"
                )
                await self._emit(TradingStatus.PROCESSING, f"Take-profit order placed: {tp_id}")
            except CoinbaseAPIError as e:
                logger.warning("TP order failed: %s", e)

            # ── Stop Loss (stop-limit order) ─────────────────────────────────
            try:
                # Limit price is slightly beyond the stop to improve fill odds
                sl_limit = sl * (0.998 if side == "BUY" else 1.002)
                sl_id = self.coinbase.create_stop_limit_gtc(
                    product_id, close_side, base_size, f"{sl:.2f}", f"{sl_limit:.2f}"
                )
                await self._emit(TradingStatus.PROCESSING, f"Stop-loss order placed: {sl_id}")
            except CoinbaseAPIError as e:
                logger.warning("SL order failed: %s", e)

            # ── Record trade ─────────────────────────────────────────────────
            trade = TradeRecord(
                id=trade_id,
                timestamp=datetime.now(),
                action=side,
                symbol=product_id,
                quantity=qty,
                entry_price=entry_price,
                take_profit=tp,
                stop_loss=sl,
                status="OPEN",
                coinbase_order_id=order_id,
                tp_order_id=tp_id,
                sl_order_id=sl_id,
            )
            self.trades.append(trade)
            self.open_positions += 1
            self._open_orders[trade_id] = {
                "order_id": order_id,
                "tp_order_id": tp_id,
                "sl_order_id": sl_id,
                "side": side,
                "base_size": base_size,
                "product_id": product_id,
            }

            await self._emit(
                TradingStatus.COMPLETED,
                f"Trade #{trade_id} open | {side} {qty:.6f} {product_id} @ ${entry_price:.2f}",
                {
                    "trade_id": trade_id,
                    "order_id": order_id,
                    "entry_price": entry_price,
                    "take_profit": tp,
                    "stop_loss": sl,
                    "quantity": qty,
                    "rr_ratio": self.risk.risk_reward_ratio(),
                    "max_loss_usd": self.risk.max_loss_usd(),
                    "max_gain_usd": self.risk.max_gain_usd(),
                },
            )
            return trade

        except Exception as exc:
            logger.exception("Trade execution failed")
            await self._emit(TradingStatus.ERROR, f"Trade failed: {exc}")
            return None

    def close_position(self, trade_id: str):
        """Cancel outstanding TP/SL orders and mark position closed."""
        info = self._open_orders.pop(trade_id, None)
        if not info:
            return
        cancel_ids = [
            oid for oid in [info.get("tp_order_id"), info.get("sl_order_id")] if oid
        ]
        if cancel_ids:
            try:
                self.coinbase.cancel_orders(cancel_ids)
            except Exception as e:
                logger.warning("Could not cancel TP/SL orders: %s", e)

        for trade in self.trades:
            if trade.id == trade_id:
                trade.status = "CLOSED"
                self.open_positions = max(0, self.open_positions - 1)
                break
