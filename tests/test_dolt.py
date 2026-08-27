import shutil

import pytest

from dolt_bdd.dolt import DoltDB, DoltError, sql_quote

pytestmark = pytest.mark.skipif(shutil.which("dolt") is None, reason="dolt CLI not installed")


@pytest.fixture
def db(tmp_path):
    db = DoltDB(tmp_path / "dolt")
    db.initialize()
    return db


def test_sql_quote():
    assert sql_quote(None) == "NULL"
    assert sql_quote(42) == "42"
    assert sql_quote(True) == "TRUE"
    assert sql_quote("it's") == "'it''s'"
    assert sql_quote(["a", "b"]) == "'[\"a\", \"b\"]'"


def test_initialize_creates_schema(db, tmp_path):
    assert db.exists
    tables = {row["Tables_in_dolt"] for row in db.query("SHOW TABLES")}
    assert tables >= {
        "features", "scenarios", "scenario_steps", "steps", "step_aliases", "glossary",
    }
    # idempotent
    db.initialize()


def test_execute_and_query_roundtrip(db):
    db.execute(
        "INSERT INTO steps (id, text, status, tags) VALUES "
        f"({sql_quote('st-1')}, {sql_quote("it's a 'step'")}, {sql_quote('pending')}, {sql_quote(['a'])})"
    )
    rows = db.query("SELECT id, text, status, tags FROM steps")
    assert rows == [{"id": "st-1", "text": "it's a 'step'", "status": "pending", "tags": ["a"]}]
    assert db.query("SELECT * FROM steps WHERE id = 'nope'") == []


def test_query_error_raises(db):
    with pytest.raises(DoltError):
        db.query("SELECT * FROM no_such_table")


def test_commit_tolerates_nothing_to_commit(db):
    db.execute(f"INSERT INTO glossary (id, term) VALUES ({sql_quote('gl-1')}, {sql_quote('t')})")
    db.commit("first")
    db.commit("empty")  # must not raise
    log = db.query("SELECT message FROM dolt_log")
    assert any(row["message"] == "first" for row in log)
    assert not any(row["message"] == "empty" for row in log)


def test_exists_false_before_init(tmp_path):
    assert not DoltDB(tmp_path / "nowhere").exists
