import json
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Optional, Set

import uvicorn
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

load_dotenv()

from .coinbase_client import CoinbaseClient
from .models import AppConfig, TradingSignal, TradingStatus
from .risk_manager import RiskManager
from .signal_handler import SignalHandler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ── Global state ──────────────────────────────────────────────────────────────

config = AppConfig(
    product_id=os.getenv("PRODUCT_ID", "BTC-USDC"),
    trade_size_usd=float(os.getenv("TRADE_SIZE_USD", "100")),
    take_profit_pct=float(os.getenv("TAKE_PROFIT_PCT", "2.0")),
    stop_loss_pct=float(os.getenv("STOP_LOSS_PCT", "1.0")),
    leverage=float(os.getenv("LEVERAGE", "4.0")),
    max_open_positions=int(os.getenv("MAX_OPEN_POSITIONS", "1")),
    enabled=False,
    webhook_secret=os.getenv("WEBHOOK_SECRET") or None,
)

coinbase_client: Optional[CoinbaseClient] = None
risk_manager: Optional[RiskManager] = None
signal_handler: Optional[SignalHandler] = None

sockets: Set[WebSocket] = set()
execution_log: List[dict] = []
current_status = {
    "status": TradingStatus.IDLE,
    "message": "System initialised. Add API keys and enable automation to begin.",
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def init_clients() -> bool:
    global coinbase_client, risk_manager, signal_handler
    api_key = os.getenv("COINBASE_API_KEY", "").strip()
    api_secret = os.getenv("COINBASE_API_SECRET", "").strip()
    if not (api_key and api_secret):
        logger.warning("COINBASE_API_KEY / COINBASE_API_SECRET not set — paper mode only")
        return False
    coinbase_client = CoinbaseClient(api_key, api_secret)
    risk_manager = RiskManager(
        trade_size_usd=config.trade_size_usd,
        take_profit_pct=config.take_profit_pct,
        stop_loss_pct=config.stop_loss_pct,
        leverage=config.leverage,
        max_open_positions=config.max_open_positions,
    )
    signal_handler = SignalHandler(coinbase_client, risk_manager)
    signal_handler.set_status_callback(broadcast_status)
    return True


async def broadcast(message: dict):
    dead: Set[WebSocket] = set()
    for ws in sockets:
        try:
            await ws.send_json(message)
        except Exception:
            dead.add(ws)
    sockets.difference_update(dead)


async def broadcast_status(status: TradingStatus, message: str, data: dict = None):
    global current_status
    current_status = {"status": status, "message": message}
    entry = {
        "timestamp": datetime.now().isoformat(),
        "status": status,
        "message": message,
        "data": data,
    }
    execution_log.insert(0, entry)
    if len(execution_log) > 200:
        execution_log.pop()
    await broadcast({"type": "status_update", **entry})


def parse_plaintext_signal(text: str) -> dict:
    """Parse TradingView plain-text alerts like 'BUY BTC price=45000'."""
    text = text.strip()
    data: dict = {"action": "", "symbol": "", "price": None}
    upper = text.upper()
    if upper.startswith("BUY"):
        data["action"] = "BUY"
    elif upper.startswith("SELL"):
        data["action"] = "SELL"
    m = re.search(r"(?:price[=:]\s*|@\s*)([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
    if m:
        data["price"] = float(m.group(1))
    return data


# ── App ───────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_clients()
    yield


app = FastAPI(title="Crypto Trading Automation", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Static / dashboard ────────────────────────────────────────────────────────

@app.get("/", response_class=FileResponse)
async def dashboard():
    return FileResponse(os.path.join(os.path.dirname(__file__), "..", "frontend", "index.html"))


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await websocket.accept()
    sockets.add(websocket)
    # Send full initial state
    await websocket.send_json({
        "type": "init",
        "status": current_status["status"],
        "message": current_status["message"],
        "enabled": config.enabled,
        "config": config.model_dump(),
        "log": execution_log[:30],
        "api_configured": coinbase_client is not None,
    })
    try:
        while True:
            await websocket.receive_text()  # keep connection alive; client can send pings
    except WebSocketDisconnect:
        sockets.discard(websocket)


# ── TradingView webhook ───────────────────────────────────────────────────────

@app.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks):
    # Validate secret header if configured
    if config.webhook_secret:
        if request.headers.get("X-Webhook-Secret") != config.webhook_secret:
            raise HTTPException(status_code=401, detail="Invalid webhook secret")

    if not config.enabled:
        return JSONResponse({"status": "disabled", "message": "Automation is currently disabled"})

    if not signal_handler:
        raise HTTPException(status_code=503, detail="Trading system not initialised (API keys missing)")

    body = await request.body()
    ct = request.headers.get("content-type", "")

    try:
        if "application/json" in ct:
            data = json.loads(body)
        else:
            text = body.decode("utf-8")
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = parse_plaintext_signal(text)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Unparseable payload: {exc}")

    action = str(data.get("action") or data.get("side") or data.get("signal") or "").upper()
    if action not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail=f"Signal action must be BUY or SELL, got: '{action}'")

    signal = TradingSignal(
        action=action,
        symbol=data.get("symbol") or data.get("ticker"),
        price=float(data["price"]) if data.get("price") else None,
        message=str(data),
    )

    background_tasks.add_task(signal_handler.process_signal, signal, config.product_id)
    return {"status": "accepted", "action": action, "product": config.product_id}


# ── Control endpoints ─────────────────────────────────────────────────────────

@app.post("/enable")
async def enable():
    if not coinbase_client:
        raise HTTPException(status_code=503, detail="API keys not configured in .env")
    config.enabled = True
    await broadcast_status(TradingStatus.WAITING, "Automation ENABLED — waiting for TradingView signals…")
    await broadcast({"type": "config_update", "enabled": True})
    return {"status": "enabled"}


@app.post("/disable")
async def disable():
    config.enabled = False
    await broadcast_status(TradingStatus.IDLE, "Automation DISABLED.")
    await broadcast({"type": "config_update", "enabled": False})
    return {"status": "disabled"}


@app.post("/close/{trade_id}")
async def close_trade(trade_id: str):
    if not signal_handler:
        raise HTTPException(status_code=503, detail="System not initialised")
    signal_handler.close_position(trade_id)
    await broadcast_status(TradingStatus.IDLE, f"Position {trade_id} manually closed / TP+SL cancelled")
    return {"status": "closed", "trade_id": trade_id}


# ── Config endpoints ──────────────────────────────────────────────────────────

@app.get("/config")
async def get_config():
    return config.model_dump()


@app.post("/config")
async def update_config(new_cfg: AppConfig):
    enabled_before = config.enabled
    # Copy fields
    for field, val in new_cfg.model_dump().items():
        setattr(config, field, val)
    config.enabled = enabled_before  # don't toggle via config POST

    if risk_manager:
        risk_manager.update(
            trade_size_usd=config.trade_size_usd,
            take_profit_pct=config.take_profit_pct,
            stop_loss_pct=config.stop_loss_pct,
            leverage=config.leverage,
            max_open_positions=config.max_open_positions,
        )

    await broadcast({"type": "config_update", "config": config.model_dump()})
    return {"status": "updated", "config": config.model_dump()}


# ── Status / info endpoints ───────────────────────────────────────────────────

@app.get("/status")
async def get_status():
    return {
        "status": current_status["status"],
        "message": current_status["message"],
        "enabled": config.enabled,
        "open_positions": signal_handler.open_positions if signal_handler else 0,
        "api_configured": coinbase_client is not None,
    }


@app.get("/trades")
async def get_trades():
    if not signal_handler:
        return {"trades": []}
    return {"trades": [t.model_dump() for t in reversed(signal_handler.trades[-100:])]}


@app.get("/log")
async def get_log():
    return {"log": execution_log[:100]}


@app.post("/test-connection")
async def test_connection():
    if not coinbase_client:
        return {"connected": False, "error": "API keys not set in .env file"}
    try:
        ok = coinbase_client.test_connection()
        return {"connected": ok}
    except Exception as exc:
        return {"connected": False, "error": str(exc)}


@app.get("/account")
async def get_account():
    if not coinbase_client:
        raise HTTPException(status_code=503, detail="API keys not configured")
    try:
        accounts = coinbase_client.get_accounts()
        futures_balance = coinbase_client.get_futures_balance()
        return {"accounts": accounts, "futures_balance": futures_balance}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


if __name__ == "__main__":
    uvicorn.run(
        "backend.main:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=True,
    )
