import unittest

from app.analysis.chat_router import ChatMessage, MarketChatRequest, _normalize_symbol, _system_instruction


class MarketChatTests(unittest.TestCase):
    def test_normalizes_provider_symbols(self):
        self.assertEqual(_normalize_symbol("btc/usdt", "binance"), "BTCUSDT")
        self.assertEqual(_normalize_symbol(" aapl ", "twelvedata"), "AAPL")

    def test_request_keeps_chat_history_bounded_by_schema(self):
        request = MarketChatRequest(
            symbol="BTCUSDT",
            provider="binance",
            interval="1h",
            message="What happened today?",
            history=[ChatMessage(role="user", content="Earlier question")],
        )
        self.assertEqual(request.history[0].role, "user")
        self.assertEqual(request.message, "What happened today?")

    def test_system_instruction_separates_chat_from_forecasting(self):
        instruction = _system_instruction()
        self.assertIn("NOT the chart-forecasting workflow", instruction)
        self.assertIn("latest candle close", instruction)
        self.assertIn("Never invent prices", instruction)
        self.assertIn("RSS", instruction)


if __name__ == "__main__":
    unittest.main()
