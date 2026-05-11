"""Движок синхронизации сохранений."""

import os
import time
import zipfile
import shutil
import pathlib
import subprocess
import threading
import logging
from datetime import datetime
from PySide6 import QtCore

from .config import STORAGE_DIR

logger = logging.getLogger("CloudSaves")

_BACKUP_DIRNAME = ".local_backup"
_PLAYTIME_LOCK = threading.Lock()


class SyncEngine(QtCore.QObject):
    """Движок синхронизации с облаком и управлением версиями."""

    progress_changed = QtCore.Signal(int)
    status_changed = QtCore.Signal(str)
    error_occurred = QtCore.Signal(str)

    def __init__(self, dav, prof, save_callback):
        super().__init__()
        self.dav = dav
        self.prof = prof
        self.status = "Готов"
        self.save_callback = save_callback
        self.progress = 0
        self._torrent_uploaded_path = None  # запоминаем, чтобы не перезаливать

    def _update_status(self, status):
        self.status = status
        logger.info(f"[{self.prof['title']}] {status}")
        self.status_changed.emit(status)

    def _update_progress(self, value):
        self.progress = value
        self.progress_changed.emit(value)

    @staticmethod
    def _version_filename(timestamp):
        return f"save_v{timestamp}.zip"

    def archive_and_upload(self, keep_versions=5):
        """Архивирует сохранения и загружает в облако с версионированием."""
        if not self.prof.get("local_dir") or not os.path.isdir(self.prof["local_dir"]):
            self._update_status("Папка сейвов не найдена")
            self.error_occurred.emit(f"Папка сейвов не найдена: {self.prof.get('local_dir')}")
            return

        self._update_status("Сжатие...")
        self._update_progress(0)

        timestamp = int(time.time())
        zip_path = STORAGE_DIR / f"{self.prof['id']}_up.zip"

        try:
            all_files = []
            for root, _, files in os.walk(self.prof["local_dir"]):
                if _BACKUP_DIRNAME in root.split(os.sep):
                    continue
                for file in files:
                    if file.endswith(".zip"):
                        continue
                    file_path = os.path.join(root, file)
                    arc_name = os.path.relpath(file_path, self.prof["local_dir"])
                    all_files.append((file_path, arc_name))

            total_files = len(all_files)
            if total_files == 0:
                self._update_status("Нет файлов для архивации")
                self.error_occurred.emit("Папка сейвов пуста")
                return

            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
                for i, (file_path, arc_name) in enumerate(all_files):
                    try:
                        z.write(file_path, arc_name)
                    except (OSError, PermissionError) as e:
                        logger.warning(f"Пропуск файла {file_path}: {e}")
                        continue
                    self._update_progress(int((i + 1) / total_files * 50))

            self._update_status("Загрузка в облако...")
            self.dav.upload(
                str(zip_path),
                f"/Apps/CloudSaves/{self.prof['id']}/saves.zip",
                progress_callback=lambda p: self._update_progress(50 + int(p / 2))
            )

            # Версия в историю
            self.dav.upload(
                str(zip_path),
                f"/Apps/CloudSaves/{self.prof['id']}/versions/{self._version_filename(timestamp)}"
            )

            version_metadata = {
                "timestamp": timestamp,
                "datetime": datetime.fromtimestamp(timestamp).isoformat(),
                "size": os.path.getsize(zip_path),
                "files_count": total_files
            }
            self._update_versions_list(version_metadata, keep_versions)
            self._maybe_upload_torrent()

            self._update_status(f"Облако: {datetime.now().strftime('%H:%M')}")
            self._update_progress(100)

        except Exception as e:
            error_msg = f"Ошибка загрузки: {e}"
            logger.error(f"[{self.prof['title']}] {error_msg}", exc_info=True)
            self._update_status(f"Ошибка: {str(e)[:20]}")
            self.error_occurred.emit(error_msg)

        finally:
            if zip_path.exists():
                try:
                    zip_path.unlink()
                except OSError as e:
                    logger.warning(f"Не удалось удалить {zip_path}: {e}")

    def _maybe_upload_torrent(self):
        """Загружает торрент только если он не загружался ранее (по mtime)."""
        torrent = self.prof.get("torrent_local")
        if not torrent or not os.path.exists(torrent):
            return
        try:
            mtime = os.path.getmtime(torrent)
            cache_key = f"{torrent}:{mtime}"
            if self._torrent_uploaded_path == cache_key:
                return
            self.dav.upload(
                torrent,
                f"/Apps/CloudSaves/{self.prof['id']}/game.torrent"
            )
            self._torrent_uploaded_path = cache_key
        except Exception as e:
            logger.warning(f"Не удалось загрузить торрент: {e}")

    def _update_versions_list(self, new_version, keep_versions):
        """Обновляет список версий и удаляет старые из облака."""
        try:
            versions_list = self.dav.download_json(
                f"/Apps/CloudSaves/{self.prof['id']}/versions.json"
            ) or []
            versions_list.append(new_version)
            versions_list.sort(key=lambda x: x['timestamp'], reverse=True)

            if len(versions_list) > keep_versions:
                for old_version in versions_list[keep_versions:]:
                    old_filename = self._version_filename(old_version['timestamp'])
                    remote_path = f"/Apps/CloudSaves/{self.prof['id']}/versions/{old_filename}"
                    if self.dav.delete(remote_path):
                        logger.info(f"Удалена старая версия: {old_filename}")
                versions_list = versions_list[:keep_versions]

            self.dav.upload_json(
                versions_list,
                f"/Apps/CloudSaves/{self.prof['id']}/versions.json"
            )
        except Exception as e:
            logger.error(f"Ошибка обновления списка версий: {e}")

    def get_versions_history(self):
        """Получает историю версий из облака."""
        try:
            return self.dav.download_json(
                f"/Apps/CloudSaves/{self.prof['id']}/versions.json"
            ) or []
        except Exception as e:
            logger.error(f"Ошибка получения истории версий: {e}")
            return []

    def download_specific_version(self, timestamp):
        """Скачивает конкретную версию сохранения."""
        self._update_status("Загрузка версии...")
        self._update_progress(0)

        zip_path = STORAGE_DIR / f"{self.prof['id']}_version.zip"

        try:
            success = self.dav.download(
                f"/Apps/CloudSaves/{self.prof['id']}/versions/{self._version_filename(timestamp)}",
                str(zip_path),
                progress_callback=lambda p: self._update_progress(int(p / 2))
            )
            if not success:
                self._update_status("Версия не найдена")
                self.error_occurred.emit("Версия не найдена в облаке")
                return

            self._extract_archive(zip_path)
            self._update_status("Версия восстановлена")
            self._update_progress(100)

        except Exception as e:
            error_msg = f"Ошибка: {e}"
            logger.error(error_msg, exc_info=True)
            self._update_status(f"Ошибка: {str(e)[:20]}")
            self.error_occurred.emit(error_msg)

        finally:
            if zip_path.exists():
                try:
                    zip_path.unlink()
                except OSError:
                    pass

    def _extract_archive(self, zip_path):
        """Бэкапит локальную папку и распаковывает архив."""
        self._update_status("Создание бэкапа...")
        self._backup_local()

        local_dir = self.prof["local_dir"]
        os.makedirs(local_dir, exist_ok=True)

        self._update_status("Распаковка...")
        with zipfile.ZipFile(zip_path, 'r') as z:
            files = z.namelist()
            total = len(files) or 1
            for i, file in enumerate(files):
                z.extract(file, local_dir)
                self._update_progress(50 + int((i + 1) / total * 50))

    def _backup_local(self):
        """Создаёт инкрементный бэкап через переименование (rename вместо копирования)."""
        local_dir = self.prof.get("local_dir")
        if not local_dir or not os.path.exists(local_dir):
            return

        backup_path = pathlib.Path(local_dir).parent / f"{pathlib.Path(local_dir).name}__backup"
        try:
            # Удаляем старый бэкап если есть
            if backup_path.exists():
                shutil.rmtree(backup_path, ignore_errors=True)

            # Быстрое переименование вместо копирования (атомарно на одном томе)
            os.rename(local_dir, backup_path)
            os.makedirs(local_dir, exist_ok=True)
            logger.info(f"Локальный бэкап: {backup_path}")
        except OSError as e:
            # Если rename не сработал (например, разные тома) — fallback на copytree
            logger.warning(f"Rename-бэкап не удался, fallback на копирование: {e}")
            try:
                if backup_path.exists():
                    shutil.rmtree(backup_path, ignore_errors=True)
                shutil.copytree(
                    local_dir, backup_path,
                    ignore=shutil.ignore_patterns(_BACKUP_DIRNAME)
                )
            except Exception as e2:
                logger.error(f"Не удалось создать бэкап: {e2}")

    def download_and_extract(self):
        """Скачивает и распаковывает последнюю версию сохранений из облака."""
        self._update_status("Скачивание...")
        self._update_progress(0)
        zip_path = STORAGE_DIR / f"{self.prof['id']}_down.zip"

        try:
            success = self.dav.download(
                f"/Apps/CloudSaves/{self.prof['id']}/saves.zip",
                str(zip_path),
                progress_callback=lambda p: self._update_progress(int(p / 2))
            )
            if not success:
                self._update_status("Нет файла в облаке")
                self.error_occurred.emit("Сохранения не найдены в облаке")
                return

            self._extract_archive(zip_path)
            self._update_status("Сейвы восстановлены")
            self._update_progress(100)

        except zipfile.BadZipFile as e:
            logger.error(f"Повреждённый архив: {e}")
            self._update_status("Повреждённый архив")
            self.error_occurred.emit("Повреждённый архив в облаке")

        except Exception as e:
            logger.error(f"Ошибка при скачивании: {e}", exc_info=True)
            self._update_status(f"Ошибка: {str(e)[:20]}")
            self.error_occurred.emit(f"Ошибка при скачивании: {e}")

        finally:
            if zip_path.exists():
                try:
                    zip_path.unlink()
                except OSError:
                    pass

    def monitor_game(self):
        """Запускает игру и отслеживает время игры.

        Гарантирует upload сейвов даже при падении игры (try/finally).
        Обновление playtime защищено global lock'ом — нет гонок между играми.
        """
        if not self.prof.get("exe_path") or not os.path.exists(self.prof["exe_path"]):
            error_msg = "EXE файл не найден"
            logger.error(f"{error_msg}: {self.prof.get('exe_path')}")
            self._update_status(error_msg)
            self.error_occurred.emit(error_msg)
            return

        start_time = time.time()
        self._update_status("В игре...")
        self._update_progress(0)
        process = None

        try:
            logger.info(f"Запуск игры: {self.prof['exe_path']}")
            process = subprocess.Popen(
                self.prof["exe_path"],
                cwd=os.path.dirname(self.prof["exe_path"])
            )
            process.wait()
            logger.info(f"Игра завершилась с кодом {process.returncode}")

        except FileNotFoundError:
            error_msg = "EXE файл не найден"
            logger.error(f"Файл не найден: {self.prof['exe_path']}")
            self._update_status(error_msg)
            self.error_occurred.emit(error_msg)
            return

        except Exception as e:
            error_msg = f"Ошибка запуска: {e}"
            logger.error(error_msg, exc_info=True)
            self._update_status(error_msg)
            self.error_occurred.emit(error_msg)
            # Не выходим — всё равно загрузим сейвы

        finally:
            # Обновляем playtime под локом
            elapsed_minutes = int((time.time() - start_time) / 60)
            if elapsed_minutes > 0:
                with _PLAYTIME_LOCK:
                    self.prof["playtime"] = self.prof.get("playtime", 0) + elapsed_minutes
                    try:
                        self.save_callback()
                    except Exception as e:
                        logger.error(f"Ошибка сохранения playtime: {e}")
                logger.info(f"Время игры: {elapsed_minutes} мин.")

            # Загружаем сейвы даже если игра упала
            self._update_status("Синхронизация...")
            try:
                self.archive_and_upload()
            except Exception as e:
                logger.error(f"Ошибка загрузки после игры: {e}")
