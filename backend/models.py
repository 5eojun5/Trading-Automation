from pydantic import BaseModel
from typing import Optional
from datetime import datetime
from enum import Enum


class TradingStatus(str, Enum):
    IDLE = "idle"
    WAITING = "waiting"
    TRIGGERED = "triggered"
    PROCESSING = "processing"
    COMPLETED = "completed"
    ERROR = "error"


class TradingSignal(BaseModel):
    action: str
    symbol: Optional[str] = None
    price: Optional[float] = None
    message: Optional[str] = None


class TradeRecord(BaseModel):
    id: str
    timestamp: datetime
    action: str
    symbol: str
    quantity: float
    entry_price: float
    take_profit: float
    stop_loss: float
    status: str
    pnl: Optional[float] = None
    coinbase_order_id: Optional[str] = None
    tp_order_id: Optional[str] = None
    sl_order_id: Optional[str] = None


class AppConfig(BaseModel):
    product_id: str = "BTC-USDC"
    trade_size_usd: float = 100.0
    take_profit_pct: float = 2.0
    stop_loss_pct: float = 1.0
    max_open_positions: int = 1
    enabled: bool = False
    leverage: float = 4.0
    webhook_secret: Optional[str] = None
