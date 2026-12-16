"""Offline, versioned SQLite + referenced receipt-image archives. No live overwrite."""

import hashlib
import os
import re
import shutil
import sqlite3
import stat
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.models import User
from backend.storage_lock import database_file, storage_lock

MAX_EXPANDED_BYTES = 10 * 1024**3
MAX_DATABASE_BYTES = 2 * 1024**3
MAX_MANIFEST_BYTES = 16 * 1024**2
MAX_ENTRIES = 100000
IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.(?:jpg|png|webp)\Z")


class BackupError(ValueError):
    pass


class FileRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: int = Field(ge=0, strict=True)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["home-economics-manage"]
    format_version: Literal[1]
    created_at: str
    schema_revision: str
    files: dict[str, FileRecord]


def schema_revision() -> str:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


def read_only(path: Path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)


def inspect_database(path: Path) -> tuple[str, set[str]]:
    try:
        with closing(read_only(path)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("DBの整合性検査に失敗しました")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise BackupError("DBの参照整合性検査に失敗しました")
            revisions = db.execute("SELECT version_num FROM alembic_version").fetchall()
            expected = schema_revision()
            if revisions != [(expected,)]:
                raise BackupError("DBのスキーマ版がこのアプリと一致しません")
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if tables != set(User.metadata.tables) | {"alembic_version"}:
                raise BackupError("DBのテーブル構成がこのアプリと一致しません")
            for name, table in User.metadata.tables.items():
                columns = {row[1] for row in db.execute(f'PRAGMA table_info("{name}")')}
                if columns != set(table.columns.keys()):
                    raise BackupError("DBの列構成がこのアプリと一致しません")
            images = {
                row[0]
                for row in db.execute(
                    "SELECT image_path FROM receipts WHERE image_path IS NOT NULL"
                )
            }
            if any(not isinstance(name, str) or not IMAGE_NAME.fullmatch(name) for name in images):
                raise BackupError("DBの画像参照に不正なファイル名があります")
            return expected, images
    except sqlite3.Error as exc:
        raise BackupError("有効な家計簿DBを読み込めません") from exc


def record(path: Path) -> FileRecord:
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return FileRecord(size=path.stat().st_size, sha256=digest)


def valid_member(name: str) -> bool:
    return name == "household.db" or (
        name.startswith("receipts/") and bool(IMAGE_NAME.fullmatch(name[9:]))
    )


def verify_archive(archive: Path, stage: Path) -> Manifest:
    """Validate names before extraction, stream bounded contents, then inspect the DB."""
    try:
        with ZipFile(archive) as zipped:
            entries = zipped.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > MAX_ENTRIES or len(set(names)) != len(names):
                raise BackupError("アーカイブの件数上限超過、またはファイル名が重複しています")
            if "manifest.json" not in names or any(
                name != "manifest.json" and not valid_member(name) for name in names
            ):
                raise BackupError("アーカイブに不正なファイル名があります")
            if sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
                raise BackupError("展開後の容量上限（10GiB）を超えています")
            for entry in entries:
                kind = stat.S_IFMT(entry.external_attr >> 16)
                if (
                    kind not in (0, stat.S_IFREG)
                    or entry.flag_bits & 1
                    or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                ):
                    raise BackupError("リンク・特殊ファイル・暗号化など未対応の形式です")
                limit = (
                    MAX_MANIFEST_BYTES
                    if entry.filename == "manifest.json"
                    else MAX_DATABASE_BYTES
                    if entry.filename == "household.db"
                    else 10 * 1024**2
                )
                if entry.file_size > limit:
                    raise BackupError("ファイルの容量上限を超えています")
            raw = zipped.read("manifest.json")
            manifest = Manifest.model_validate_json(raw)
            if manifest.schema_revision != schema_revision():
                raise BackupError("バックアップのスキーマ版がこのアプリと一致しません")
            if "household.db" not in manifest.files or set(names) != set(manifest.files) | {
                "manifest.json"
            }:
                raise BackupError("目録とアーカイブの内容が一致しません")
            (stage / "receipts").mkdir()
            for name, expected in manifest.files.items():
                info = zipped.getinfo(name)
                if info.file_size != expected.size:
                    raise BackupError("目録のファイルサイズが一致しません")
                target = stage / name
                with zipped.open(info) as source, target.open("xb") as output:
                    remaining = expected.size
                    digest = hashlib.sha256()
                    while chunk := source.read(min(1024**2, remaining + 1)):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise BackupError("ファイルサイズが上限を超えています")
                        digest.update(chunk)
                        output.write(chunk)
                if remaining != 0 or digest.hexdigest() != expected.sha256:
                    raise BackupError("バックアップのハッシュ検査に失敗しました")
            _, images = inspect_database(stage / "household.db")
            if {name for name in manifest.files if name != "household.db"} != {
                f"receipts/{name}" for name in images
            }:
                raise BackupError("DBと画像の対応が一致しません")
            return manifest
    except (BadZipFile, ValidationError, KeyError, UnicodeError, RuntimeError) as exc:
        raise BackupError("バックアップが破損しているか、対応していない形式です") from exc


def create_backup(url: str, images: Path, output: Path) -> Path:
    source = database_file(url)
    images, output = images.resolve(), output.absolute()
    if not source.is_file():
        raise BackupError("バックアップ元のDBがありません")
    if output.exists() or output.is_symlink():
        raise BackupError("出力先は既に存在します。別のファイル名を指定してください")
    if not output.parent.is_dir():
        raise BackupError("出力先の親ディレクトリを先に作成してください")
    with (
        storage_lock(url, images),
        TemporaryDirectory(prefix=".household-backup-", dir=output.parent) as temporary,
    ):
        stage = Path(temporary)
        snapshot = stage / "household.db"
        with closing(read_only(source)) as db, closing(sqlite3.connect(snapshot)) as target:
            db.backup(target)
        revision, names = inspect_database(snapshot)
        files = {"household.db": record(snapshot)}
        archive = stage / "backup.zip"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zipped:
            zipped.write(snapshot, "household.db")
            for name in sorted(names):
                path = images / name
                if path.is_symlink() or not path.is_file():
                    raise BackupError(f"参照先の画像がありません、またはリンクです: {name}")
                files[f"receipts/{name}"] = record(path)
                zipped.write(path, f"receipts/{name}")
            manifest = Manifest(
                format="home-economics-manage",
                format_version=1,
                created_at=datetime.now(UTC).isoformat(),
                schema_revision=revision,
                files=files,
            )
            zipped.writestr("manifest.json", manifest.model_dump_json(indent=2))
        check = stage / "check"
        check.mkdir()
        verify_archive(archive, check)
        # Publish only a verified archive; never replace an existing backup.
        if os.name == "nt":
            os.rename(archive, output)
        else:
            os.link(archive, output)
        return output


def restore_backup(archive: Path, destination: Path) -> Path:
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise BackupError("復元先は既に存在します。新しいディレクトリを指定してください")
    if not destination.parent.is_dir():
        raise BackupError("復元先の親ディレクトリを先に作成してください")
    with TemporaryDirectory(prefix=".household-restore-", dir=destination.parent) as temporary:
        stage = Path(temporary)
        verify_archive(archive, stage)
        # Reserve a new destination only after every validation succeeds.
        destination.mkdir()
        try:
            for name in ("household.db", "receipts"):
                shutil.move(str(stage / name), destination / name)
        except BaseException:
            shutil.rmtree(destination)
            raise
    return destination
