"""Locate an already mounted Windows installation in this mount namespace."""
import re
import stat
from pathlib import Path

from .registry import Error, require

SYSTEM = Path('Windows/System32/config/SYSTEM')
NTFS_TYPES = {'ntfs', 'ntfs3', 'fuseblk', 'fuse.ntfs-3g'}


def mountpoints(lines):
    for line in lines:
        fields, separator, tail = line.partition(' - ')
        parts = fields.split()
        fs = tail.split()
        if not separator or len(parts) < 6 or not fs or fs[0] not in NTFS_TYPES:
            continue
        # mountinfo escapes whitespace and literal backslashes as octal bytes.
        name = re.sub(r'\\(040|011|012|134)', lambda m: chr(int(m[1], 8)), parts[4])
        if name.startswith('/'):
            yield Path(name)


def windows_mount(explicit=None, *, mountinfo=Path('/proc/self/mountinfo')):
    if explicit is not None:
        return explicit.resolve()
    try:
        with mountinfo.open(encoding='utf-8', errors='surrogateescape') as stream:
            mounts = sorted(set(mountpoints(stream)))
    except OSError:
        raise Error('Cannot read mount table. Specify --win-mount') from None

    candidates = []
    for mount in mounts:
        hive = mount / SYSTEM
        try:
            if hive.resolve(strict=True) == hive and stat.S_ISREG(hive.stat().st_mode):
                candidates.append(mount)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, RuntimeError):
            raise Error(f'Cannot check {str(mount)!r}. Specify --win-mount') from None

    require(candidates, 'No mounted Windows volume found. Check BitLocker and mounts '
                        'or specify --win-mount')
    require(len(candidates) == 1, 'Multiple installations found. Choose one with --win-mount  '
            + ', '.join(repr(str(p)) for p in candidates))
    return candidates[0]
