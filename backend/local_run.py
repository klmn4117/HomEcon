"""Run the app locally using its existing storage and CLI."""

import argparse
import os
import secrets
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend import cli
from backend.backups import read_only, schema_revision
from backend.db import database_url
from backend.storage_lock import StorageBusyError, database_file, file_lock, storage_lock

DEFAULT_CONFIG = Path("data/local-settings.json")


class LocalSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    database_url: str | None = None
    image_directory: str | None = None
    ocr_cpu_threads: int | None = Field(default=None, strict=True, ge=1, le=8)


def load_settings(path: Path | None):
    if path is None and not DEFAULT_CONFIG.exists():
        return
    try:
        settings = LocalSettings.model_validate_json(
            (path or DEFAULT_CONFIG).read_text(encoding="utf-8-sig")
        )
    except ValidationError as exc:
        raise ValueError("Invalid settings JSON. See README for supported fields.") from exc
    for field, key in (
        ("database_url", "DATABASE_URL"),
        ("image_directory", "IMAGE_DIRECTORY"),
        ("ocr_cpu_threads", "HOUSEHOLD_OCR_CPU_THREADS"),
    ):
        value = getattr(settings, field)
        if value is not None:
            os.environ[key] = str(value)


def local_secret(db: Path) -> str:
    path = db.with_name(db.name + ".auth-secret")
    lock = path.with_suffix(path.suffix + ".lock")
    with file_lock(lock):
        if not path.exists():
            with path.open("x", encoding="ascii") as output:
                output.write(secrets.token_urlsafe(48) + "\n")
        secret = path.read_text(encoding="ascii").strip()
        if len(secret) < 32:
            raise ValueError("Invalid local secret file. Restore it or move it aside to rotate.")
        return secret


def serve(db: Path, port: int, *, host: str = "127.0.0.1", behind_proxy: bool = False):
    if not Path("frontend/dist/index.html").is_file():
        raise ValueError("The web UI is not built. Run the preparation command from the README first.")
    if not db.is_file():
        raise ValueError("The SQLite database does not exist. Run the preparation command from the README first.")
    try:
        with closing(read_only(db)) as connection:
            revisions = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    except sqlite3.Error as exc:
        raise ValueError("Cannot read the database revision. Check the selected database.") from exc
    if revisions != [(schema_revision(),)]:
        raise ValueError("Database revision differs from the code. Run the preparation command from the README.")
    if not os.environ.get("AUTH_SECRET"):
        os.environ["AUTH_SECRET"] = local_secret(db)
    address = f"[{host}]" if ":" in host else host
    print(f"Open http://{address}:{port}/ . Press Ctrl+C to stop.", flush=True)
    uvicorn.run(
        "backend.api:create_app",
        factory=True,
        host=host,
        port=port,
        workers=1,
        proxy_headers=behind_proxy,
        forwarded_allow_ips=os.environ.get("HOMECON_TRUSTED_PROXIES", "127.0.0.1"),
    )


def prepare(url: str, images: Path):
    package_manager = shutil.which("pnpm")
    if package_manager is None:
        raise ValueError("pnpm is not available on PATH.")
    with storage_lock(url, images):
        subprocess.run(
            [package_manager, "-C", "frontend", "install", "--frozen-lockfile"], check=True
        )
        subprocess.run([package_manager, "-C", "frontend", "build"], check=True)
        command.upgrade(Config("alembic.ini"), "head")
    print("Preparation complete. Start the app using the command for your OS in the README.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    start = actions.add_parser("serve")
    start.add_argument("--port", type=int)
    start.add_argument(
        "--behind-proxy", action="store_true", help="Trust forwarding headers from the local proxy."
    )
    actions.add_parser("prepare")
    for name, flags in (
        ("backup", ("--output",)),
        ("restore", ("--archive", "--destination")),
        ("create-admin", ("--username", "--display-name")),
    ):
        action = actions.add_parser(name)
        for flag in flags:
            action.add_argument(flag, required=True)
    args = parser.parse_args()
    try:
        load_settings(args.config)
        if args.action == "serve":
            port = args.port if args.port is not None else int(os.environ.get("HOMECON_PORT", "8000"))
            if not 1 <= port <= 65535:
                raise ValueError("The app port must be between 1 and 65535.")
            behind_proxy = os.environ.get("HOMECON_BEHIND_PROXY", "0")
            if behind_proxy not in {"0", "1"}:
                raise ValueError("HOMECON_BEHIND_PROXY must be 0 or 1.")
            serve(
                database_file(database_url()),
                port,
                host=os.environ.get("HOMECON_BIND_HOST", "127.0.0.1"),
                behind_proxy=args.behind_proxy or behind_proxy == "1",
            )
        elif args.action == "prepare":
            prepare(database_url(), Path(os.environ.get("IMAGE_DIRECTORY", "data/receipts")))
        elif args.action == "backup":
            cli.main(["backup", "--output", args.output])
        elif args.action == "restore":
            cli.main(["restore", "--archive", args.archive, "--destination", args.destination])
        else:
            cli.main(
                ["create-admin", "--username", args.username, "--display-name", args.display_name]
            )
    except (OSError, ValueError, StorageBusyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
