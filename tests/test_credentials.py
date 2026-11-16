"""Credential isolation, fail-closed saves and recoverable legacy migrations."""

import json
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.credentials import SERVICE, UNAVAILABLE, SystemSecretStore
from app.database import Database
from app.errors import UserError
from app.main import create_app
from app.services import Store
from tests.conftest import experience, save_draft

KEY = "sk-fictional-migration-secret-7f092e1b"
REPLACEMENT = "sk-fictional-replacement-secret-a349d632"


def legacy_settings(path, key=KEY, *, wal=False):
    """Create the real v3 table, not a v4 table with only a version flag changed."""
    with sqlite3.connect(path) as c:
        if wal:
            c.execute("PRAGMA journal_mode=WAL")
        c.execute("DROP TABLE user_settings")
        c.execute("""CREATE TABLE user_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            llm_provider TEXT NOT NULL DEFAULT 'deepseek',
            llm_base_url TEXT NOT NULL DEFAULT 'https://api.deepseek.com/v1',
            llm_api_key TEXT NOT NULL DEFAULT '',
            llm_model TEXT NOT NULL DEFAULT 'deepseek-chat',
            profile_json TEXT NOT NULL DEFAULT '{}',
            writing_rules TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )""")
        c.execute(
            "INSERT INTO user_settings VALUES (1,?,?,?,?,?,?,?)",
            (
                "custom",
                "https://example.com/v1",
                key,
                "mock-model",
                json.dumps({"full_name": "虚构同学"}),
                "保留事实",
                "2026-11-06T00:00:00Z",
            ),
        )
        c.execute("PRAGMA user_version=3")


def assert_no_plaintext(database, secret):
    with database.transaction() as c:
        columns = {r["name"] for r in c.execute("PRAGMA table_info(user_settings)")}
        assert "llm_api_key" not in columns
        assert secret not in "\n".join(c.iterdump())
    for suffix in ("", "-wal", "-journal", "-shm"):
        from pathlib import Path

        path = Path(str(database.path) + suffix)
        if path.exists():
            assert secret.encode() not in path.read_bytes()


@pytest.mark.parametrize("wal", [False, True])
def test_legacy_plaintext_migrates_and_cleans_database_bytes(store, secret_store, wal):
    exp = experience(store)
    workspace = save_draft(store, store.create_workspace("虚构公司", "岗位"), [exp["id"]])
    frozen = store.submit(workspace["id"], workspace["updated_at"])["snapshot"]
    legacy_settings(store.db.path, wal=wal)
    store.db.initialize()
    settings = store.get_settings()
    assert settings["has_api_key"] and settings["api_key_masked"].endswith(KEY[-4:])
    assert settings["llm_model"] == "mock-model"
    assert settings["profile"]["full_name"] == "虚构同学"
    assert settings["writing_rules"] == "保留事实"
    assert settings["updated_at"] == "2026-11-06T00:00:00Z"
    assert store.get_settings(mask_key=False)["llm_api_key"] == KEY
    assert list(secret_store.values.values()) == [KEY]
    assert_no_plaintext(store.db, KEY)
    store.db.initialize()
    assert len(secret_store.values) == 1
    assert store.workspace(workspace["id"])["snapshot"] == frozen
    with store.db.transaction() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 6
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


def test_empty_legacy_key_needs_no_vault_and_no_plaintext_column(store, monkeypatch):
    legacy_settings(store.db.path, key="")
    monkeypatch.setattr(
        store.db.secrets, "store", Mock(side_effect=AssertionError("must not call"))
    )
    store.db.initialize()
    assert not store.get_settings()["has_api_key"]
    with store.db.transaction() as c:
        assert "llm_api_key" not in {
            r["name"] for r in c.execute("PRAGMA table_info(user_settings)")
        }


def test_migration_vault_failure_preserves_original_database_for_retry(
    store, secret_store, monkeypatch
):
    legacy_settings(store.db.path)
    original = secret_store.store
    monkeypatch.setattr(secret_store, "store", Mock(side_effect=UserError(UNAVAILABLE, 503)))
    with pytest.raises(UserError, match="系统安全存储"):
        store.db.initialize()
    with store.db.transaction() as c:
        assert c.execute("SELECT llm_api_key FROM user_settings").fetchone()[0] == KEY
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3
    monkeypatch.setattr(secret_store, "store", original)
    store.db.initialize()
    assert store.get_settings(mask_key=False)["llm_api_key"] == KEY
    assert_no_plaintext(store.db, KEY)


def test_sql_failure_after_vault_write_rolls_back_both_sides(store, secret_store):
    legacy_settings(store.db.path)
    # This view prevents the final ALTER RENAME after the original DROP.
    with store.db.transaction(write=True) as c:
        c.execute("CREATE VIEW legacy_settings_view AS SELECT llm_api_key FROM user_settings")
    with pytest.raises(sqlite3.OperationalError):
        store.db.initialize()
    assert not secret_store.values
    with store.db.transaction() as c:
        assert c.execute("SELECT llm_api_key FROM user_settings").fetchone()[0] == KEY


