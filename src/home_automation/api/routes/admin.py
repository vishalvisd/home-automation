"""
Setting, checking and changing the admin password. What it guards is
in api/guards.py.
"""

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from home_automation.api.guards import (
    AdminPassphraseDependency,
    AdminRequired,
    from_the_pi_itself,
)
from home_automation.services.passphrase_service import (
    InvalidPassphraseError,
    PassphraseAlreadySetError,
    WrongPassphraseError,
)


router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
)


class PassphraseBody(BaseModel):
    passphrase: str


class ChangeBody(BaseModel):
    current: str
    new: str


@router.get("/passphrase")
def passphrase_state(
    passphrases: AdminPassphraseDependency,
) -> dict:
    """Open to anyone: says only whether an admin password is set."""

    return {"set": passphrases.is_set()}


@router.post("/passphrase")
def set_passphrase(
    body: PassphraseBody,
    passphrases: AdminPassphraseDependency,
) -> dict:
    """Sets the password the first time. Refused once one is set."""

    try:
        passphrases.set_first(body.passphrase)
    except InvalidPassphraseError as error:
        raise HTTPException(
            status_code=422,
            detail=str(error),
        ) from error
    except PassphraseAlreadySetError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An admin password is already set.",
        )

    return {"set": True}


@router.post("/passphrase/check", dependencies=[AdminRequired])
def check_passphrase(request: Request) -> dict:
    """Answers 200 when the password in the header is right."""

    # A request from the Pi itself passes the guard without a
    # password, and must not be told that an empty one is right.
    if from_the_pi_itself(request):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Requests from the Pi itself need no admin password.",
        )

    return {"ok": True}


@router.post("/passphrase/change")
def change_passphrase(
    body: ChangeBody,
    passphrases: AdminPassphraseDependency,
) -> dict:
    """Replaces the password; the present one is given in the body."""

    try:
        passphrases.change(body.current, body.new)
    except InvalidPassphraseError as error:
        raise HTTPException(
            status_code=422,
            detail=str(error),
        ) from error
    except WrongPassphraseError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="The present admin password is wrong.",
        )

    return {"changed": True}
