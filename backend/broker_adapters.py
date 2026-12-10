"""Explicitly paper-only Alpaca adapter, prepared but not connected to QUANTFORGE execution.

The application continues to use its internal PaperBroker unless a separately reviewed
integration is implemented. This adapter can only address Alpaca's paper-trading host.
"""
from __future__ import annotations

import math
import os
from urllib.parse import quote
from typing import Any

import httpx


class AlpacaPaperAdapter:
    BASE_URL = "https://paper-api.alpaca.markets/v2"

    def __init__(self, key_id: str = "", secret_key: str = "",
                 client: httpx.Client | None = None):
        self._key_id = (key_id or "").strip()
        self._secret_key = (secret_key or "").strip()
        self._client = client or (httpx.Client(timeout=10.0) if self.configured else None)

    @classmethod
    def from_environment(cls):
        return cls(os.getenv("ALPACA_PAPER_API_KEY", ""),
                   os.getenv("ALPACA_PAPER_SECRET_KEY", ""))

    @property
    def configured(self) -> bool:
        return bool(self._key_id and self._secret_key)

    def status(self) -> dict[str, Any]:
        return {"adapter": "alpaca_paper", "configured": self.configured,
                "connected": False, "enabled_for_execution": False,
                "endpoint": "paper-api.alpaca.markets",
                "notice": "Prepared paper-only adapter; not connected and not used for order execution."}

    def _request(self, method: str, path: str, **kwargs):
        if not self.configured or self._client is None:
            raise RuntimeError("Alpaca Paper credentials are not configured.")
        response = self._client.request(
            method, f"{self.BASE_URL}{path}",
            headers={"APCA-API-KEY-ID": self._key_id,
                     "APCA-API-SECRET-KEY": self._secret_key,
                     "Accept": "application/json"},
            **kwargs)
        response.raise_for_status()
        return response.json() if response.content else None

    def account(self):
        return self._request("GET", "/account")

    def positions(self):
        return self._request("GET", "/positions")

    def orders(self, status: str = "open", limit: int = 100):
        if status not in {"open", "closed", "all"}:
            raise ValueError("status must be open, closed, or all.")
        if not 1 <= int(limit) <= 500:
            raise ValueError("limit must be between 1 and 500.")
        return self._request("GET", "/orders", params={"status": status, "limit": int(limit)})

    def order(self, order_id: str):
        if not str(order_id).strip():
            raise ValueError("order_id is required.")
        return self._request("GET", f"/orders/{quote(str(order_id), safe="")}")

    def submit_order(self, symbol: str, quantity: float, side: str,
                     order_type: str = "market", time_in_force: str = "day",
                     limit_price: float | None = None, client_order_id: str = ""):
        symbol = str(symbol).strip().upper()
        side = str(side).lower()
        order_type = str(order_type).lower()
        time_in_force = str(time_in_force).lower()
        try:
            quantity = float(quantity)
        except (TypeError, ValueError):
            raise ValueError("quantity must be a positive finite number.")
        if not symbol or any(ch.isspace() for ch in symbol):
            raise ValueError("symbol is invalid.")
        if not math.isfinite(quantity) or quantity <= 0:
            raise ValueError("quantity must be a positive finite number.")
        if side not in {"buy", "sell"}:
            raise ValueError("side must be buy or sell.")
        if order_type not in {"market", "limit", "stop", "stop_limit", "trailing_stop"}:
            raise ValueError("Unsupported order type.")
        if time_in_force not in {"day", "gtc", "ioc", "fok"}:
            raise ValueError("Unsupported time_in_force.")
        if order_type in {"limit", "stop_limit"}:
            if limit_price is None or not math.isfinite(float(limit_price)) or float(limit_price) <= 0:
                raise ValueError("A positive finite limit_price is required for limit orders.")
        if not str(client_order_id).strip():
            raise ValueError("client_order_id is required to protect against duplicate submissions.")

        # Idempotency check before POST: a retry returns the prior order instead of duplicating it.
        lookup = self._client.get(
            f"{self.BASE_URL}/orders:by_client_order_id",
            params={"client_order_id": str(client_order_id)},
            headers={"APCA-API-KEY-ID": self._key_id,
                     "APCA-API-SECRET-KEY": self._secret_key,
                     "Accept": "application/json"})
        if lookup.status_code == 200:
            return lookup.json()
        if lookup.status_code != 404:
            lookup.raise_for_status()

        payload = {"symbol": symbol, "qty": str(quantity), "side": side,
                   "type": order_type, "time_in_force": time_in_force,
                   "client_order_id": str(client_order_id)}
        if limit_price is not None:
            if not math.isfinite(float(limit_price)) or float(limit_price) <= 0:
                raise ValueError("limit_price must be positive and finite.")
            payload["limit_price"] = str(float(limit_price))
        return self._request("POST", "/orders", json=payload)

    def close_position(self, symbol: str):
        symbol = str(symbol).strip().upper()
        if not symbol:
            raise ValueError("symbol is required.")
        return self._request("DELETE", f"/positions/{quote(symbol, safe="")}")
