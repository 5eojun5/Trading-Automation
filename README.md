# Crypto Trading Automation

Automated crypto trading bot that listens for **TradingView webhook alerts** and executes leveraged trades on **Coinbase Advanced Trade** — complete with Take Profit, Stop Loss, risk management, and a real-time dashboard.

---

## Features

- **TradingView webhook** integration — zero polling, instant signal execution
- **Coinbase Advanced Trade** order execution (market, limit, stop-limit)
- **4× leverage** via configurable notional sizing
- **Take Profit & Stop Loss** orders placed automatically after every entry
- **Real-time dashboard** with WebSocket live updates
- **Execution log** with full timestamps and trade details
- **Risk management** — max positions, per-trade size limits, R:R preview
- **Enable / Disable** toggle — safe to arm/disarm without restarting

---

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure credentials

```bash
cp .env.example .env
# Edit .env with your Coinbase API key/secret and trading params
```

**Coinbase API key setup:**
1. Go to [Coinbase Advanced Trade](https://advanced.coinbase.com) → Settings → API
2. Create a new API key with **Trade** permission
3. Copy the API Key and API Secret into `.env`

### 3. Start the server

```bash
python run.py
```

Open **http://localhost:8000** in your browser.

---

## TradingView Setup

### Alert configuration

1. Open your chart in TradingView with your Buy/Sell indicator
2. Create an Alert → **Webhook URL**:
   ```
   http://YOUR-SERVER-IP:8000/webhook
   ```
3. Set the **Message** body:
   ```json
   {
     "action": "{{strategy.order.action}}",
     "symbol": "{{ticker}}",
     "price":  "{{close}}"
   }
   ```
   > For custom indicator alerts, replace `{{strategy.order.action}}` with `buy` or `sell` as a static string.

4. The `action` field must be `buy` or `sell` (case-insensitive)

### Webhook security (optional)

Set `WEBHOOK_SECRET=your-secret` in `.env`, then add the header `X-Webhook-Secret: your-secret` in TradingView alert settings.

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `COINBASE_API_KEY` | — | Coinbase Advanced Trade API key |
| `COINBASE_API_SECRET` | — | Coinbase Advanced Trade API secret |
| `PRODUCT_ID` | `BTC-USDC` | Trading pair (e.g. `ETH-USDC`, `BTC-PERP-INTX`) |
| `TRADE_SIZE_USD` | `100` | Base trade size in USD (multiplied by leverage) |
| `LEVERAGE` | `4.0` | Leverage multiplier for notional sizing |
| `TAKE_PROFIT_PCT` | `2.0` | Take profit % above/below entry |
| `STOP_LOSS_PCT` | `1.0` | Stop loss % above/below entry |
| `MAX_OPEN_POSITIONS` | `1` | Maximum simultaneous open positions |
| `WEBHOOK_SECRET` | — | Optional secret to validate webhook requests |
| `PORT` | `8000` | Server port |
| `HOST` | `0.0.0.0` | Server bind address |

---

## How Leverage Works

This bot implements leverage via **notional sizing**:

```
Notional = TRADE_SIZE_USD × LEVERAGE
Position size (BTC) = Notional / current_price
```

For a futures product (e.g. `BTC-PERP-INTX`), the exchange applies margin natively.
For spot products, the notional sizing creates an equivalent exposure with your chosen capital allocation.

---

## Order Flow (per signal)

```
TradingView Alert
       |
       v
POST /webhook
       |  parse action (BUY / SELL)
       v
Fetch live price (Coinbase best bid/ask)
       |
       v
Calculate position size, TP price, SL price
       |
       v
Place Market Order (entry)
       |
       |---> Place Limit GTC Order (Take Profit)
       |
       '---> Place Stop-Limit GTC Order (Stop Loss)
```

---

## Dashboard

| Section | Description |
|---|---|
| Status ring | Live status: IDLE / WAITING / TRIGGERED / PROCESSING / COMPLETED / ERROR |
| Automation toggle | Arms/disarms signal processing without stopping the server |
| Metrics | Open positions, total trades, notional, R:R, max loss/gain per trade |
| TradingView Webhook | Auto-generated webhook URL and JSON payload template to copy |
| Execution Log | Real-time log of every event with timestamps |
| Trade History | Full record of all trades with entry, TP, SL, status, and close button |
| Configuration | Live editing of all trading params with instant risk preview |

---

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Dashboard UI |
| `WS` | `/ws` | Real-time WebSocket |
| `POST` | `/webhook` | TradingView signal receiver |
| `POST` | `/enable` | Enable automation |
| `POST` | `/disable` | Disable automation |
| `GET` | `/status` | Current status JSON |
| `GET` | `/trades` | Trade history |
| `GET` | `/log` | Execution log |
| `GET/POST` | `/config` | Get / update config |
| `POST` | `/test-connection` | Test Coinbase API |
| `GET` | `/account` | Account balances |
| `POST` | `/close/{trade_id}` | Cancel TP/SL, mark closed |
| `GET` | `/docs` | Interactive API docs (FastAPI) |

---

## Risk Warning

This software executes **real trades with real money**. Leveraged trading can result in losses exceeding your initial capital.

- Start with a small `TRADE_SIZE_USD` to test the flow end-to-end
- Verify your TradingView signal logic before enabling
- Always test with `POST /test-connection` before arming
- Monitor the dashboard when first running live
