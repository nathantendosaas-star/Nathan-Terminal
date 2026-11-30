import unittest
import httpx
from fastapi import HTTPException

from app.market_data.binance import BINANCE_KLINES_URLS, _get_binance_page


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.urls = []

    async def get(self, url, params=None):
        self.urls.append(url)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class BinanceEndpointFailoverTests(unittest.IsolatedAsyncioTestCase):
    async def test_rotates_to_another_public_endpoint_after_network_failure(self):
        client = FakeClient([
            httpx.ConnectError("edge unreachable", request=httpx.Request("GET", BINANCE_KLINES_URLS[0])),
            FakeResponse([[1, "1", "2", "0.5", "1.5", "10", 2]]),
        ])
        page = await _get_binance_page(client, {"symbol": "BTCUSDT", "interval": "1h", "limit": 1})
        self.assertEqual(len(page), 1)
        self.assertEqual(client.urls, list(BINANCE_KLINES_URLS[:2]))

    async def test_rotates_after_region_or_edge_rejection(self):
        request = httpx.Request("GET", BINANCE_KLINES_URLS[0])
        blocked = httpx.Response(451, request=request)
        client = FakeClient([
            httpx.HTTPStatusError("unavailable in this region", request=request, response=blocked),
            FakeResponse([]),
        ])
        self.assertEqual(await _get_binance_page(client, {"symbol": "BTCUSDT"}), [])
        self.assertEqual(len(client.urls), 2)

    async def test_all_endpoint_timeouts_return_gateway_timeout(self):
        outcomes = [
            httpx.ConnectTimeout("timeout", request=httpx.Request("GET", url))
            for url in BINANCE_KLINES_URLS
        ]
        with self.assertRaises(HTTPException) as raised:
            await _get_binance_page(FakeClient(outcomes), {"symbol": "BTCUSDT"})
        self.assertEqual(raised.exception.status_code, 504)


if __name__ == "__main__":
    unittest.main()
