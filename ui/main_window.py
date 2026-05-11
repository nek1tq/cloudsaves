"""Главное окно приложения."""

import os
import uuid
import threading
import logging
from PySide6 import QtWidgets, QtCore

from core.config import load_config, save_config, LOG_FILE, STORAGE_DIR
from core.cloud import YandexDAV
from core.sync import SyncEngine
from core.autostart import is_autostart_enabled, toggle_autostart
from .game_card import GameCard

logger = logging.getLogger("CloudSaves")

_CLOSE_UPLOAD_TIMEOUT = 5.0  # сек на upload профиля при закрытии


class ProfileSyncManager:
    """Менеджер синхронизации профиля пользователя с облаком."""

    def __init__(self, dav, cfg):
        self.dav = dav
        self.cfg = cfg

    def upload_profile(self):
        """Загружает профиль в облако (без токена)."""
        try:
            profile_data = {
                "profiles": self.cfg.get("profiles", []),
                "auto_sync_interval": self.cfg.get("auto_sync_interval", 30),
                "keep_versions": self.cfg.get("keep_versions", 5),
                "version": "1.0"
            }
            success = self.dav.upload_json(profile_data, "/Apps/CloudSaves/profile.json")
            if success:
                logger.info("Профиль загружен в облако")
            return success
        except Exception as e:
            logger.error(f"Ошибка загрузки профиля: {e}")
            return False

    def download_profile(self):
        """Скачивает профиль из облака и объединяет с локальным.

        Возвращает merged-словарь профилей (для применения в UI-потоке),
        либо None при ошибке/отсутствии облачного профиля.
        """
        try:
            profile_data = self.dav.download_json("/Apps/CloudSaves/profile.json")
            if not profile_data:
                return None

            local_by_id = {p["id"]: p for p in self.cfg.get("profiles", [])}
            merged = []

            for cp in profile_data.get("profiles", []):
                pid = cp["id"]
                if pid in local_by_id:
                    lp = local_by_id[pid]
                    merged_profile = cp.copy()
                    merged_profile["playtime"] = max(
                        lp.get("playtime", 0), cp.get("playtime", 0)
                    )
                    merged.append(merged_profile)
                else:
                    merged.append(cp)

            return {
                "profiles": merged,
                "auto_sync_interval": profile_data.get("auto_sync_interval", 30),
                "keep_versions": profile_data.get("keep_versions", 5),
            }

        except Exception as e:
            logger.error(f"Ошибка скачивания профиля: {e}")
            return None


