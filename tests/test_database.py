import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError


def test_migration_schema_matches_models(app):
    tables = set(inspect(app.state.engine).get_table_names())
    assert tables == {
        "alembic_version",
        "users",
        "settings",
        "categories",
        "receipts",
        "receipt_items",
        "receipt_detail_edits",
        "receipt_payments",
        "category_rules",
        "store_category_rules",
        "settlement_months",
        "settlement_members",
        "settlement_transfers",
    }
    command.check(Config("alembic.ini"))
    command.upgrade(Config("alembic.ini"), "head")
    with app.state.engine.connect() as connection:
        assert connection.scalar(text("SELECT COUNT(*) FROM categories")) == 4
        assert connection.scalar(text("PRAGMA foreign_keys")) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO receipt_items(receipt_id,line_no,name,amount_jpy,kind) "
        "VALUES(999,1,'milk',100,'product')",
        "INSERT INTO settlement_months(month,wallet_mode,status) "
        "VALUES('2026-13','single','unconfirmed')",
        "INSERT INTO receipts(created_by,status,ocr_status,total_jpy) "
        "VALUES(1,'draft','pending',1.5)",
        "INSERT INTO receipts(created_by,status,ocr_status,total_jpy) "
        "VALUES(1,'draft','pending',-1)",
        "INSERT INTO receipts(created_by,status,ocr_status) VALUES(1,'confirmed','pending')",
    ],
)
def test_db_rejects_invalid_data(app, statement):
    with app.state.engine.begin() as connection:
        with pytest.raises(IntegrityError):
            connection.execute(text(statement))


def test_global_rule_uniqueness_with_nullable_store(app):
    sql = (
        "INSERT INTO category_rules(normalized_name,store_key,category_id,updated_by) "
        "VALUES('milk',:store,1,1)"
    )
    with app.state.engine.begin() as connection:
        connection.execute(text(sql), {"store": None})
        connection.execute(text(sql), {"store": "shop-a"})
        with pytest.raises(IntegrityError):
            connection.execute(text(sql), {"store": None})


def test_referenced_category_cannot_be_deleted(app):
    with app.state.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO category_rules(normalized_name,category_id,updated_by) "
                "VALUES('milk',1,1)"
            )
        )
        with pytest.raises(IntegrityError):
            connection.execute(text("DELETE FROM categories WHERE id=1"))


def test_fresh_migration_round_trip(tmp_path, monkeypatch):
    from backend.db import make_engine

    url = f"sqlite:///{(tmp_path / 'roundtrip.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT COUNT(*) FROM categories")) == 4
    finally:
        engine.dispose()
