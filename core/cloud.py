"""Клиент для работы с облачным хранилищем Yandex.Диск (WebDAV)"""

import os
import logging
import tempfile
import requests
import json

logger = logging.getLogger("CloudSaves")

_CHUNK_SIZE = 1024 * 1024  # 1 MB
_UPLOAD_TIMEOUT = 600
_DEFAULT_TIMEOUT = 10
_WEBDAV_URL = "https://webdav.yandex.ru"


class _StreamingFileReader:
    """Обёртка над файлом для requests.put(data=...) с callback прогресса.

    Позволяет загружать большие файлы без чтения в RAM целиком.
    requests при data=file-like вызывает .read() чанками.
    """

    def __init__(self, file_obj, total_size, progress_callback=None):
        self._file = file_obj
        self._total = total_size
        self._uploaded = 0
        self._cb = progress_callback

    def read(self, size=-1):
        chunk = self._file.read(size if size and size > 0 else _CHUNK_SIZE)
        if chunk:
            self._uploaded += len(chunk)
            if self._cb and self._total > 0:
                self._cb(int(self._uploaded * 100 / self._total))
        return chunk

    def __len__(self):
        return self._total


class YandexDAV:
    """Клиент Yandex WebDAV API."""

    def __init__(self, token):
        self.token = token
        self.is_valid = False
        self._ensured_dirs = set()

    def _h(self, extra=None):
        """Заголовки с авторизацией."""
        headers = {"Authorization": f"OAuth {self.token}"}
        if extra:
            headers.update(extra)
        return headers

    def validate_token(self):
        """Проверяет валидность токена через PROPFIND."""
        if not self.token:
            logger.warning("Токен пустой")
            self.is_valid = False
            return False

        try:
            response = requests.request(
                "PROPFIND",
                f"{_WEBDAV_URL}/",
                headers=self._h({"Depth": "0"}),
                timeout=5
            )

            if response.status_code == 207:
                logger.info("Токен валиден")
                self.is_valid = True
                return True
            elif response.status_code == 401:
                logger.error("Токен невалиден (401 Unauthorized)")
            else:
                logger.warning(f"Неожиданный статус токена: {response.status_code}")

            self.is_valid = False
            return False

        except requests.exceptions.RequestException as e:
            logger.error(f"Ошибка при проверке токена: {e}")
            self.is_valid = False
            return False

    def _ensure_dirs(self, remote):
        """Создаёт все родительские директории для remote-пути.

        Кэширует уже созданные пути, чтобы не повторять MKCOL.
        Игнорирует 405 (Method Not Allowed) — папка уже есть.
        """
        dirs = [d for d in remote.split('/')[:-1] if d]
        curr = ""
        for d in dirs:
            curr += f"/{d}"
            if curr in self._ensured_dirs:
                continue
            try:
                response = requests.request(
                    "MKCOL",
                    f"{_WEBDAV_URL}{curr}",
                    headers=self._h(),
                    timeout=_DEFAULT_TIMEOUT
                )
                # 201 Created, 405 Method Not Allowed (уже есть), 409 Conflict (родитель не создан — продолжим)
                if response.status_code in (201, 405):
                    self._ensured_dirs.add(curr)
                elif response.status_code == 401:
                    logger.error(f"MKCOL {curr}: 401 Unauthorized")
                    raise PermissionError("Yandex token unauthorized")
                else:
                    logger.debug(f"MKCOL {curr}: HTTP {response.status_code}")
            except requests.exceptions.RequestException as e:
                logger.debug(f"MKCOL {curr}: {e}")

    def upload(self, local, remote, progress_callback=None):
        """Загружает файл в облако потоково (без чтения в RAM)."""
        self._ensure_dirs(remote)

        file_size = os.path.getsize(local)
        logger.info(f"Загрузка: {local} -> {remote} ({file_size} байт)")

        try:
            with open(local, "rb") as f:
                reader = _StreamingFileReader(f, file_size, progress_callback)
                response = requests.put(
                    f"{_WEBDAV_URL}{remote}",
                    headers=self._h({"Content-Length": str(file_size)}),
                    data=reader,
                    timeout=_UPLOAD_TIMEOUT
                )

            if response.status_code in (201, 204):
                logger.info(f"Загружено: {remote}")
                if progress_callback:
                    progress_callback(100)
                return True

            logger.error(f"Ошибка загрузки {remote}: HTTP {response.status_code}")
            raise requests.HTTPError(
                f"Upload failed: HTTP {response.status_code}",
                response=response
            )

        except requests.HTTPError:
            raise
        except Exception as e:
            logger.error(f"Ошибка при загрузке {local}: {e}")
            raise

    def download(self, remote, local, progress_callback=None):
        """Скачивает файл из облака потоково."""
        try:
            logger.info(f"Скачивание: {remote} -> {local}")
            with requests.get(
                f"{_WEBDAV_URL}{remote}",
                headers=self._h(),
                stream=True,
                timeout=_UPLOAD_TIMEOUT
            ) as response:

                if response.status_code != 200:
                    logger.warning(f"Файл не найден: {remote} (HTTP {response.status_code})")
                    return False

                total_size = int(response.headers.get('content-length', 0))
                downloaded = 0

                with open(local, "wb") as f:
                    for chunk in response.iter_content(chunk_size=_CHUNK_SIZE):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if progress_callback and total_size > 0:
                                progress_callback(int(downloaded * 100 / total_size))

            logger.info(f"Скачано: {local}")
            return True

        except Exception as e:
            logger.error(f"Ошибка при скачивании {remote}: {e}")
            return False

    def delete(self, remote):
        """Удаляет файл из облака."""
        try:
            response = requests.request(
                "DELETE",
                f"{_WEBDAV_URL}{remote}",
                headers=self._h(),
                timeout=_DEFAULT_TIMEOUT
            )
            if response.status_code in (200, 204, 404):
                logger.info(f"Удалён: {remote}")
                return True
            logger.warning(f"Не удалось удалить {remote}: HTTP {response.status_code}")
            return False
        except requests.exceptions.RequestException as e:
            logger.error(f"Ошибка при удалении {remote}: {e}")
            return False

    def upload_json(self, data, remote_path):
        """Загружает JSON в облако."""
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='w', delete=False, suffix='.json', encoding='utf-8'
            ) as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                temp_path = f.name

            self.upload(temp_path, remote_path)
            logger.info(f"JSON загружен: {remote_path}")
            return True

        except Exception as e:
            logger.error(f"Ошибка загрузки JSON: {e}")
            return False
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    def download_json(self, remote_path):
        """Скачивает JSON из облака напрямую в память (без временного файла)."""
        try:
            response = requests.get(
                f"{_WEBDAV_URL}{remote_path}",
                headers=self._h(),
                timeout=_DEFAULT_TIMEOUT
            )
            if response.status_code != 200:
                logger.debug(f"JSON не найден: {remote_path} (HTTP {response.status_code})")
                return None
            return response.json()

        except (requests.exceptions.RequestException, json.JSONDecodeError) as e:
            logger.error(f"Ошибка скачивания JSON {remote_path}: {e}")
            return None
