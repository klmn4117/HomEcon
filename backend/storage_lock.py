"""Cooperative process locks shared by the server and offline maintenance commands."""

import os
from contextlib import ExitStack, contextmanager
from pathlib import Path

from sqlalchemy.engine import make_url


class StorageBusyError(RuntimeError):
    pass


def database_file(url: str) -> Path:
    parsed = make_url(url)
    if (
        parsed.drivername != "sqlite"
        or not parsed.database
        or parsed.database == ":memory:"
        or parsed.query
    ):
        raise ValueError("通常のファイル型SQLiteのDATABASE_URLを指定してください")
    return Path(parsed.database).resolve()


@contextmanager
def file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("ロックファイルにシンボリックリンクは使えません")
    with path.open("a+b") as handle:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise StorageBusyError(
                "保存先を使用中です。サーバーと他の管理コマンドを停止してください"
            ) from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def storage_lock(url: str, images: Path):
    db = database_file(url)
    images = images.resolve()
    paths = {
        db.with_name(db.name + ".maintenance.lock"),
        images.with_name(images.name + ".images.maintenance.lock"),
    }
    with ExitStack() as stack:
        for path in sorted(paths, key=lambda value: str(value).casefold()):
            stack.enter_context(file_lock(path))
        yield
