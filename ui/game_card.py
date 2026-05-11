"""Карточка игры в интерфейсе."""

import os
import threading
import logging
from datetime import datetime
from PySide6 import QtWidgets, QtCore, QtGui

from core.config import STORAGE_DIR, CACHE_DIR, save_config

logger = logging.getLogger("CloudSaves")


class GameCard(QtWidgets.QWidget):
    """Карточка игры с информацией и кнопками управления."""

    def __init__(self, profile, engine, parent_win):
        super().__init__()
        self.setObjectName("GameCard")
        self.prof = profile
        self.eng = engine
        self.parent_win = parent_win
        self.timer = None
        self._destroyed = False

        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)

        self._init_ui()
        self._connect_signals()

        # Привязываем cleanup к destroyed — гарантированно останавливаем таймер
        self.destroyed.connect(lambda: self.cleanup())

    def cleanup(self):
        """Останавливает таймер и отключает сигналы. Идемпотентна."""
        if self._destroyed:
            return
        self._destroyed = True
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        try:
            self.eng.status_changed.disconnect(self._on_status_changed)
            self.eng.progress_changed.disconnect(self._on_progress_changed)
            self.eng.error_occurred.disconnect(self._on_error)
        except (RuntimeError, TypeError):
            pass

    def update_profile(self, profile):
        """Обновляет данные карточки без пересоздания (для инкр. refresh)."""
        self.prof = profile
        # Обновляем заголовок если изменился
        if hasattr(self, "title_label"):
            self.title_label.setText(profile["title"])
        # Перерисовываем кнопки если изменился is_archive
        self._update_display()

    def _init_ui(self):
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(5)

        top_layout = QtWidgets.QHBoxLayout()

        # Картинка (только из локального кэша)
        self.img_lbl = QtWidgets.QLabel()
        self.img_lbl.setFixedSize(120, 45)
        self.img_lbl.setStyleSheet("background: #101214; border-radius: 2px;")
        top_layout.addWidget(self.img_lbl)

        cache_path = CACHE_DIR / f"{self.prof['id']}.jpg"
        if cache_path.exists():
            try:
                px = QtGui.QPixmap(str(cache_path))
                self.img_lbl.setPixmap(
                    px.scaled(120, 45, QtCore.Qt.KeepAspectRatioByExpanding)
                )
            except Exception as e:
                logger.warning(f"Не удалось загрузить картинку из кэша: {e}")

        vbox = QtWidgets.QVBoxLayout()
        self.title_label = QtWidgets.QLabel(self.prof['title'])
        self.title_label.setObjectName("GameTitle")
        self.status_label = QtWidgets.QLabel()
        vbox.addWidget(self.title_label)
        vbox.addWidget(self.status_label)
        top_layout.addLayout(vbox)
        top_layout.addStretch()

        if not self.prof.get("is_archive"):
            btn_play = QtWidgets.QPushButton("ИГРАТЬ")
            btn_play.setObjectName("PrimaryBtn")
            btn_play.clicked.connect(self._play_clicked)
            top_layout.addWidget(btn_play)

            btn_to_arc = QtWidgets.QPushButton("В АРХИВ")
            btn_to_arc.setObjectName("SecondaryBtn")
            btn_to_arc.clicked.connect(self._toggle_archive)
            top_layout.addWidget(btn_to_arc)
        else:
            btn_restore = QtWidgets.QPushButton("В АКТИВ")
            btn_restore.setObjectName("ArchiveBtn")
            btn_restore.clicked.connect(self._toggle_archive)
            top_layout.addWidget(btn_restore)

        main_layout.addLayout(top_layout)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setVisible(False)
        self.progress_bar.setMaximumHeight(15)
        main_layout.addWidget(self.progress_bar)

        # Таймер парентится к self → удалится автоматически при удалении карточки
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._update_display)
        self.timer.start(1000)
        self._update_display()

    def _connect_signals(self):
        self.eng.status_changed.connect(self._on_status_changed)
        self.eng.progress_changed.connect(self._on_progress_changed)
        self.eng.error_occurred.connect(self._on_error)

    def _play_clicked(self):
        threading.Thread(target=self.eng.monitor_game, daemon=True).start()

    def _update_display(self):
        if self._destroyed:
            return
        playtime = self.prof.get('playtime', 0)
        hours = playtime // 60
        minutes = playtime % 60
        self.status_label.setText(f"Время: {hours}ч {minutes}м | {self.eng.status}")

    def _on_status_changed(self, status):
        self._update_display()

    def _on_progress_changed(self, value):
        if self._destroyed:
            return
        if 0 < value < 100:
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(value)
        elif value >= 100:
            self.progress_bar.setValue(100)
            QtCore.QTimer.singleShot(2000, self._hide_progress)
        else:
            self.progress_bar.setVisible(False)

    def _hide_progress(self):
        if not self._destroyed and self.progress_bar is not None:
            self.progress_bar.setVisible(False)

    def _on_error(self, error_msg):
        if self._destroyed:
            return
        QtWidgets.QMessageBox.warning(self, "Ошибка", f"{self.prof['title']}\n\n{error_msg}")

    def _toggle_archive(self):
        """Переключает между активным и архивным состоянием."""
        for p in self.parent_win.cfg["profiles"]:
            if p["id"] == self.prof["id"]:
                p["playtime"] = self.prof.get("playtime", 0)
                p["is_archive"] = not p.get("is_archive", False)
                self.prof = p
                self.eng.prof = p
                break

        if self.prof.get("is_archive"):
            threading.Thread(target=self.eng.archive_and_upload, daemon=True).start()
        save_config(self.parent_win.cfg)
        self.parent_win._refresh()

    def _show_menu(self, pos):
        menu = QtWidgets.QMenu(self)
        a_edit = menu.addAction("✎ Изменить...")
        a_down = menu.addAction("↓ Скачать (Последние)")
        a_versions = menu.addAction("⏱ История версий...")
        a_torr = menu.addAction("🧲 Скачать (Торрент)")
        menu.addSeparator()
        a_del = menu.addAction("✕ Удалить")

        action = menu.exec(self.mapToGlobal(pos))

        if action == a_edit:
            self.parent_win._edit_game(self.prof)
        elif action == a_down:
            threading.Thread(target=self.eng.download_and_extract, daemon=True).start()
        elif action == a_versions:
            self._show_versions_dialog()
        elif action == a_torr:
            self._download_torrent()
        elif action == a_del:
            self.parent_win._delete_game(self.prof)

    def _show_versions_dialog(self):
        """История версий — загружается в фоне, диалог сразу показывается."""
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(f"История версий - {self.prof['title']}")
        dialog.resize(500, 400)

        layout = QtWidgets.QVBoxLayout(dialog)
        loading_label = QtWidgets.QLabel("Загрузка истории версий...")
        layout.addWidget(loading_label)

        def on_loaded(versions_list):
            if not dialog.isVisible():
                return
            loading_label.deleteLater()

            if not versions_list:
                layout.addWidget(QtWidgets.QLabel("Нет сохранённых версий"))
                return

            list_widget = QtWidgets.QListWidget()
            for ver in versions_list:
                try:
                    dt = datetime.fromisoformat(ver['datetime'])
                    size_mb = ver['size'] / (1024 * 1024)
                    item_text = (
                        f"{dt.strftime('%d.%m.%Y %H:%M')} - "
                        f"{size_mb:.1f} MB - "
                        f"{ver['files_count']} файлов"
                    )
                except (KeyError, ValueError) as e:
                    logger.warning(f"Битая запись версии: {e}")
                    continue

                item = QtWidgets.QListWidgetItem(item_text)
                item.setData(QtCore.Qt.UserRole, ver['timestamp'])
                list_widget.addItem(item)

            list_widget.itemDoubleClicked.connect(
                lambda item: self._restore_version(item.data(QtCore.Qt.UserRole), dialog)
            )
            layout.addWidget(QtWidgets.QLabel("Двойной клик для восстановления:"))
            layout.addWidget(list_widget)

        self.parent_win._run_async(
            self.eng.get_versions_history,
            on_done=on_loaded
        )
        dialog.exec()

    def _restore_version(self, timestamp, dialog):
        result = QtWidgets.QMessageBox.question(
            self, "Подтверждение",
            "Восстановить эту версию? Текущие сохранения будут заменены.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if result == QtWidgets.QMessageBox.Yes:
            dialog.accept()
            threading.Thread(
                target=lambda: self.eng.download_specific_version(timestamp),
                daemon=True
            ).start()

    def _download_torrent(self):
        """Скачивает торрент в фоновом потоке (UI не блокируется)."""
        def _do_download():
            torrent_path = STORAGE_DIR / f"{self.prof['id']}.torrent"
            try:
                success = self.parent_win.dav.download(
                    f"/Apps/CloudSaves/{self.prof['id']}/game.torrent",
                    str(torrent_path)
                )
                return (success, torrent_path)
            except Exception as e:
                logger.error(f"Ошибка скачивания торрента: {e}")
                return (False, str(e))

        def _on_done(result):
            if self._destroyed:
                return
            success, payload = result if result else (False, "Неизвестная ошибка")
            if not success:
                QtWidgets.QMessageBox.warning(
                    self, "Ошибка", f"Нет торрента в облаке\n\n{payload}"
                )
                return
            self._open_file_crossplatform(payload)

        self.parent_win._run_async(_do_download, on_done=_on_done)

    @staticmethod
    def _open_file_crossplatform(path):
        import subprocess
        import sys
        try:
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            logger.error(f"Не удалось открыть файл {path}: {e}")
