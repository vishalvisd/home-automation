"""
The addresses of the Recordings tab: see what is stored for a camera
and day, and download a stretch of it as one file, from the disk copy
or the cloud copy.

Looking and downloads up to an hour need no password, by the owner's
choice (29 Nov 2026). A longer download asks for the admin password
(6 Dec 2026), through a ticket: see clip_download_service.py.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from home_automation.api.dependencies import get_clip_download_service
from home_automation.api.guards import AdminRequired
from home_automation.services.clip_download_service import (
    ClipDownloadService,
    DownloadLimitError,
    NoClipsError,
    SourceUnavailableError,
)
from home_automation.services.clip_join import JoinError
from home_automation.services.clip_naming import LOCAL_TIME_ZONE


router = APIRouter(
    prefix="/api/cameras/recordings",
    tags=["recordings"],
)

ServiceDependency = Annotated[
    ClipDownloadService,
    Depends(get_clip_download_service),
]

START_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$"

Source = Annotated[Literal["disk", "cloud"], Query()]
Camera = Annotated[str, Query(pattern=r"^cam\d+$")]
Start = Annotated[
    str,
    Query(
        pattern=START_PATTERN,
        description="India time, for example 2026-11-28T14:00",
    ),
]
Minutes = Annotated[int, Query(ge=1, le=1440)]


class TicketRequest(BaseModel):
    """The stretch a long download is wanted for."""

    source: Literal["disk", "cloud"]
    camera: str = Field(pattern=r"^cam\d+$")
    start: str = Field(pattern=START_PATTERN)
    minutes: int = Field(ge=1, le=1440)


def _start_time(start: str) -> datetime:
    """The start as typed in the page. Clip names are in India time,
    so the start is too, wherever the browser is."""

    try:
        return datetime.fromisoformat(start).replace(tzinfo=LOCAL_TIME_ZONE)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Not a date and time.") from error


@router.get("/status")
def recordings_status(service: ServiceDependency) -> dict:
    """Cameras, which sources can be read, the limit and the running
    download. Wakes nothing."""

    return service.status()


@router.get("/clips")
def recordings_clips(
    service: ServiceDependency,
    source: Source,
    camera: Camera,
    day: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
) -> list[dict]:
    """The clips of one camera and day. From the disk this wakes it."""

    try:
        return service.day_clips(source, camera, day)
    except SourceUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get("/check")
def recordings_check(
    service: ServiceDependency,
    source: Source,
    camera: Camera,
    start: Start,
    minutes: Minutes,
) -> dict:
    """What a download would hold and whether it may start now."""

    try:
        return service.check(source, camera, _start_time(start), minutes)
    except SourceUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.post("/ticket", dependencies=[AdminRequired])
def recordings_ticket(
    service: ServiceDependency,
    request: TicketRequest,
) -> dict:
    """
    A ticket for one download of this stretch, for a download long
    enough to ask for the admin password. The browser fetches the file
    by itself and cannot send the password with it, so it hands in
    this ticket instead: good once, for a minute.
    """

    return {
        "ticket": service.issue_ticket(
            request.source,
            request.camera,
            _start_time(request.start),
            request.minutes,
        ),
    }


@router.get("/download")
def recordings_download(
    service: ServiceDependency,
    source: Source,
    camera: Camera,
    start: Start,
    minutes: Minutes,
    ticket: Annotated[str | None, Query(max_length=100)] = None,
) -> StreamingResponse:
    """
    The clips of that stretch joined into one file. Whole clips are
    sent, so the file starts up to one clip earlier and ends up to one
    clip later than asked. A stretch nothing was recorded in is simply
    left out.
    """

    started_at = _start_time(start)

    if service.needs_password(minutes) and not service.redeem_ticket(
        ticket, source, camera, started_at, minutes
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "A download this long asks for the admin password. "
                "Start it from the Recordings tab."
            ),
        )

    try:
        download = service.download(source, camera, started_at, minutes)
    except NoClipsError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DownloadLimitError as error:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(error),
        ) from error
    except JoinError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except SourceUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    return StreamingResponse(
        download,
        media_type=download.media_type,
        headers={
            "Content-Length": str(download.total_bytes),
            "Content-Disposition": f'attachment; filename="{download.file_name}"',
            "Cache-Control": "no-store",
        },
    )
