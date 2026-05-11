"""Управление конфигурацией и шифрованием токена."""

import json
import os
import getpass
import pathlib
import logging
import base64
import tempfile
import threading
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

logger = logging.getLogger("CloudSaves")

APP_NAME = "CloudSaves"
CONFIG_PATH = pathlib.Path.home() / f".{APP_NAME.lower()}_config.json"
STORAGE_DIR = pathlib.Path.home() / f"Documents/{APP_NAME}_Data"
CACHE_DIR = STORAGE_DIR / "img_cache"
LOG_FILE = STORAGE_DIR / "app.log"
KEY_FILE = STORAGE_DIR / ".key"

STORAGE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Лок для атомарной записи конфига (writer-side serialization).
_config_lock = threading.Lock()


def _get_username():
    """Получает имя пользователя без падения в RDP/сервисных сессиях."""
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USERNAME") or os.environ.get("USER") or "default"


def get_or_create_key():
    """Получить или создать ключ шифрования (привязан к машине)."""
    if KEY_FILE.exists():
        return KEY_FILE.read_bytes()
    machine_id = f"{_get_username()}-{pathlib.Path.home()}".encode()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b'CloudSaves_Salt_v1',
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(machine_id))
    KEY_FILE.write_bytes(key)
    try:
        # На POSIX ограничиваем доступ к ключу. На Windows — no-op.
        os.chmod(KEY_FILE, 0o600)
    except OSError:
        pass
    logger.info("Создан новый ключ шифрования")
    return key


def encrypt_token(token):
    """Шифрует токен."""
    if not token:
        return ""
    try:
        return Fernet(get_or_create_key()).encrypt(token.encode()).decode()
    except Exception as e:
        logger.error(f"Ошибка шифрования токена: {e}")
        return token


def decrypt_token(encrypted_token):
    """Дешифрует токен. При ошибке возвращает пустую строку."""
    if not encrypted_token:
        return ""
    try:
        return Fernet(get_or_create_key()).decrypt(encrypted_token.encode()).decode()
    except (InvalidToken, Exception) as e:
        logger.error(f"Не удалось дешифровать токен: {e}. Токен сброшен.")
        return ""


def load_config():
    """Загружает конфигурацию с дешифрованием токена."""
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text("utf-8"))
            cfg["token"] = decrypt_token(cfg.get("token", ""))
            cfg.setdefault("profiles", [])
            cfg.setdefault("auto_sync_interval", 30)
            cfg.setdefault("keep_versions", 5)
            cfg.setdefault("sync_profile_to_cloud", True)
            logger.info(f"Конфигурация загружена. Профилей: {len(cfg.get('profiles', []))}")
            return cfg
        except json.JSONDecodeError as e:
            logger.error(f"Ошибка парсинга конфига: {e}")
        except Exception as e:
            logger.error(f"Ошибка загрузки конфига: {e}")

    logger.info("Создана новая конфигурация")
    return {
        "token": "",
        "profiles": [],
        "auto_sync_interval": 30,
        "keep_versions": 5,
        "sync_profile_to_cloud": True
    }


def save_config(cfg):
    """Сохраняет конфигурацию атомарно (tmp → fsync → rename).

    Защита от повреждения при падении/выключении питания.
    Сериализация через threading.Lock — защита от одновременной записи.
    """
    with _config_lock:
        cfg_to_save = dict(cfg)
        cfg_to_save["token"] = encrypt_token(cfg.get("token", ""))

        payload = json.dumps(cfg_to_save, ensure_ascii=False, indent=2)
        tmp_dir = CONFIG_PATH.parent
        tmp_fd = None
        tmp_path = None
        try:
            tmp_fd, tmp_path_str = tempfile.mkstemp(
                prefix=".cloudsaves_cfg_", suffix=".tmp", dir=str(tmp_dir)
            )
            tmp_path = pathlib.Path(tmp_path_str)
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                tmp_fd = None
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())

            os.replace(tmp_path, CONFIG_PATH)
            tmp_path = None
            logger.info("Конфигурация сохранена")
        except Exception as e:
            logger.error(f"Ошибка сохранения конфига: {e}")
            raise
        finally:
            if tmp_fd is not None:
                try:
                    os.close(tmp_fd)
                except OSError:
                    pass
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
