"""
Unit tests for Local LLM client integration and graceful deterministic fallbacks.
"""

import unittest
from astra.brain.llm import LocalLLMClient


class TestLocalLLM(unittest.IsolatedAsyncioTestCase):
    def test_llm_client_initialization(self):
        client = LocalLLMClient(base_url="http://localhost:11434", default_model="qwen2.5:3b")
        self.assertEqual(client.default_model, "qwen2.5:3b")
        self.assertEqual(client.base_url, "http://localhost:11434")

    async def test_llm_offline_fallback(self):
        # Point to an unallocated port to test graceful offline detection
        client = LocalLLMClient(base_url="http://127.0.0.1:59999", timeout=0.5)
        online = await client.is_available_async()
        self.assertFalse(online)

        models = await client.list_models_async()
        self.assertEqual(models, [])

        # Intent parsing should gracefully return None rather than crashing
        intent = await client.parse_intent_llm("open firefox")
        self.assertIsNone(intent)


if __name__ == "__main__":
    unittest.main()
