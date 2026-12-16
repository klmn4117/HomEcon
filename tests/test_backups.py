import hashlib
import io
import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from backend.api import create_app
from backend.backups import BackupError, create_backup, restore_backup
from backend.cli import main
from backend.models import (
    CategoryRule,
    Receipt,
    ReceiptItem,
    ReceiptPayment,
    Setting,
    SettlementMember,
    SettlementMonth,
    SettlementTransfer,
)
from backend.storage_lock import StorageBusyError, database_file, storage_lock


@pytest.fixture
def household(app, tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    app.state.image_directory = images
    name = "a" * 32 + ".png"
    image = io.BytesIO()
    Image.new("RGB", (20, 30), "white").save(image, format="PNG")
    (images / name).write_bytes(image.getvalue())
    with Session(app.state.engine) as db:
        db.add(Setting(key="wallet", value_json={"mode": "multiple"}))
        db.add(
            SettlementMonth(
                month="2026-11",
                wallet_mode="multiple",
                status="confirmed",
                confirmed_at=datetime(2026, 11, 30),
                confirmed_by=1,
            )
        )
        db.add(
            Receipt(
                id=1,
                purchase_date=date(2026, 11, 1),
                store_name="復元確認店",
                total_jpy=500,
                status="confirmed",
                ocr_status="completed",
                created_by=1,
                image_path=name,
            )
        )
        db.flush()
        db.add(ReceiptItem(receipt_id=1, line_no=1, name="牛乳", amount_jpy=500, category_id=1))
        db.add(ReceiptPayment(receipt_id=1, payer_user_id=1, amount_jpy=500))
        db.add(CategoryRule(normalized_name="牛乳", store_key=None, category_id=1, updated_by=1))
        db.add(
            SettlementMember(
                month="2026-11", user_id=1, weight=1, paid_jpy=500, owed_jpy=250, net_jpy=250
            )
        )
        db.add(
            SettlementMember(
                month="2026-11", user_id=2, weight=1, paid_jpy=0, owed_jpy=250, net_jpy=-250
            )
        )
        db.add(
            SettlementTransfer(
                month="2026-11",
                from_user_id=2,
                to_user_id=1,
                amount_jpy=100,
                status="confirmed",
                transferred_at=datetime(2026, 11, 30),
                confirmed_at=datetime(2026, 11, 30),
            )
        )
        db.commit()
    return app, images, tmp_path / "backup.zip", tmp_path / "restored"


def snapshot_api(app):
    with TestClient(app) as client:
        token = client.post(
            "/auth/login", json={"username": "admin", "password": "test-password-123"}
        ).json()["access_token"]
        client.headers["Authorization"] = "Bearer " + token
        data = {}
        for path in [
            "/auth/me",
            "/users",
            "/categories?include_inactive=true",
            "/receipts/1",
            "/reports/monthly?month=2026-11",
            "/settlements/monthly?month=2026-11",
        ]:
            response = client.get(path)
            assert response.status_code == 200, response.text
            data[path] = response.json()
        data["image"] = client.get("/receipts/1/image").content
        return data


def test_restore_reproduces_login_receipts_reports_settlements_and_images(household):
    app, images, archive, destination = household
    before = snapshot_api(app)
    create_backup(str(app.state.engine.url), images, archive)
    restore_backup(archive, destination)
    restored = create_app(
        "sqlite:///" + (destination / "household.db").as_posix(),
        "new-restore-secret-at-least-32-bytes",
        image_directory=destination / "receipts",
    )
    assert snapshot_api(restored) == before
    with (
        sqlite3.connect(database_file(str(app.state.engine.url))) as source,
        sqlite3.connect(destination / "household.db") as target,
    ):
        # Every business table, including category rules and settings, survives.
        tables = [
            row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        for table in tables:
            assert (
                source.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
                == target.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            )


def test_cli_commands_and_failure_exit_code(household, monkeypatch, capsys):
    app, images, archive, destination = household
    monkeypatch.setenv("IMAGE_DIRECTORY", str(images))
    main(["backup", "--output", str(archive)])
    assert "Backup verified and saved" in capsys.readouterr().out
    main(["restore", "--archive", str(archive), "--destination", str(destination)])
    assert "Restore verified and saved" in capsys.readouterr().out
    original = (destination / "household.db").read_bytes()
    with pytest.raises(SystemExit) as error:
        main(["restore", "--archive", str(archive), "--destination", str(destination)])
    assert error.value.code == 1
    assert (destination / "household.db").read_bytes() == original
    assert "Error:" in capsys.readouterr().err


def test_live_server_and_other_process_block_backups(household):
    app, images, archive, _ = household
    url = str(app.state.engine.url)
    with TestClient(app):
        with pytest.raises(StorageBusyError):
            create_backup(url, images, archive)
        code = (
            "from pathlib import Path; from backend.storage_lock import storage_lock; import sys\n"
            "with storage_lock(sys.argv[1], Path(sys.argv[2])): pass"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, url, str(images)], capture_output=True, text=True
        )
        assert result.returncode != 0 and "StorageBusyError" in result.stderr
    assert not archive.exists()
    create_backup(url, images, archive)


def test_server_startup_does_not_recover_ocr_during_backup(household):
    app, images, _, _ = household
    with Session(app.state.engine) as db:
        db.get(Receipt, 1).ocr_status = "processing"
        db.commit()
    with storage_lock(str(app.state.engine.url), images):
        with pytest.raises(StorageBusyError), TestClient(app):
            pass
    with Session(app.state.engine) as db:
        assert db.get(Receipt, 1).ocr_status == "processing"


def rewrite(archive, change):
    with ZipFile(archive) as zipped:
        contents = {name: zipped.read(name) for name in zipped.namelist()}
    change(contents)
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zipped:
        for name, content in contents.items():
            zipped.writestr(name, content)


@pytest.mark.parametrize(
    "fault",
    [
        "hash",
        "missing-image",
        "traversal",
        "absolute",
        "symlink",
        "version",
        "schema",
        "bad-db",
        "foreign-key",
        "db-reference",
    ],
)
def test_invalid_archives_never_publish_a_destination(household, fault):
    app, images, archive, destination = household
    create_backup(str(app.state.engine.url), images, archive)

    def damage(contents):
        image = next(name for name in contents if name.startswith("receipts/"))
        manifest = json.loads(contents["manifest.json"])
        if fault == "hash":
            contents[image] = b"x" * len(contents[image])
        elif fault == "missing-image":
            del contents[image]
        elif fault == "traversal":
            contents["../outside"] = b"bad"
        elif fault == "absolute":
            contents["C:/outside"] = b"bad"
        elif fault == "version":
            manifest["format_version"] = 99
        elif fault == "schema":
            manifest["schema_revision"] = "future"
        elif fault in ("bad-db", "foreign-key", "db-reference"):
            if fault == "bad-db":
                contents["household.db"] = b"not sqlite"
            else:
                altered = destination.parent / "altered.db"
                altered.write_bytes(contents["household.db"])
                with sqlite3.connect(altered) as db:
                    if fault == "foreign-key":
                        db.execute("UPDATE receipt_items SET category_id=999")
                    else:
                        db.execute("UPDATE receipts SET image_path=?", ("b" * 32 + ".png",))
                contents["household.db"] = altered.read_bytes()
            value = contents["household.db"]
            manifest["files"]["household.db"] = {
                "size": len(value),
                "sha256": hashlib.sha256(value).hexdigest(),
            }
        contents["manifest.json"] = json.dumps(manifest).encode()

    rewrite(archive, damage)
    if fault == "symlink":
        from zipfile import ZipInfo

        with ZipFile(archive, "a") as zipped:
            link = ZipInfo("receipts/" + "c" * 32 + ".png")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            zipped.writestr(link, "outside")
    with pytest.raises(BackupError):
        restore_backup(archive, destination)
    assert not destination.exists()
    assert not (destination.parent / "outside").exists()
    assert not list(destination.parent.glob(".household-restore-*"))


def test_missing_source_image_and_existing_archive_are_not_overwritten(household):
    app, images, archive, _ = household
    archive.write_bytes(b"keep previous backup")
    with pytest.raises(BackupError):
        create_backup(str(app.state.engine.url), images, archive)
    assert archive.read_bytes() == b"keep previous backup"
    archive.unlink()
    next(images.glob("*.png")).unlink()
    with pytest.raises(BackupError):
        create_backup(str(app.state.engine.url), images, archive)
    assert not archive.exists()
    assert not list(archive.parent.glob(".household-backup-*"))


def test_wal_committed_data_is_included(household):
    app, images, archive, destination = household
    app.state.engine.dispose()
    with sqlite3.connect(database_file(str(app.state.engine.url))) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE users SET display_name='WAL確認' WHERE id=1")
        db.commit()
        create_backup(str(app.state.engine.url), images, archive)
    restore_backup(archive, destination)
    with sqlite3.connect(destination / "household.db") as db:
        assert db.execute("SELECT display_name FROM users WHERE id=1").fetchone() == ("WAL確認",)


@pytest.mark.parametrize(
    "url", ["sqlite://", "sqlite:///:memory:", "sqlite:///file.db?mode=ro", "postgresql://host/db"]
)
def test_unsupported_database_urls_are_rejected(url):
    with pytest.raises(ValueError):
        database_file(url)


def test_restore_cleanup_if_publishing_fails(household, monkeypatch):
    import backend.backups as backups

    app, images, archive, destination = household
    create_backup(str(app.state.engine.url), images, archive)
    move = backups.shutil.move

    def fail_second(source, target):
        if str(source).endswith("receipts"):
            raise OSError("simulated disk failure")
        return move(source, target)

    monkeypatch.setattr(backups.shutil, "move", fail_second)
    with pytest.raises(OSError):
        restore_backup(archive, destination)
    assert not destination.exists()
    assert archive.is_file()


@pytest.mark.parametrize("fault", ["duplicates", "size-limit", "truncated", "missing-table"])
def test_additional_archive_rejections(household, monkeypatch, fault):
    import backend.backups as backups

    app, images, archive, destination = household
    create_backup(str(app.state.engine.url), images, archive)
    if fault == "duplicates":
        with ZipFile(archive, "a") as zipped, pytest.warns(UserWarning):
            zipped.writestr("manifest.json", "{}")
    elif fault == "size-limit":
        monkeypatch.setattr(backups, "MAX_EXPANDED_BYTES", 1)
    elif fault == "truncated":
        archive.write_bytes(archive.read_bytes()[:100])
    else:

        def remove_table(contents):
            altered = destination.parent / "incomplete.db"
            altered.write_bytes(contents["household.db"])
            with sqlite3.connect(altered) as db:
                db.execute("DROP TABLE category_rules")
            contents["household.db"] = altered.read_bytes()
            manifest = json.loads(contents["manifest.json"])
            manifest["files"]["household.db"] = {
                "size": len(contents["household.db"]),
                "sha256": hashlib.sha256(contents["household.db"]).hexdigest(),
            }
            contents["manifest.json"] = json.dumps(manifest).encode()

        rewrite(archive, remove_table)
    with pytest.raises(BackupError):
        restore_backup(archive, destination)
    assert not destination.exists()


def test_empty_household_and_missing_database(app, tmp_path):
    images, archive, destination = (
        tmp_path / "no-images",
        tmp_path / "empty.zip",
        tmp_path / "empty",
    )
    create_backup(str(app.state.engine.url), images, archive)
    restore_backup(archive, destination)
    assert list((destination / "receipts").iterdir()) == []
    missing = tmp_path / "missing.db"
    with pytest.raises(BackupError):
        create_backup("sqlite:///" + missing.as_posix(), images, tmp_path / "missing.zip")
    assert not missing.exists()


def test_create_admin_cli_remains_usable_offline(app, monkeypatch, capsys):
    monkeypatch.setattr("backend.cli.getpass", lambda prompt: "another-password-123")
    main(["create-admin", "--username", "backupadmin", "--display-name", "追加管理者"])
    assert "Administrator created" in capsys.readouterr().out
    with TestClient(app) as client:
        assert (
            client.post(
                "/auth/login", json={"username": "backupadmin", "password": "another-password-123"}
            ).status_code
            == 200
        )


def test_shared_image_directory_is_locked_without_creating_it(tmp_path):
    images = tmp_path / "images"
    first = "sqlite:///" + (tmp_path / "first.db").as_posix()
    second = "sqlite:///" + (tmp_path / "second.db").as_posix()
    with storage_lock(first, images):
        with pytest.raises(StorageBusyError), storage_lock(second, images):
            pass
        assert not images.exists()
    with storage_lock(second, images):
        assert not images.exists()
