"""Тесты модуля конфигурации и шифрования"""

import json
import pathlib
import pytest
from unittest.mock import patch, MagicMock


# ---------------------------------------------------------------------------
# Вспомогательные фикстуры
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    """Перенаправляем все пути конфига во временную директорию"""
    import core.config as cfg_module

    storage = tmp_path / "storage"
    storage.mkdir()
    cache = storage / "img_cache"
    cache.mkdir()

    monkeypatch.setattr(cfg_module, "STORAGE_DIR", storage)
    monkeypatch.setattr(cfg_module, "CACHE_DIR", cache)
    monkeypatch.setattr(cfg_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(cfg_module, "KEY_FILE", storage / ".key")
    monkeypatch.setattr(cfg_module, "LOG_FILE", storage / "app.log")

    yield


# ---------------------------------------------------------------------------
# get_or_create_key
# ---------------------------------------------------------------------------

class TestGetOrCreateKey:
    def test_creates_key_file_on_first_call(self, tmp_path):
        from core.config import get_or_create_key, KEY_FILE
        assert not KEY_FILE.exists()
        key = get_or_create_key()
        assert KEY_FILE.exists()
        assert len(key) > 0

    def test_returns_same_key_on_second_call(self):
        from core.config import get_or_create_key
        key1 = get_or_create_key()
        key2 = get_or_create_key()
        assert key1 == key2


# ---------------------------------------------------------------------------
# encrypt / decrypt
# ---------------------------------------------------------------------------

class TestEncryptDecrypt:
    def test_encrypt_returns_non_empty_string(self):
        from core.config import encrypt_token
        result = encrypt_token("mytoken123")
        assert result
        assert result != "mytoken123"

    def test_decrypt_restores_original(self):
        from core.config import encrypt_token, decrypt_token
        token = "super_secret_token"
        encrypted = encrypt_token(token)
        assert decrypt_token(encrypted) == token

    def test_encrypt_empty_returns_empty(self):
        from core.config import encrypt_token
        assert encrypt_token("") == ""
        assert encrypt_token(None) == ""

    def test_decrypt_empty_returns_empty(self):
        from core.config import decrypt_token
        assert decrypt_token("") == ""
        assert decrypt_token(None) == ""

    def test_decrypt_garbage_returns_empty_not_plaintext(self):
        """Повреждённый токен должен вернуть "", а не сам токен"""
        from core.config import decrypt_token
        result = decrypt_token("not_a_valid_fernet_token")
        assert result == ""

    def test_decrypt_does_not_leak_encrypted_bytes(self):
        """decrypt не должен возвращать входную строку как plaintext"""
        from core.config import decrypt_token
        garbage = "AAAAAAAAAAAAAAAA"
        result = decrypt_token(garbage)
        assert result != garbage


# ---------------------------------------------------------------------------
# load_config / save_config
# ---------------------------------------------------------------------------

class TestLoadSaveConfig:
    def test_load_returns_defaults_when_no_file(self):
        from core.config import load_config
        cfg = load_config()
        assert cfg["token"] == ""
        assert cfg["profiles"] == []
        assert cfg["auto_sync_interval"] == 30
        assert cfg["keep_versions"] == 5
        assert cfg["sync_profile_to_cloud"] is True

    def test_save_and_load_roundtrip(self):
        from core.config import save_config, load_config
        original = {
            "token": "test_token",
            "profiles": [{"id": "abc", "title": "Game"}],
            "auto_sync_interval": 15,
            "keep_versions": 3,
            "sync_profile_to_cloud": False,
        }
        save_config(original)
        loaded = load_config()

        assert loaded["token"] == "test_token"
        assert loaded["auto_sync_interval"] == 15
        assert loaded["keep_versions"] == 3
        assert loaded["sync_profile_to_cloud"] is False
        assert len(loaded["profiles"]) == 1

    def test_token_is_encrypted_on_disk(self, tmp_path):
        from core.config import save_config, load_config, CONFIG_PATH
        cfg = {
            "token": "plaintext_token",
            "profiles": [],
            "auto_sync_interval": 30,
            "keep_versions": 5,
            "sync_profile_to_cloud": True,
        }
        save_config(cfg)

        raw = json.loads(CONFIG_PATH.read_text("utf-8"))
        assert raw["token"] != "plaintext_token", "Токен должен быть зашифрован на диске"

    def test_load_adds_missing_defaults(self, tmp_path):
        from core.config import load_config, CONFIG_PATH, encrypt_token
        minimal = {"token": encrypt_token("t")}
        CONFIG_PATH.write_text(json.dumps(minimal), "utf-8")

        cfg = load_config()
        assert "profiles" in cfg
        assert "auto_sync_interval" in cfg
        assert "keep_versions" in cfg
