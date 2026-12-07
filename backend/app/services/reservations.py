from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text

from app.core.database_pool import db_pool


def monthly_bounds(month: int, year: int, property_timezone: str):
    """Half-open UTC interval for a calendar month in the property's timezone."""
    zone = ZoneInfo(property_timezone)
    start = datetime(year, month, 1, tzinfo=zone)
    end = datetime(year + 1, 1, 1, tzinfo=zone) if month == 12 else datetime(year, month + 1, 1, tzinfo=zone)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


async def calculate_monthly_revenue(
    property_id: str, month: int, year: int, tenant_id: str, db_session=None
) -> Decimal:
    summary = await calculate_total_revenue(property_id, tenant_id, month, year, db_session)
    return Decimal(summary["total"])


async def calculate_total_revenue(
    property_id: str, tenant_id: str, month: Optional[int] = None,
    year: Optional[int] = None, db_session=None
) -> Dict[str, Any]:
    """Sum stored NUMERIC amounts, then round the aggregate once for reporting."""
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant assigned")
    if (month is None) != (year is None):
        raise ValueError("month and year must be supplied together")
    if db_session is not None:
        return await _query_revenue(db_session, property_id, tenant_id, month, year)
    await db_pool.initialize()
    async with db_pool.get_session() as session:
        return await _query_revenue(session, property_id, tenant_id, month, year)


async def _query_revenue(session, property_id, tenant_id, month, year):
    params = {"property_id": property_id, "tenant_id": tenant_id}
    result = await session.execute(text("""
        SELECT timezone FROM properties
        WHERE id = :property_id AND tenant_id = :tenant_id
    """), params)
    property_row = result.fetchone()
    if property_row is None:
        # Same response for nonexistent properties and another tenant's properties.
        raise HTTPException(status_code=404, detail="Property not found")

    period_filter = ""
    if month is not None:
        start, end = monthly_bounds(month, year, property_row.timezone)
        params.update(start=start, end=end)
        period_filter = "AND check_in_date >= :start AND check_in_date < :end"

    result = await session.execute(text(f"""
        SELECT currency, SUM(total_amount) AS total_revenue, COUNT(*) AS reservation_count
        FROM reservations
        WHERE property_id = :property_id AND tenant_id = :tenant_id
        {period_filter}
        GROUP BY currency
    """), params)
    rows = result.fetchall()
    if len(rows) > 1:
        raise HTTPException(status_code=409, detail="Cannot combine different currencies in one revenue total")
    row = rows[0] if rows else None
    if row and not row.currency:
        raise HTTPException(status_code=409, detail="Reservation currency is missing")

    total = row.total_revenue if row else Decimal("0")
    return {
        "property_id": property_id,
        "tenant_id": tenant_id,
        "total": format(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f"),
        "currency": row.currency if row else "USD",
        "count": row.reservation_count if row else 0,
    }
