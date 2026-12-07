import json
import logging
import re
from typing import Any, Dict, Optional

import redis.asyncio as redis

from app.config import settings
from app.services.reservations import calculate_total_revenue

logger = logging.getLogger(__name__)
redis_client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)


async def get_revenue_summary(
    property_id: str, tenant_id: str, month: Optional[int] = None, year: Optional[int] = None
) -> Dict[str, Any]:
    # Ignore legacy entries that could contain another tenant's data.
    # JSON encoding avoids collisions between IDs containing delimiters.
    cache_key = "revenue:v2:" + json.dumps([tenant_id, property_id, year, month], separators=(",", ":"))
    try:
        cached = await redis_client.get(cache_key)
        if cached:
            data = json.loads(cached)
            if (isinstance(data, dict)
                    and data.get("tenant_id") == tenant_id
                    and data.get("property_id") == property_id
                    and isinstance(data.get("total"), str)
                    and re.fullmatch(r"-?\d+\.\d{2}", data["total"])
                    and isinstance(data.get("currency"), str) and data["currency"]
                    and type(data.get("count")) is int and data["count"] >= 0):
                return data
    except (redis.RedisError, ValueError, UnicodeDecodeError):
        logger.warning("Revenue cache read failed; querying database", exc_info=True)

    # Database errors must propagate; never report invented revenue as real data.
    result = await calculate_total_revenue(property_id, tenant_id, month, year)
    try:
        await redis_client.setex(cache_key, 300, json.dumps(result))
    except redis.RedisError:
        logger.warning("Revenue cache write failed; returning database result", exc_info=True)
    return result
