from http.client import HTTPException
from logging import getLogger
from pathlib import Path
from re import fullmatch
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import time
from typing import FrozenSet, Tuple
from urllib.request import urlopen

from filelock import FileLock

from .email_address import EmailAddress
from .exceptions import TLDNotFoundError
from .updater import ENV_IGNORE_UPDATER, TMP_PATH

LOGGER = getLogger(__name__)
URL = 'https://data.iana.org/TLD/tlds-alpha-by-domain.txt'
BUNDLED = Path(__file__).with_name('tlds.txt')
CACHE = TMP_PATH / 'tlds.txt'
REFRESH_INTERVAL = 5 * 24 * 60 * 60
Snapshot = Tuple[int, FrozenSet[str]]


def _parse(data: bytes) -> Snapshot:
    header, *lines = data.decode('ascii').splitlines()
    version = header.split(',')[0]
    labels = frozenset(line.lower() for line in lines)
    # Reject error pages and truncated downloads before replacing the cache.
    if (not fullmatch(r'# Version [0-9]{10}', version)
            or len(labels) < 1000 or not {'aaa', 'com', 'zw'} <= labels
            or not all(fullmatch(r'[a-z][a-z0-9-]{0,61}[a-z0-9]', label)
                       for label in labels)):
        raise ValueError('Invalid IANA TLD snapshot')
    return int(version.split()[-1]), labels


def _read(path: Path) -> Snapshot:
    try:
        return _parse(path.read_bytes())
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        LOGGER.warning('Cannot load %s', path, exc_info=True)
    return 0, frozenset()


def _refresh() -> None:
    global _snapshot, _next_refresh
    try:
        CACHE.parent.mkdir(exist_ok=True)
        with FileLock(str(CACHE) + '.lock', timeout=15):
            cached = _read(CACHE)
            if cached[0] and cached[0] >= _snapshot[0]:
                _snapshot = cached
                expires = CACHE.stat().st_mtime + REFRESH_INTERVAL
                if expires > time():
                    _next_refresh = expires
                    return
            with urlopen(URL, timeout=10) as response:
                data = response.read()
            updated = _parse(data)
            if updated[0] < _snapshot[0]:
                raise ValueError('Older IANA TLD snapshot')
            with TemporaryDirectory(dir=CACHE.parent) as directory:
                path = Path(directory) / CACHE.name
                path.write_bytes(data)
                path.replace(CACHE)
            _snapshot = updated
    except (OSError, HTTPException, ValueError):
        LOGGER.warning('Cannot refresh IANA TLD list', exc_info=True)
        _next_refresh = time() + 3600


_snapshot = max(_read(BUNDLED), _read(CACHE), key=lambda item: item[0])
_next_refresh = 0.0
_lock = Lock()


def tld_check(email_address: EmailAddress) -> None:
    global _next_refresh
    label = email_address.tld
    if label is None:
        return
    if not ENV_IGNORE_UPDATER and time() >= _next_refresh:
        with _lock:
            if time() >= _next_refresh:
                _next_refresh = time() + REFRESH_INTERVAL
                Thread(target=_refresh, daemon=True).start()
    labels = _snapshot[1]
    if not labels:
        LOGGER.error('No usable IANA list, skipping TLD check')
    elif '.' not in email_address.dns_domain.rstrip('.') or label not in labels:
        raise TLDNotFoundError
