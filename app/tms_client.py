import asyncio
import hashlib
import json
import os
import random
import time
from typing import Any, Dict, List, Optional

import httpx


class RateLimiter:
    def __init__(self, requests_per_min: int = 25) -> None:
        self.interval = 60.0 / max(1, requests_per_min)
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._next_allowed:
                await asyncio.sleep(self._next_allowed - now)
                now = time.monotonic()
            self._next_allowed = now + self.interval


def build_idempotency_key(awb: str, action_type: str, payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"{awb}:{action_type}:{digest}"


class TMSClient:
    def __init__(
        self,
        api_key: str,
        base_url: Optional[str] = None,
        requests_per_min: Optional[int] = None,
        max_retries: int = 4,
    ) -> None:
        self.api_key = api_key
        self.base_url = (base_url or os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")).rstrip("/")
        rpm = requests_per_min or int(os.getenv("TMS_RATE_LIMIT_PER_MIN", "25"))
        self.limiter = RateLimiter(rpm)
        self.max_retries = max_retries

    def _headers(self, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "X-API-Key": self.api_key,
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        last_exc: Optional[Exception] = None
        async with httpx.AsyncClient(timeout=20.0) as client:
            for attempt in range(self.max_retries + 1):
                await self.limiter.acquire()
                try:
                    resp = await client.request(
                        method=method,
                        url=f"{self.base_url}{path}",
                        headers=self._headers(idempotency_key),
                        params=params,
                        json=payload,
                    )
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raise httpx.HTTPStatusError(
                            f"Transient TMS status {resp.status_code}",
                            request=resp.request,
                            response=resp,
                        )
                    resp.raise_for_status()
                    return resp.json() if resp.content else {}
                except Exception as exc:
                    last_exc = exc
                    if attempt == self.max_retries:
                        break
                    delay = (2**attempt) * 0.5 + random.uniform(0.05, 0.35)
                    await asyncio.sleep(delay)
        raise RuntimeError(f"TMS request failed after retries: {last_exc}")

    async def get_shipment_by_awb(self, awb: str) -> Dict[str, Any]:
        return await self._request("GET", f"/v1/shipments/{awb}")

    async def list_ndr_events_paginated(self, limit: int = 50) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        seen_cursors = set()
        while True:
            params: Dict[str, Any] = {"limit": limit}
            if cursor:
                params["cursor"] = cursor
            data = await self._request("GET", "/v1/ndr-events", params=params)
            batch = data.get("items") or data.get("data") or []
            items.extend(batch)
            cursor = data.get("next_cursor")
            if not cursor or cursor in seen_cursors or not batch:
                break
            seen_cursors.add(cursor)
        return items

    async def write_back_outcome(
        self,
        awb: str,
        action_type: str,
        payload: Dict[str, Any],
        idempotency_key: str,
    ) -> Dict[str, Any]:
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/resolution",
            payload={"action_type": action_type, **payload},
            idempotency_key=idempotency_key,
        )