def test_cleanup_failure_keeps_committed_vault_entry_and_retries(store, secret_store, monkeypatch):
    legacy_settings(store.db.path)
    compact = store.db._compact_migrated_database
    monkeypatch.setattr(
        store.db, "_compact_migrated_database", Mock(side_effect=UserError("清理失败", 503))
    )
    with pytest.raises(UserError, match="清理失败"):
        store.db.initialize()
    assert store.get_settings(mask_key=False)["llm_api_key"] == KEY
    assert list(secret_store.values.values()) == [KEY]
    with store.db.transaction() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3
    monkeypatch.setattr(store.db, "_compact_migrated_database", compact)
    store.db.initialize()
    assert_no_plaintext(store.db, KEY)


def test_secure_settings_save_preserve_replace_and_database_copy_needs_vault(store, secret_store):
    first = store.save_settings({"llm_api_key": KEY, "profile": {"full_name": "虚构同学"}})
    assert first["has_api_key"] and KEY not in json.dumps(first)
    assert first["api_key_storage"] == "system_keyring"
    assert_no_plaintext(store.db, KEY)
    store.save_settings({"llm_api_key": ""})
    assert store.get_settings(mask_key=False)["llm_api_key"] == KEY
    store.save_settings({"llm_api_key": REPLACEMENT})
    assert list(secret_store.values.values()) == [REPLACEMENT]
    assert_no_plaintext(store.db, KEY)
    assert_no_plaintext(store.db, REPLACEMENT)
    # A stolen database supplies neither a decrypting key nor the actual credential.
    from tests.conftest import MemorySecretStore

    isolated = Store(Database(store.db.path, secret_store=MemorySecretStore()))
    assert isolated.get_settings()["has_api_key"]  # saved reference only
    with pytest.raises(UserError, match="未找到"):
        isolated.get_settings(mask_key=False)


def test_save_vault_failure_preserves_old_key_and_configuration(client, secret_store, monkeypatch):
    client.put("/api/settings", json={"llm_api_key": KEY})
    before = client.get("/api/settings").json()
    monkeypatch.setattr(secret_store, "store", Mock(side_effect=UserError(UNAVAILABLE, 503)))
    response = client.put("/api/settings", json={"llm_api_key": REPLACEMENT, "llm_model": "new"})
    assert response.status_code == 503
    assert KEY not in response.text and REPLACEMENT not in response.text
    assert client.get("/api/settings").json() == before
    assert client.app.state.store.get_settings(mask_key=False)["llm_api_key"] == KEY
    assert_no_plaintext(client.app.state.store.db, KEY)


def test_database_failure_after_secure_save_keeps_old_reference(store, secret_store):
    store.save_settings({"llm_api_key": KEY})
    before = store.get_settings()
    with store.db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER reject_settings BEFORE UPDATE ON user_settings
            BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.save_settings({"llm_api_key": REPLACEMENT})
    assert store.get_settings() == before
    assert list(secret_store.values.values()) == [KEY]


def test_masked_settings_do_not_unlock_vault_but_model_calls_must(
    client, secret_store, monkeypatch
):
    client.put("/api/settings", json={"llm_api_key": KEY})
    monkeypatch.setattr(secret_store, "read", Mock(side_effect=UserError(UNAVAILABLE, 503)))
    assert client.get("/api/settings").status_code == 200
    response = client.post(
        "/api/settings/test-llm",
        json={"llm_base_url": "https://example.com/v1", "llm_model": "mock"},
    )
    assert response.status_code == 503 and KEY not in response.text
    assert client.get("/experiences").status_code == 200


def test_startup_migrates_old_database_without_exposing_credential(store):
    legacy_settings(store.db.path)
    with TestClient(create_app(store.db.path)) as client:
        response = client.get("/api/settings")
        assert response.status_code == 200 and KEY not in response.text
        assert "llm_key_ref" not in response.text
        assert client.app.state.store.get_settings(mask_key=False)["llm_api_key"] == KEY
    assert_no_plaintext(store.db, KEY)


def test_system_adapter_never_echoes_backend_errors_or_accepts_unverified_write():
    vault = SystemSecretStore()
    backend = Mock()
    vault._native = backend
    backend.get_password.return_value = KEY
    reference = vault.store(KEY)
    assert vault.read(reference) == KEY
    backend.set_password.assert_called_once_with(SERVICE, "llm-api-key:" + reference, KEY)
    backend.get_password.side_effect = RuntimeError(KEY)
    with pytest.raises(UserError) as error:
        vault.read(reference)
    assert KEY not in str(error.value)
    backend.get_password.side_effect = None
    backend.get_password.return_value = "different"
    with pytest.raises(UserError, match="系统安全存储"):
        vault.store(REPLACEMENT)
    assert backend.delete_password.called
    with pytest.raises(UserError, match="引用无效"):
        vault.read("../../other-service")


def test_only_native_backend_is_selected_and_missing_backend_fails_closed(monkeypatch):
    monkeypatch.setattr("app.credentials.sys.platform", "darwin")
    backend = Mock(priority=5)
    module = Mock(Keyring=Mock(return_value=backend))
    imported = Mock(return_value=module)
    monkeypatch.setattr("app.credentials.importlib.import_module", imported)
    assert SystemSecretStore()._backend() is backend
    imported.assert_called_once_with("keyring.backends.macOS")
    assert backend.keychain is None
    imported.side_effect = ImportError(KEY)
    with pytest.raises(UserError) as error:
        SystemSecretStore().store(KEY)
    assert KEY not in str(error.value)
