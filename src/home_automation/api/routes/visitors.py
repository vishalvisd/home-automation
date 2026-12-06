"""
Who uses the page. Shown inside the "Over" tab, so both addresses are
behind that tab's passphrase (and under /api/mics, where the admin
password is not asked).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from home_automation.api.dependencies import get_visitor_service
from home_automation.api.routes.mics import PassphraseRequired
from home_automation.services.visitor_service import (
    MAX_NAME_LENGTH,
    VisitorService,
)


router = APIRouter(
    prefix="/api/mics/visitors",
    tags=["visitors"],
    dependencies=[PassphraseRequired],
)

VisitorServiceDependency = Annotated[
    VisitorService,
    Depends(get_visitor_service),
]


class DeviceName(BaseModel):
    name: str = Field(default="", max_length=MAX_NAME_LENGTH)


@router.get("")
def visitors(
    service: VisitorServiceDependency,
    limit: Annotated[int, Query(ge=1, le=5000)] = 200,
) -> dict:
    """The devices seen, who is on the page now, and the history."""

    return service.view(limit=limit)


@router.put("/{key}")
def name_device(
    key: str,
    body: DeviceName,
    service: VisitorServiceDependency,
) -> dict:
    """Give a device a name; an empty name takes it away."""

    try:
        return service.set_name(key, body.name)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="That device is not on the list any more.",
        )
