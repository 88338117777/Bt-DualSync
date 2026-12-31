"""Apply committed BlueZ changes once per transaction."""
from subprocess import DEVNULL, SubprocessError, run

from .records import linux
from .registry import Error
from .storage import read


class ApplyError(Error):
    """Disk changes committed, but activation or verification failed."""


def restart(store, expected):
    try:
        run(['systemctl', 'restart', 'bluetooth.service'], check=True, timeout=30,
            stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL)
    except (OSError, SubprocessError):
        raise ApplyError('Saved. Restart failed. Run sudo systemctl restart bluetooth') from None

    # bluetoothd may flush cached records while shutting down.
    for name, raw in expected.items():
        try:
            actual = read(store.path(name))
        except (OSError, Error):
            raise ApplyError('Bluetooth restarted but verification failed. Check the backup') from None
        if actual == raw:
            continue
        if raw is None and actual is not None and linux(actual).metadata_only:
            continue
        if actual is not None and raw is not None:
            before, after = linux(raw), linux(actual)
            if not before.bad and not after.bad and before.groups == after.groups and before.fields == after.fields:
                continue
        raise ApplyError('Pairing changed after restart. Check the backup and refresh')
