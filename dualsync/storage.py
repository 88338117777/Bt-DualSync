import hashlib
import json
import os
import shutil
import struct
from functools import reduce
from operator import xor
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .mounts import SYSTEM
from .records import mac, MAC, linux
from .registry import Error, require


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def clean(raw):
    require(len(raw) >= 4096 and raw[:4] == b'regf', '无效 SYSTEM hive，检查分区或 BitLocker')
    checksum = reduce(xor, struct.unpack_from('<127I', raw))
    checksum = {0: 1, 0xffffffff: 0xfffffffe}.get(checksum, checksum)
    require(checksum == int.from_bytes(raw[508:512], 'little'), 'SYSTEM 头校验失败')
    require(raw[4:8] == raw[8:12], 'SYSTEM hive 未正常关闭，请在 Windows 完整关机')


def syncdir(folder):
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, raw):
    if raw is None:
        if not path.exists():
            return
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            tmp = Path(stream.name)
            try:
                stream.write(raw)
                stream.flush()
                if path.exists():
                    shutil.copymode(path, tmp)
                    if path.name == 'SYSTEM':
                        shutil.copystat(path, tmp)
                os.fsync(stream.fileno())
                stream.close()
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    syncdir(path.parent)


def read(path):
    require(not path.is_symlink(), '拒绝符号链接')
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


class Store:
    def __init__(self, mount, blue, home):
        self.mount, self.blue, self.home = mount, blue, home
        self.hive = mount / SYSTEM
        require(self.hive.resolve() == self.hive and self.hive.is_file(),
                '找不到 SYSTEM，检查 Windows 挂载点、访问权限和 BitLocker')
        self.state = home / 'state.json'
        self.original = {'SYSTEM': read(self.hive), 'state': read(self.state)}
        clean(self.original['SYSTEM'])
        self.devices = {}
        self.adapters = set()
        for adapter in blue.iterdir():
            if not MAC.fullmatch(adapter.name) or not adapter.is_dir():
                continue
            a = mac(adapter.name)
            require(adapter.name == a and not adapter.is_symlink(), '非标准适配器目录')
            self.adapters.add(a)
            for entry in adapter.iterdir():
                if not MAC.fullmatch(entry.name):
                    continue
                d = mac(entry.name)
                name = f'{a}/{d}/info'
                require(entry.name == d, '非标准设备目录')
                raw = read(self.path(name))
                if raw is not None:
                    self.original[name] = raw
                    self.devices[a, d] = linux(raw)

    def path(self, name):
        if name == 'SYSTEM':
            return self.hive
        if name == 'state':
            return self.state
        a, d, leaf = name.split('/')
        require(a == mac(a) and d == mac(d) and leaf == 'info', '非法备份路径')
        path = self.blue / name
        require(path.resolve() == path, '拒绝符号链接')
        return path

    def guard(self, *, writing_windows):
        require(read(self.hive) == self.original['SYSTEM'], 'SYSTEM 已变化，请重试')
        if not writing_windows:
            return
        hiber = next((p for p in self.mount.iterdir() if p.name.lower() == 'hiberfil.sys'), None)
        if hiber:
            require(hiber.is_file() and not hiber.is_symlink(), '无法验证休眠状态')
            with hiber.open('rb') as stream:
                header = stream.read(4096)
            require(len(header) == 4096 and not any(header),
                    '可能处于休眠或快速启动状态，请关闭休眠并完整关机')

    def snapshot(self, names, moves=()):
        folder = self.home / 'backups' / (now().replace(':', '-') + '-' + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, mode=0o700)
        print('备份含敏感密钥，请妥善保管并及时删除', folder, flush=True)
        sums = {}
        for name in set(names) | set(self.original):
            raw = self.original.get(name)
            sums[name] = None if raw is None else digest(raw)
            if raw is not None:
                atomic(folder / name, raw)
        meta = dict(files=sums, restore=sorted(names), moves=list(moves), mount=str(self.mount))
        atomic(folder / 'manifest.json', json.dumps(meta).encode())
        syncdir(folder.parent)
        return folder

    def restore(self, ident):
        require(Path(ident).name == ident and ident not in ('', '.', '..'), '请输入备份目录名')
        folder = self.home / 'backups' / ident
        meta = json.loads((folder / 'manifest.json').read_bytes())
        require(meta['mount'] == str(self.mount), 'Windows 挂载路径不同')
        changes = {}
        for name, checksum in meta['files'].items():
            self.path(name)
            raw = read(folder / name)
            require((digest(raw) if raw is not None else None) == checksum, '备份损坏')
            if name in meta['restore'] and raw != self.original.get(name):
                changes[name] = raw
        moves = []
        for old, new in meta['moves']:
            if self.path(new).parent.exists():
                moves.append((new, old))
                changes.pop(new, None)
        return changes, moves

    def commit(self, changes, moves, dry, *, verbose=True, verify=()):
        if not changes and not moves:
            return
        self.guard(writing_windows='SYSTEM' in changes)
        if 'SYSTEM' in changes:
            clean(changes['SYSTEM'])
            require(not os.statvfs(self.mount).f_flag & os.ST_RDONLY, 'Windows 分区只读')
        dirs = []
        for old, new in moves:
            src, dst = self.path(old).parent, self.path(new).parent
            require(src.parent == dst.parent and src.is_dir() and not dst.exists(), '地址目录冲突')
            dirs.append((src, dst))
        touched = set(changes)
        for old, new in moves:
            touched.update([old, new])
        for name in touched.union(verify):
            require(read(self.path(name)) == self.original.get(name), '数据已变化，请重试')
        if dry:
            print('dry-run', *(sorted(touched) if verbose else ['未写入']))
            return
        backup = self.snapshot(touched, moves)
        undo = []
        try:
            self.guard(writing_windows='SYSTEM' in changes)
            for name in touched.union(verify):
                require(read(self.path(name)) == self.original.get(name), '备份期间数据变化')
            for src, dst in dirs:
                src.rename(dst)
                undo.append((dst, src))
                syncdir(dst.parent)
            for name, raw in changes.items():
                path = self.path(name)
                prev = read(path)
                if not path.parent.exists():
                    path.parent.mkdir(mode=0o700)
                    undo.append((path.parent, None))
                undo.append((path, prev))
                atomic(path, raw)
            expected = {name: changes.get(name) for name in touched if name.endswith('/info')}
            for name, raw in expected.items():
                require(read(self.path(name)) == raw, '蓝牙配对文件回读失败')
        except BaseException:
            failed = False
            for path, prev in reversed(undo):
                try:
                    if isinstance(prev, Path):
                        path.rename(prev)
                    elif path.is_dir():
                        path.rmdir()
                    else:
                        atomic(path, prev)
                except OSError:
                    failed = True
            if failed:
                raise Error(f'回滚不完整，请立即从 {backup} 恢复') from None
            raise
        for name, raw in changes.items():
            if raw is None and name.endswith('/info'):
                try:
                    self.path(name).parent.rmdir()
                except OSError:
                    pass  # Never remove other files in a device directory.
        return expected
