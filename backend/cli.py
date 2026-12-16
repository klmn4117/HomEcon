import argparse
import os
from getpass import getpass
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.api import UserCreate
from backend.backups import BackupError, create_backup, restore_backup
from backend.db import database_url, make_engine
from backend.models import User
from backend.security import passwords
from backend.storage_lock import StorageBusyError, storage_lock


def create_admin(args, parser):
    password = getpass("Password (12+ characters): ")
    if password != getpass("Repeat password: "):
        parser.exit(1, "Passwords do not match\n")
    try:
        body = UserCreate(
            username=args.username, display_name=args.display_name, password=password, is_admin=True
        )
    except ValidationError:
        parser.exit(1, "Invalid username, display name, or password (minimum 12 characters)\n")
    with storage_lock(database_url(), Path(os.environ.get("IMAGE_DIRECTORY", "data/receipts"))):
        engine = make_engine(database_url())
        try:
            with Session(engine) as db:
                if db.scalar(select(User.id).where(User.username == body.username)) is not None:
                    parser.exit(1, "Username already exists\n")
                db.add(
                    User(
                        username=body.username,
                        display_name=body.display_name,
                        password_hash=passwords.hash(body.password.get_secret_value()),
                        is_admin=True,
                    )
                )
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    parser.exit(1, "Username already exists\n")
        finally:
            engine.dispose()
    print("Administrator created")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Household offline administration")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="Create an administrator (server stopped)")
    admin.add_argument("--username", required=True)
    admin.add_argument("--display-name", required=True)
    backup = commands.add_parser("backup", help="Back up DB and referenced images (server stopped)")
    backup.add_argument("--output", type=Path, required=True, help="New ZIP file")
    restore = commands.add_parser("restore", help="Validate and restore to a new directory")
    restore.add_argument("--archive", type=Path, required=True)
    restore.add_argument(
        "--destination", type=Path, required=True, help="Directory that does not exist"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "create-admin":
            create_admin(args, parser)
        elif args.command == "backup":
            output = create_backup(
                database_url(),
                Path(os.environ.get("IMAGE_DIRECTORY", "data/receipts")),
                args.output,
            )
            print(f"Backup verified and saved: {output}")
        else:
            destination = restore_backup(args.archive, args.destination)
            print(f"Restore verified and saved: {destination}")
            print(
                "Set DATABASE_URL and IMAGE_DIRECTORY to this directory and use a new AUTH_SECRET."
            )
    except (BackupError, StorageBusyError, OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
