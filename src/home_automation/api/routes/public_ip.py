"""
The home's public internet address and its last changes, for the
Public IP tab. Looking needs no password, by the owner's choice
(29 Nov 2026); "Check now" and the setting ask for the admin one.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from home_automation.api.guards import AdminRequired
from home_automation.api.dependencies import get_public_ip_service
from home_automation.services.public_ip_service import PublicIpService


router = APIRouter(
    prefix="/api/public-ip",
    tags=["public-ip"],
)

ServiceDependency = Annotated[
    PublicIpService,
    Depends(get_public_ip_service),
]


class PublicIpSettings(BaseModel):
    # How often the Pi looks for its address, in seconds.
    check_seconds: int


@router.get("")
def public_ip(service: ServiceDependency) -> dict:
    """The present address, the 20 before it, and the last check."""

    return service.status()


@router.post("/check", dependencies=[AdminRequired])
def public_ip_check(service: ServiceDependency) -> dict:
    """Check now instead of waiting for the hour. A check made less
    than a minute ago is not made again."""

    return service.check_now()


@router.put("/settings", dependencies=[AdminRequired])
def public_ip_settings(
    settings: PublicIpSettings,
    service: ServiceDependency,
) -> dict:
    """How often to look: 10 seconds to 6 hours. Used at once."""

    try:
        return service.set_check_seconds(settings.check_seconds)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
