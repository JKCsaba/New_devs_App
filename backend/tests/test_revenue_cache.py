import json
import unittest
from unittest.mock import AsyncMock, patch

from redis.exceptions import ConnectionError
from sqlalchemy.exc import OperationalError

from app.services import cache


class RevenueCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.result = {"property_id": "prop-001", "tenant_id": "tenant-a",
                       "total": "2250.00", "currency": "USD", "count": 4}
        self.redis = AsyncMock()
        self.redis.get.return_value = None
        self.calculation = AsyncMock(return_value=self.result)
        self.redis_patch = patch.object(cache, "redis_client", self.redis)
        self.calculation_patch = patch.object(cache, "calculate_total_revenue", self.calculation)
        self.redis_patch.start()
        self.calculation_patch.start()
        self.addCleanup(self.redis_patch.stop)
        self.addCleanup(self.calculation_patch.stop)

    async def get_summary(self):
        return await cache.get_revenue_summary("prop-001", "tenant-a", 3, 2024)

    async def test_valid_cached_result_does_not_query_database(self):
        self.redis.get.return_value = json.dumps(self.result)
        self.assertEqual(await self.get_summary(), self.result)
        self.calculation.assert_not_awaited()

    async def test_cache_read_outage_uses_real_calculation(self):
        self.redis.get.side_effect = ConnectionError("Redis unavailable")
        self.assertEqual(await self.get_summary(), self.result)
        self.calculation.assert_awaited_once_with("prop-001", "tenant-a", 3, 2024)

    async def test_cache_write_outage_keeps_database_result(self):
        self.redis.setex.side_effect = ConnectionError("Redis unavailable")
        self.assertEqual(await self.get_summary(), self.result)

    async def test_corrupt_or_wrong_tenant_cache_recalculates(self):
        for value in [b"not json", b"[]", json.dumps({"tenant_id": "tenant-a", "property_id": "prop-001"}),
                      json.dumps({**self.result, "tenant_id": "tenant-b"}),
                      json.dumps({**self.result, "property_id": "prop-002"}),
                      json.dumps({**self.result, "total": "NaN"}),
                      json.dumps({**self.result, "total": 2250.0})]:
            with self.subTest(value=value):
                self.redis.get.return_value = value
                self.calculation.reset_mock()
                self.assertEqual(await self.get_summary(), self.result)
                self.calculation.assert_awaited_once()

    async def test_database_failure_never_creates_mock_revenue_or_cache_entry(self):
        self.calculation.side_effect = OperationalError("query", {}, Exception("Database unavailable"))
        with self.assertRaises(OperationalError):
            await self.get_summary()
        self.redis.setex.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
