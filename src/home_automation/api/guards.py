"""
The admin password, asked for by every address that changes something.

Looking at the page is open to anyone who can reach it. Switching a
relay, stopping the recording, saving a setting, running a script and
the like ask for the admin password (owner, 6 Dec 2026): others in the
house, a child included, could press every button before.

The page sends the password with each such request in the
X-Admin-Passphrase header, percent-encoded because a header cannot
carry every character. It keeps it only while "admin mode" is on, in
the page's memory; otherwise it asks at every click.

The room microphones have a password of their own and are not guarded
here (routes/mics.py).
"""

from typing import Annotated
from urllib.parse import unquote

from fastapi import Depends, Header, HTTPException, Request, status

from home_automation.api.dependencies import get_admin_passphrase_service
from home_automation.services.passphrase_service import PassphraseService


LOCAL_ADDRESSES = {"127.0.0.1", "::1"}

# Tailscale Funnel hands outside requests to the backend from the Pi's
# own address, so the address alone does not say "from the Pi itself".
# Tailscale sets X-Forwarded-Host on every request it passes on (read
# in its source, ipn/ipnlocal/serve.go, on 6 Dec 2026), and a visitor
# cannot take a header away. The others are listed to be on the safe
# side.
PASSED_ON_HEADERS = (
    "x-forwarded-host",
    "x-forwarded-for",
    "x-forwarded-proto",
    "forwarded",
    "tailscale-funnel-request",
    "tailscale-user-login",
)


AdminPassphraseDependency = Annotated[
    PassphraseService,
    Depends(get_admin_passphrase_service),
]


def from_the_pi_itself(request: Request) -> bool:
    """
    True for a request made on the Pi, to the Pi: the automation
    scripts switch relays that way, and so does the go2rtc install
    script. Whoever can do that already has a login to the Pi.
    """

    if request.client is None or request.client.host not in LOCAL_ADDRESSES:
        return False

    return not any(name in request.headers for name in PASSED_ON_HEADERS)


def require_admin(
    request: Request,
    passphrases: AdminPassphraseDependency,
    x_admin_passphrase: Annotated[str | None, Header()] = None,
) -> None:
    if from_the_pi_itself(request):
        return

    if not passphrases.is_set():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Set the admin password first.",
        )

    given = unquote(x_admin_passphrase or "")

    if not passphrases.check(given):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong admin password.",
        )


AdminRequired = Depends(require_admin)
