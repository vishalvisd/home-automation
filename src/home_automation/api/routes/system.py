"""
The Pi's own readings, for the banner of the page: processor, heat,
memory, network, the RAM disk, the USB disk, cameras and uploads.

Read on demand: asking this address is what makes the Pi look. Nothing
runs when nobody asks.
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from home_automation.api.dependencies import get_system_status_service
from home_automation.services.system_status_service import SystemStatusService


router = APIRouter(
    prefix="/api/system",
    tags=["system"],
)


@router.get("/status")
def system_status(
    service: Annotated[
        SystemStatusService,
        Depends(get_system_status_service),
    ],
) -> dict:
    return service.status()