class ModernWindow(QtWidgets.QMainWindow):
    """Главное окно приложения."""

    token_validated = QtCore.Signal(bool)
    profile_downloaded = QtCore.Signal(object)  # dict | None

    def __init__(self):
        super().__init__()
        self.setWindowTitle("CloudSaves — Manager v9.1")
        self.resize(1050, 650)

        logger.info("=" * 50)
        logger.info("CloudSaves запущен")

        self.cfg = load_config()
        self.dav = YandexDAV(self.cfg["token"])
        self.engines = {}
        self.cards = {}  # pid -> GameCard (для инкрементного refresh)
        self.profile_sync = ProfileSyncManager(self.dav, self.cfg)
        self.auto_sync_timer = None

        self.token_validated.connect(self._on_token_validated)
        self.profile_downloaded.connect(self._on_profile_downloaded_signal)
        self._init_ui()
        self._check_token_and_sync_profile()

    # --- Helpers --------------------------------------------------------

    def _run_async(self, fn, on_done=None):
        """Запускает fn в daemon-потоке; вызывает on_done(result) в UI-потоке."""
        def _worker():
            try:
                result = fn()
            except Exception as e:
                logger.error(f"Ошибка в фоновом потоке: {e}", exc_info=True)
                result = None
            if on_done is not None:
                QtCore.QTimer.singleShot(0, lambda: on_done(result))

        threading.Thread(target=_worker, daemon=True).start()

    def _save_and_sync(self):
        """Сохраняет конфиг, синхронизирует профиль в фоне, обновляет UI."""
        save_config(self.cfg)
        if self.cfg.get("sync_profile_to_cloud", True) and self.dav.is_valid:
            self._run_async(self.profile_sync.upload_profile)
        self._refresh()

    # --- UI init --------------------------------------------------------

    def _init_ui(self):
        central_widget = QtWidgets.QWidget()
        self.setCentralWidget(central_widget)

        layout = QtWidgets.QHBoxLayout(central_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._create_sidebar())

        self.stack = QtWidgets.QStackedWidget()
        layout.addWidget(self.stack)

        self.page_active = self._create_page("ТЕКУЩИЕ ИГРЫ")
        self.page_archive = self._create_page("АРХИВ СЕЙВОВ")
        self.page_settings = self._create_settings_page()

        self.stack.addWidget(self.page_active)
        self.stack.addWidget(self.page_archive)
        self.stack.addWidget(self.page_settings)

        self._refresh()

    def _create_sidebar(self):
        sidebar = QtWidgets.QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar_layout = QtWidgets.QVBoxLayout(sidebar)

        self.btn_active = QtWidgets.QPushButton("🚀 ИГРАЮ СЕЙЧАС")
        self.btn_active.setCheckable(True)
        self.btn_active.setChecked(True)

        self.btn_archive = QtWidgets.QPushButton("📦 МОЙ АРХИВ")
        self.btn_archive.setCheckable(True)

        self.btn_settings = QtWidgets.QPushButton("⚙️ НАСТРОЙКИ")
        self.btn_settings.setCheckable(True)

        btn_group = QtWidgets.QButtonGroup(self)
        for btn in (self.btn_active, self.btn_archive, self.btn_settings):
            btn_group.addButton(btn)
            sidebar_layout.addWidget(btn)
        btn_group.buttonClicked.connect(self._on_sidebar_button_clicked)

        sidebar_layout.addStretch()
        return sidebar

    def _on_sidebar_button_clicked(self, button):
        index = {
            self.btn_active: 0,
            self.btn_archive: 1,
            self.btn_settings: 2,
        }.get(button, 0)
        self.stack.setCurrentIndex(index)

    # --- Token & startup sync ------------------------------------------

    def _check_token_and_sync_profile(self):
        if not self.cfg["token"]:
            QtWidgets.QMessageBox.information(
                self, "Добро пожаловать",
                "Пожалуйста, введите Yandex OAuth токен в настройках.\n\n"
                "После ввода токена ваш профиль будет синхронизирован с облаком."
            )
            self.btn_settings.setChecked(True)
            self.stack.setCurrentIndex(2)
            return

        def _check():
            is_valid = self.dav.validate_token()
            if not is_valid:
                QtCore.QTimer.singleShot(0, self._show_invalid_token_warning)
                return None

            if self.cfg.get("sync_profile_to_cloud", True):
                merged = self.profile_sync.download_profile()
                if merged is not None:
                    self.profile_downloaded.emit(merged)

            QtCore.QTimer.singleShot(0, self._start_auto_sync)
            return None

        self._run_async(_check)

    def _on_profile_downloaded_signal(self, merged):
        """Применяет скачанный профиль в UI-потоке (без гонок)."""
        if not merged:
            return
        self.cfg["profiles"] = merged["profiles"]
        self.cfg["auto_sync_interval"] = merged["auto_sync_interval"]
        self.cfg["keep_versions"] = merged["keep_versions"]
        save_config(self.cfg)
        self._refresh()
        QtWidgets.QMessageBox.information(
            self, "Профиль синхронизирован",
            f"Ваш профиль успешно загружен из облака!\n\n"
            f"Игр в библиотеке: {len(self.cfg.get('profiles', []))}"
        )

    def _show_invalid_token_warning(self):
        result = QtWidgets.QMessageBox.warning(
            self, "Ошибка токена",
            "Токен Yandex недействителен или истёк.\n\nПерейти в настройки?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if result == QtWidgets.QMessageBox.Yes:
            self.btn_settings.setChecked(True)
            self.stack.setCurrentIndex(2)

    def _save_and_validate_token(self):
        new_token = self.token_edit.text().strip()
        if not new_token:
            QtWidgets.QMessageBox.warning(self, "Ошибка", "Токен не может быть пустым")
            return

        self.cfg["token"] = new_token
        self.dav.token = new_token
        # Сбросим кэш созданных директорий — токен поменялся
        self.dav._ensured_dirs.clear()

        try:
            save_config(self.cfg)
        except Exception as e:
            logger.error(f"Ошибка сохранения: {e}")
            QtWidgets.QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить:\n{e}")
            return

        progress = QtWidgets.QProgressDialog("Проверка токена...", None, 0, 0, self)
        progress.setWindowModality(QtCore.Qt.WindowModal)
        progress.show()

        def _validate():
            is_valid = self.dav.validate_token()
            QtCore.QTimer.singleShot(0, progress.close)
            self.token_validated.emit(is_valid)
            if is_valid and self.cfg.get("sync_profile_to_cloud", True):
                merged = self.profile_sync.download_profile()
                if merged is not None:
                    self.profile_downloaded.emit(merged)

        self._run_async(_validate)

    def _on_token_validated(self, is_valid):
        if is_valid:
            QtWidgets.QMessageBox.information(self, "Успешно", "Токен сохранён и проверен!")
            logger.info("Токен валиден")
            self._start_auto_sync()
        else:
            QtWidgets.QMessageBox.critical(self, "Ошибка", "Токен недействителен")
            logger.error("Токен невалиден")

    # --- Auto-sync ------------------------------------------------------

    def _start_auto_sync(self):
        interval = self.cfg.get("auto_sync_interval", 30)
        if self.auto_sync_timer:
            self.auto_sync_timer.stop()
            self.auto_sync_timer = None
        if interval <= 0:
            return
        self.auto_sync_timer = QtCore.QTimer(self)
        self.auto_sync_timer.timeout.connect(self._auto_sync_profile)
        self.auto_sync_timer.start(interval * 60 * 1000)
        logger.info(f"Автосинхронизация: каждые {interval} мин")

    def _auto_sync_profile(self):
        if self.cfg.get("sync_profile_to_cloud", True) and self.dav.is_valid:
            self._run_async(self.profile_sync.upload_profile)

    # --- Settings page --------------------------------------------------

    def _create_settings_page(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(40, 40, 40, 40)

        token_label = QtWidgets.QLabel("Yandex OAuth Token:")
        token_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(token_label)

        self.token_edit = QtWidgets.QLineEdit(self.cfg["token"])
        self.token_edit.setEchoMode(QtWidgets.QLineEdit.Password)
        layout.addWidget(self.token_edit)

        show_token_cb = QtWidgets.QCheckBox("Показать токен")
        show_token_cb.stateChanged.connect(
            lambda s: self.token_edit.setEchoMode(
                QtWidgets.QLineEdit.Normal if s else QtWidgets.QLineEdit.Password
            )
        )
        layout.addWidget(show_token_cb)

        btn_layout = QtWidgets.QHBoxLayout()
        btn_save = QtWidgets.QPushButton("СОХРАНИТЬ И ПРОВЕРИТЬ")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_and_validate_token)
        btn_help = QtWidgets.QPushButton("Как получить токен?")
        btn_help.setObjectName("SecondaryBtn")
        btn_help.clicked.connect(self._show_token_help)
        btn_layout.addWidget(btn_save)
        btn_layout.addWidget(btn_help)
        layout.addLayout(btn_layout)

        layout.addWidget(QtWidgets.QLabel(""))

        sync_group = QtWidgets.QGroupBox("Синхронизация профиля")
        sync_layout = QtWidgets.QVBoxLayout()
        self.sync_profile_checkbox = QtWidgets.QCheckBox("Синхронизировать профиль с облаком")
        self.sync_profile_checkbox.setChecked(self.cfg.get("sync_profile_to_cloud", True))
        sync_layout.addWidget(self.sync_profile_checkbox)
        sync_help = QtWidgets.QLabel(
            "При включении, ваш список игр будет сохранён в облаке\n"
            "и доступен на других компьютерах."
        )
        sync_help.setStyleSheet("color: #8f98a0; font-size: 11px;")
        sync_layout.addWidget(sync_help)
        sync_btn_layout = QtWidgets.QHBoxLayout()
        btn_up = QtWidgets.QPushButton("Загрузить профиль в облако")
        btn_up.setObjectName("SecondaryBtn")
        btn_up.clicked.connect(self._upload_profile_manually)
        btn_dn = QtWidgets.QPushButton("Скачать профиль из облака")
        btn_dn.setObjectName("SecondaryBtn")
        btn_dn.clicked.connect(self._download_profile_manually)
        sync_btn_layout.addWidget(btn_up)
        sync_btn_layout.addWidget(btn_dn)
        sync_layout.addLayout(sync_btn_layout)
        sync_group.setLayout(sync_layout)
        layout.addWidget(sync_group)

        ver_group = QtWidgets.QGroupBox("Версии сохранений")
        ver_layout = QtWidgets.QFormLayout()
        self.keep_versions_spin = QtWidgets.QSpinBox()
        self.keep_versions_spin.setRange(1, 20)
        self.keep_versions_spin.setValue(self.cfg.get("keep_versions", 5))
        ver_layout.addRow("Хранить версий:", self.keep_versions_spin)
        ver_group.setLayout(ver_layout)
        layout.addWidget(ver_group)

        auto_group = QtWidgets.QGroupBox("Автосинхронизация")
        auto_layout = QtWidgets.QFormLayout()
        self.auto_sync_spin = QtWidgets.QSpinBox()
        self.auto_sync_spin.setRange(0, 1440)
        self.auto_sync_spin.setValue(self.cfg.get("auto_sync_interval", 30))
        self.auto_sync_spin.setSuffix(" мин")
        self.auto_sync_spin.setSpecialValueText("Выключено")
        auto_layout.addRow("Интервал:", self.auto_sync_spin)
        auto_group.setLayout(auto_layout)
        layout.addWidget(auto_group)

        autostart_group = QtWidgets.QGroupBox("Автозапуск")
        autostart_layout = QtWidgets.QVBoxLayout()
        self.autostart_checkbox = QtWidgets.QCheckBox("Запускать CloudSaves при старте Windows")
        self.autostart_checkbox.setChecked(is_autostart_enabled())
        self.minimize_to_tray_checkbox = QtWidgets.QCheckBox("Сворачивать в трей при автозапуске")
        self.minimize_to_tray_checkbox.setChecked(True)
        autostart_help = QtWidgets.QLabel(
            "Программа будет автоматически запускаться при входе в Windows"
        )
        autostart_help.setStyleSheet("color: #8f98a0; font-size: 11px;")
        autostart_layout.addWidget(self.autostart_checkbox)
        autostart_layout.addWidget(self.minimize_to_tray_checkbox)
        autostart_layout.addWidget(autostart_help)
        autostart_group.setLayout(autostart_layout)
        layout.addWidget(autostart_group)

        btn_save_settings = QtWidgets.QPushButton("СОХРАНИТЬ НАСТРОЙКИ")
        btn_save_settings.setObjectName("PrimaryBtn")
        btn_save_settings.clicked.connect(self._save_settings)
        layout.addWidget(btn_save_settings)

        info_label = QtWidgets.QLabel(f"Логи: {LOG_FILE}\nДанные: {STORAGE_DIR}")
        info_label.setStyleSheet("color: #8f98a0; margin-top: 20px; font-size: 10px;")
        layout.addWidget(info_label)

        layout.addStretch()
        return page

    def _save_settings(self):
        self.cfg["sync_profile_to_cloud"] = self.sync_profile_checkbox.isChecked()
        self.cfg["keep_versions"] = self.keep_versions_spin.value()
        self.cfg["auto_sync_interval"] = self.auto_sync_spin.value()
        save_config(self.cfg)

        success = toggle_autostart(
            self.autostart_checkbox.isChecked(),
            self.minimize_to_tray_checkbox.isChecked()
        )
        if not success and self.autostart_checkbox.isChecked():
            QtWidgets.QMessageBox.warning(
                self, "Ошибка",
                "Не удалось настроить автозапуск.\nПроверьте права администратора."
            )

        self._start_auto_sync()
        QtWidgets.QMessageBox.information(self, "Успешно", "Настройки сохранены!")

    def _show_token_help(self):
        QtWidgets.QMessageBox.information(
            self, "Как получить токен",
            "1. Перейдите на https://oauth.yandex.ru/\n"
            "2. Нажмите 'Зарегистрировать приложение'\n"
            "3. Выберите тип 'Веб-сервисы'\n"
            "4. Укажите права: 'Яндекс.Диск (WebDAV)'\n"
            "5. Скопируйте токен и вставьте в поле"
        )

    # --- Profile sync (manual) ------------------------------------------

    def _upload_profile_manually(self):
        if not self.dav.is_valid:
            QtWidgets.QMessageBox.warning(self, "Ошибка", "Токен не проверен")
            return

        def _on_done(success):
            msg = "Профиль загружен в облако!" if success else "Ошибка загрузки профиля"
            QtWidgets.QMessageBox.information(self, "Результат", msg)

        self._run_async(self.profile_sync.upload_profile, on_done=_on_done)

    def _download_profile_manually(self):
        if not self.dav.is_valid:
            QtWidgets.QMessageBox.warning(self, "Ошибка", "Токен не проверен")
            return

        result = QtWidgets.QMessageBox.question(
            self, "Подтверждение",
            "Загрузить профиль из облака?\n\nВаш текущий список игр будет заменён.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if result == QtWidgets.QMessageBox.Yes:
            self._run_async(self.profile_sync.download_profile,
                            on_done=self._on_profile_downloaded_signal)

    # --- Game list pages ------------------------------------------------

    def _create_page(self, title):
        page = QtWidgets.QWidget()
        page_layout = QtWidgets.QVBoxLayout(page)

        header = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel(title)
        lbl.setStyleSheet("font-size: 18px; font-weight: bold;")
        header.addWidget(lbl)
        header.addStretch()

        btn_add = QtWidgets.QPushButton("+ ДОБАВИТЬ")
        btn_add.setObjectName("PrimaryBtn")
        btn_add.clicked.connect(self._add_dialog)
        header.addWidget(btn_add)
        page_layout.addLayout(header)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.setAlignment(QtCore.Qt.AlignTop)
        scroll.setWidget(content)
        page_layout.addWidget(scroll)

        page.lay = content_layout
        return page

    def _save_config_callback(self):
        save_config(self.cfg)

    def _refresh(self):
        """Инкрементальный refresh: добавляет/удаляет/перемещает карточки.

        Старая версия пересоздавала все карточки целиком → утечка QTimer'ов.
        Теперь переиспользуем существующие GameCard.
        """
        logger.info("Обновление UI")
        current_pids = {p["id"] for p in self.cfg["profiles"]}

        # Удаляем карточки которых нет в конфиге
        for pid in list(self.cards.keys()):
            if pid not in current_pids:
                card = self.cards.pop(pid)
                card.cleanup()
                card.setParent(None)
                card.deleteLater()
                # Также очищаем engine
                if pid in self.engines:
                    eng = self.engines.pop(pid)
                    eng.deleteLater()

        # Сначала вытаскиваем все карточки из layout (не удаляя)
        for page in (self.page_active, self.page_archive):
            while page.lay.count():
                item = page.lay.takeAt(0)
                w = item.widget()
                if w:
                    w.setParent(None)  # отсоединить, но не удалить

        # Добавляем/обновляем карточки
        for profile in self.cfg["profiles"]:
            pid = profile["id"]
            if pid not in self.engines:
                self.engines[pid] = SyncEngine(self.dav, profile, self._save_config_callback)
            else:
                self.engines[pid].prof = profile

            if pid not in self.cards:
                self.cards[pid] = GameCard(profile, self.engines[pid], self)
            else:
                self.cards[pid].update_profile(profile)

            target = self.page_archive if profile.get("is_archive") else self.page_active
            target.lay.addWidget(self.cards[pid])

    # --- Game CRUD ------------------------------------------------------

    def _add_dialog(self):
        try:
            name, ok = QtWidgets.QInputDialog.getText(self, "Новая игра", "Название:")
            if not (ok and name and name.strip()):
                return
            name = name.strip()

            saves_dir = QtWidgets.QFileDialog.getExistingDirectory(self, "Папка сейвов")
            if not saves_dir:
                return
            if not os.path.isdir(saves_dir):
                QtWidgets.QMessageBox.warning(self, "Ошибка", "Папка сейвов не существует")
                return

            exe_path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "EXE файл", "", "Executable Files (*.exe);;All Files (*)"
            )
            if not exe_path:
                return
            if not os.path.isfile(exe_path):
                QtWidgets.QMessageBox.warning(self, "Ошибка", "EXE файл не существует")
                return

            torrent_path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Торрент (необязательно)", "", "Torrent Files (*.torrent)"
            )

            self.cfg["profiles"].append({
                "id": uuid.uuid4().hex,
                "title": name,
                "local_dir": saves_dir,
                "exe_path": exe_path,
                "torrent_local": torrent_path or "",
                "img_url": "",
                "playtime": 0,
                "is_archive": False,
            })
            self._save_and_sync()
            logger.info(f"Добавлена игра: {name}")

        except Exception as e:
            logger.error(f"Ошибка добавления игры: {e}", exc_info=True)
            QtWidgets.QMessageBox.critical(self, "Ошибка", f"Не удалось добавить игру:\n{e}")

    def _edit_game(self, profile):
        try:
            name, ok = QtWidgets.QInputDialog.getText(
                self, "Редактировать", "Название:", text=profile["title"]
            )
            if ok and name and name.strip():
                profile["title"] = name.strip()

            saves_dir = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Папка сейвов", dir=profile["local_dir"]
            )
            if saves_dir:
                if not os.path.isdir(saves_dir):
                    QtWidgets.QMessageBox.warning(self, "Ошибка", "Папка не существует")
                else:
                    profile["local_dir"] = saves_dir

            exe_path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "EXE файл",
                dir=os.path.dirname(profile.get("exe_path", "") or ""),
                filter="Executable Files (*.exe);;All Files (*)"
            )
            if exe_path:
                if not os.path.isfile(exe_path):
                    QtWidgets.QMessageBox.warning(self, "Ошибка", "EXE не существует")
                else:
                    profile["exe_path"] = exe_path

            self._save_and_sync()
            logger.info(f"Игра отредактирована: {profile['title']}")

        except Exception as e:
            logger.error(f"Ошибка редактирования: {e}", exc_info=True)
            QtWidgets.QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить:\n{e}")

    def _delete_game(self, profile):
        result = QtWidgets.QMessageBox.question(
            self, "Подтверждение",
            f"Удалить '{profile['title']}' из списка?\n\n"
            "Сохранения на диске и в облаке не будут удалены.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if result != QtWidgets.QMessageBox.Yes:
            return

        try:
            self.cfg["profiles"] = [
                p for p in self.cfg["profiles"] if p["id"] != profile["id"]
            ]
            self._save_and_sync()
            logger.info(f"Игра удалена: {profile['title']}")
        except Exception as e:
            logger.error(f"Ошибка удаления: {e}", exc_info=True)
            QtWidgets.QMessageBox.critical(self, "Ошибка", f"Не удалось удалить:\n{e}")

    # --- Close ----------------------------------------------------------

    def closeEvent(self, event):
        """Синхронно ждёт загрузку профиля при выходе (с таймаутом)."""
        if self.cfg.get("sync_profile_to_cloud", True) and self.dav.is_valid:
            done = threading.Event()

            def _upload():
                try:
                    self.profile_sync.upload_profile()
                finally:
                    done.set()

            threading.Thread(target=_upload, daemon=True).start()
            if not done.wait(timeout=_CLOSE_UPLOAD_TIMEOUT):
                logger.warning("Upload профиля при выходе не завершился вовремя")

        # Останавливаем таймеры карточек
        for card in self.cards.values():
            card.cleanup()
        if self.auto_sync_timer:
            self.auto_sync_timer.stop()

        event.accept()
