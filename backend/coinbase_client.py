import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)


class CoinbaseAPIError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(f"Coinbase API {status_code}: {message}")


class CoinbaseClient:
    BASE_URL = "https://api.coinbase.com/api/v3/brokerage"

    def __init__(self, api_key: str, api_secret: str):
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self._session = requests.Session()
        self._session.headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "TradingAutomation/1.0",
        })

    def _sign(self, timestamp: str, method: str, path: str, body: str) -> str:
        message = f"{timestamp}{method.upper()}{path}{body}"
        return hmac.new(
            self.api_secret.encode("utf-8"),
            message.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).hexdigest()

    def _request(self, method: str, endpoint: str, body: Optional[Dict] = None) -> Dict:
        timestamp = str(int(time.time()))
        path = f"/api/v3/brokerage/{endpoint}"
        body_str = json.dumps(body) if body else ""
        signature = self._sign(timestamp, method, path, body_str)

        headers = {
            "CB-ACCESS-KEY": self.api_key,
            "CB-ACCESS-SIGN": signature,
            "CB-ACCESS-TIMESTAMP": timestamp,
        }

        url = f"{self.BASE_URL}/{endpoint}"
        resp = self._session.request(
            method.upper(),
            url,
            headers=headers,
            data=body_str or None,
            timeout=30,
        )

        if not resp.ok:
            raise CoinbaseAPIError(resp.status_code, resp.text[:500])

        return resp.json()

    # ── Account ──────────────────────────────────────────────────────────────

    def get_accounts(self) -> List[Dict]:
        return self._request("GET", "accounts").get("accounts", [])

    def test_connection(self) -> bool:
        try:
            self.get_accounts()
            return True
        except Exception as e:
            logger.error("Connection test failed: %s", e)
            return False

    # ── Market data ──────────────────────────────────────────────────────────

    def get_best_bid_ask(self, product_id: str) -> Dict:
        result = self._request("GET", f"best_bid_ask?product_ids={product_id}")
        books = result.get("pricebooks", [])
        return books[0] if books else {}

    def get_product(self, product_id: str) -> Dict:
        return self._request("GET", f"products/{product_id}")

    def get_market_price(self, product_id: str, side: str) -> float:
        """Return best ask (for BUY) or best bid (for SELL)."""
        book = self.get_best_bid_ask(product_id)
        if side.upper() == "BUY":
            asks = book.get("asks", [])
            return float(asks[0]["price"]) if asks else 0.0
        bids = book.get("bids", [])
        return float(bids[0]["price"]) if bids else 0.0

    # ── Orders ───────────────────────────────────────────────────────────────

    @staticmethod
    def _new_client_id() -> str:
        return secrets.token_hex(16)

    def _extract_order_id(self, response: Dict) -> str:
        # v3 API wraps success in success_response
        success = response.get("success_response", {})
        oid = success.get("order_id") or response.get("order_id", "")
        if not oid:
            raise CoinbaseAPIError(0, f"No order_id in response: {response}")
        return oid

    def create_market_order(
        self,
        product_id: str,
        side: str,
        *,
        quote_size: Optional[str] = None,
        base_size: Optional[str] = None,
    ) -> str:
        """Place a market IOC order. Returns order_id."""
        if side.upper() == "BUY" and quote_size:
            cfg = {"market_market_ioc": {"quote_size": quote_size}}
        elif base_size:
            cfg = {"market_market_ioc": {"base_size": base_size}}
        else:
            raise ValueError("Provide quote_size for BUY or base_size for SELL")

        body = {
            "client_order_id": self._new_client_id(),
            "product_id": product_id,
            "side": side.upper(),
            "order_configuration": cfg,
        }
        return self._extract_order_id(self._request("POST", "orders", body))

    def create_limit_gtc(
        self,
        product_id: str,
        side: str,
        base_size: str,
        limit_price: str,
    ) -> str:
        body = {
            "client_order_id": self._new_client_id(),
            "product_id": product_id,
            "side": side.upper(),
            "order_configuration": {
                "limit_limit_gtc": {
                    "base_size": base_size,
                    "limit_price": limit_price,
                    "post_only": False,
                }
            },
        }
        return self._extract_order_id(self._request("POST", "orders", body))

    def create_stop_limit_gtc(
        self,
        product_id: str,
        side: str,
        base_size: str,
        stop_price: str,
        limit_price: str,
    ) -> str:
        stop_dir = (
            "STOP_DIRECTION_STOP_DOWN"
            if side.upper() == "SELL"
            else "STOP_DIRECTION_STOP_UP"
        )
        body = {
            "client_order_id": self._new_client_id(),
            "product_id": product_id,
            "side": side.upper(),
            "order_configuration": {
                "stop_limit_stop_limit_gtc": {
                    "base_size": base_size,
                    "limit_price": limit_price,
                    "stop_price": stop_price,
                    "stop_direction": stop_dir,
                }
            },
        }
        return self._extract_order_id(self._request("POST", "orders", body))

    def cancel_orders(self, order_ids: List[str]) -> Dict:
        return self._request("POST", "orders/batch_cancel", {"order_ids": order_ids})

    def get_order(self, order_id: str) -> Dict:
        return self._request("GET", f"orders/historical/{order_id}")

    def list_open_orders(self, product_id: Optional[str] = None) -> List[Dict]:
        qs = "order_status=OPEN"
        if product_id:
            qs += f"&product_id={product_id}"
        return self._request("GET", f"orders/historical/batch?{qs}").get("orders", [])

    # ── Futures ──────────────────────────────────────────────────────────────

    def get_futures_balance(self) -> Dict:
        try:
            return self._request("GET", "cfm/balance_summary")
        except CoinbaseAPIError:
            return {}

    def get_futures_positions(self) -> List[Dict]:
        try:
            return self._request("GET", "cfm/positions").get("positions", [])
        except CoinbaseAPIError:
            return []
