import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.services.cache import get_revenue_summary
from app.core.auth import authenticate_request as get_current_user
from app.core.database_pool import get_db_session
from app.models.auth import AuthenticatedUser

router = APIRouter()
logger = logging.getLogger(__name__)


def require_tenant(user: AuthenticatedUser) -> str:
    if not user.tenant_id:
        raise HTTPException(status_code=403, detail="No tenant assigned")
    return user.tenant_id


@router.get("/dashboard/properties")
async def get_dashboard_properties(
    current_user: AuthenticatedUser = Depends(get_current_user),
    session=Depends(get_db_session),
):
    tenant_id = require_tenant(current_user)
    try:
        result = await session.execute(text("""
            SELECT id, name, timezone FROM properties
            WHERE tenant_id = :tenant_id ORDER BY name, id
        """), {"tenant_id": tenant_id})
        return [dict(row) for row in result.mappings()]
    except (SQLAlchemyError, OSError, TimeoutError) as error:
        logger.exception("Property query failed")
        raise HTTPException(status_code=503, detail="Property data is temporarily unavailable") from error


@router.get("/dashboard/summary")
async def get_dashboard_summary(
    property_id: str = Query(min_length=1),
    month: Optional[int] = Query(default=None, ge=1, le=12),
    year: Optional[int] = Query(default=None, ge=2, le=9998),
    current_user: AuthenticatedUser = Depends(get_current_user),
):
    tenant_id = require_tenant(current_user)
    if (month is None) != (year is None):
        raise HTTPException(status_code=422, detail="month and year must be supplied together")
    try:
        revenue_data = await get_revenue_summary(property_id, tenant_id, month, year)
    except (SQLAlchemyError, OSError, TimeoutError) as error:
        logger.exception("Revenue query failed")
        raise HTTPException(status_code=503, detail="Revenue data is temporarily unavailable") from error
    return {
        "property_id": revenue_data["property_id"],
        "total_revenue": revenue_data["total"],
        "currency": revenue_data["currency"],
        "reservations_count": revenue_data["count"],
        "month": month,
        "year": year,
    }
