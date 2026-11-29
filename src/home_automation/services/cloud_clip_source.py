"""
Reading the cloud copy back from Backblaze, for a download in the page.

The uploads rotate between several accounts, one account per day, so a
clip is looked for in every account the Pi knows, enabled or not: an
account switched off today may hold the clips of last week.

Nothing is kept on the Pi. A clip is fetched in two requests, a small
one for its index and one for its pictures and sound, and those bytes
are passed straight on to the browser.
"""

import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from b2sdk.v2 import B2Api, InMemoryAccountInfo

from home_automation.config.backblaze_credentials import BackblazeAccount
from home_automation.services.backblaze_credentials_service import (
    BackblazeCredentialsService,
)


LOGGER = logging.getLogger("home_automation")

READ_BYTES = 256 * 1024


class CloudUnavailableError(Exception):
    """No Backblaze account could be asked."""


class B2Connection:
    """One Backblaze account, signed in."""

    def __init__(self, account: BackblazeAccount) -> None:
        self._bucket_name = account.bucket
        self._api = B2Api(InMemoryAccountInfo())
        self._api.authorize_account(
            "production",
            account.key_id,
            account.application_key,
        )
        self._bucket = self._api.get_bucket_by_name(account.bucket)

    def list(self, prefix: str) -> list[tuple[str, int]]:
        """(name, size) of every file under this folder."""

        return [
            (file_version.file_name, file_version.size)
            for file_version, _folder in self._bucket.ls(
                folder_to_list=prefix,
                latest_only=True,
                recursive=True,
            )
        ]

    def pieces(self, key: str, start: int, count: int) -> Iterator[bytes]:
        """count bytes of one file from start, piece by piece."""

        url = self._api.get_download_url_for_file_name(self._bucket_name, key)

        with self._api.session.download_file_from_url(
            url,
            range_=(start, start + count - 1),
        ) as response:
            yield from response.iter_content(chunk_size=READ_BYTES)


class CloudClip:
    """A clip in Backblaze, read through its account."""

    def __init__(self, connection, key: str, size: int) -> None:
        self._connection = connection
        self.key = key
        self.name = key.rsplit("/", 1)[-1]
        self.size = size

    def read(self, start: int, count: int) -> bytes:
        return b"".join(self.pieces(start, count))

    def pieces(self, start: int, count: int) -> Iterator[bytes]:
        if count > 0:
            yield from self._connection.pieces(self.key, start, count)


class CloudClipSource:
    """
    Lists and reads the clips in every Backblaze account.

    "connect" signs in to one account; the check script passes a
    stand-in for it so no real account is needed.
    """

    def __init__(
        self,
        credentials_service: BackblazeCredentialsService,
        connect: Callable[[BackblazeAccount], object] = B2Connection,
    ) -> None:
        self._credentials_service = credentials_service
        self._connect = connect
        self._lock = Lock()

        # One connection per account, reused. The key ID is kept so a
        # changed key is noticed.
        self._connections: dict[str, tuple[str, object]] = {}

    def account_count(self) -> int:
        return len(self._credentials_service.get().accounts)

    def _connection_for(self, account: BackblazeAccount):
        with self._lock:
            cached = self._connections.get(account.name)

            if cached is not None and cached[0] == account.key_id:
                return cached[1]

        connection = self._connect(account)

        with self._lock:
            self._connections[account.name] = (account.key_id, connection)

        return connection

    def _each_connection(self) -> list[tuple[str, object]]:
        """(account name, connection) for every account that answers."""

        accounts = self._credentials_service.get().accounts

        if not accounts:
            raise CloudUnavailableError(
                "No Backblaze account is entered on the Pi."
            )

        def connect(account: BackblazeAccount):
            try:
                return account.name, self._connection_for(account), None
            except Exception as error:
                return account.name, None, error

        with ThreadPoolExecutor(max_workers=len(accounts)) as pool:
            results = list(pool.map(connect, accounts))

        for name, _connection, error in results:
            if error is not None:
                LOGGER.warning(
                    "Backblaze account skipped for a download: %s: %s",
                    name,
                    error,
                )

        working = [
            (name, connection)
            for name, connection, error in results
            if error is None
        ]

        if not working:
            raise CloudUnavailableError(
                "No Backblaze account could be reached: "
                + "; ".join(f"{name}: {error}" for name, _c, error in results)
            )

        return working

    def list(self, prefixes: list[str]) -> list[CloudClip]:
        """
        Every file under these folders, from every account. The same
        name in two accounts is taken from the first account that has
        it.
        """

        connections = self._each_connection()

        def files_of(pair: tuple[str, object]):
            name, connection = pair
            found = []

            for prefix in prefixes:
                try:
                    found += [
                        CloudClip(connection, key, size)
                        for key, size in connection.list(prefix)
                    ]
                except Exception as error:
                    LOGGER.warning(
                        "Backblaze account %s could not list %s: %s",
                        name,
                        prefix,
                        error,
                    )
                    self.forget(name)

            return found

        with ThreadPoolExecutor(max_workers=len(connections)) as pool:
            per_account = list(pool.map(files_of, connections))

        unique: dict[str, CloudClip] = {}

        for clips in per_account:
            for clip in clips:
                unique.setdefault(clip.key, clip)

        return list(unique.values())

    def forget(self, account_name: str) -> None:
        """Sign in afresh the next time this account is needed."""

        with self._lock:
            self._connections.pop(account_name, None)
