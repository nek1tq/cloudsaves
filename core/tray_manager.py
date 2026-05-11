"""Управление системным треем"""

import sys
import logging
from pathlib import Path
from PySide6 import QtWidgets, QtGui, QtCore

logger = logging.getLogger("CloudSaves")


class TrayManager(QtCore.QObject):
    """Менеджер системного трея"""

    show_window = QtCore.Signal()
    quit_app = QtCore.Signal()

    def __init__(self, app, main_window):
        super().__init__()
        self.app = app
        self.main_window = main_window
        self.tray_icon = None
        self._create_tray_icon()

    def _create_tray_icon(self):
        """Создаёт иконку в трее"""
        # Создаём меню
        menu = QtWidgets.QMenu()

        # Действия
        show_action = menu.addAction("Открыть CloudSaves")
        show_action.triggered.connect(self._show_main_window)

        menu.addSeparator()

        # Быстрые действия
        sync_action = menu.addAction("Синхронизировать сейчас")
        sync_action.triggered.connect(self._sync_now)

        menu.addSeparator()

        quit_action = menu.addAction("Выход")
        quit_action.triggered.connect(self._quit_application)

        # Создаём иконку трея
        self.tray_icon = QtWidgets.QSystemTrayIcon(self.main_window)

        # Устанавливаем иконку
        icon = self._get_app_icon()
        self.tray_icon.setIcon(icon)

        self.tray_icon.setContextMenu(menu)
        self.tray_icon.setToolTip("CloudSaves - Менеджер сохранений")

        # Обработчик двойного клика
        self.tray_icon.activated.connect(self._on_tray_activated)

        # Показываем иконку
        self.tray_icon.show()

        logger.info("Иконка в трее создана")

    def _get_app_icon(self) -> QtGui.QIcon:
        """Возвращает иконку приложения"""
        # Попытка загрузить иконку из файла
        icon_path = Path("icon.ico")

        if icon_path.exists():
            return QtGui.QIcon(str(icon_path))

        # Создаём простую иконку из текста
        pixmap = QtGui.QPixmap(64, 64)
        pixmap.fill(QtGui.QColor("#66c0f4"))

        painter = QtGui.QPainter(pixmap)
        painter.setPen(QtGui.QColor("#171a21"))
        font = QtGui.QFont("Arial", 24, QtGui.QFont.Bold)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), QtCore.Qt.AlignCenter, "CS")
        painter.end()

        return QtGui.QIcon(pixmap)

    def _on_tray_activated(self, reason):
        """Обработчик активации иконки трея"""
        if reason == QtWidgets.QSystemTrayIcon.DoubleClick:
            self._show_main_window()

    def _show_main_window(self):
        """Показывает главное окно"""
        self.main_window.show()
        self.main_window.setWindowState(
            self.main_window.windowState() & ~QtCore.Qt.WindowMinimized | QtCore.Qt.WindowActive
        )
        self.main_window.activateWindow()
        self.main_window.raise_()
        logger.info("Главное окно восстановлено из трея")

    def _sync_now(self):
        """Запускает синхронизацию"""
        self.main_window._auto_sync_profile()
        self.show_notification("Синхронизация", "Профиль синхронизирован с облаком")

    def _quit_application(self):
        """Выход из приложения"""
        logger.info("Выход из приложения через трей")

        # Спрашиваем подтверждение
        reply = QtWidgets.QMessageBox.question(
            None,
            "Выход",
            "Вы уверены, что хотите выйти из CloudSaves?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )

        if reply == QtWidgets.QMessageBox.Yes:
            self.quit_app.emit()
            QtCore.QCoreApplication.quit()

    def show_notification(self, title: str, message: str, duration: int = 3000):
        """Показывает уведомление в трее"""
        if self.tray_icon and self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                title,
                message,
                QtWidgets.QSystemTrayIcon.Information,
                duration
            )

    def minimize_to_tray(self):
        """Сворачивает окно в трей"""
        self.main_window.hide()
        self.show_notification(
            "CloudSaves",
            "Приложение свёрнуто в трей. Двойной клик для восстановления."
        )
        logger.info("Окно свёрнуто в трей")
