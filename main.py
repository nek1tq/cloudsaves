"""CloudSaves - Менеджер игровых сохранений с облачной синхронизацией.

Запуск: python main.py [--minimized]
"""

import sys
import logging
import argparse
from logging.handlers import RotatingFileHandler
from PySide6 import QtWidgets

from core.config import LOG_FILE, STORAGE_DIR
from core.tray_manager import TrayManager
from ui import ModernWindow, STEAM_STYLE

__version__ = "9.1.0"


def _setup_logging():
    """Настраивает логирование с ротацией (10 MB × 3 файла)."""
    logger = logging.getLogger("CloudSaves")
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=3, encoding='utf-8'
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    logger.addHandler(stream_handler)

    return logger


logger = _setup_logging()


def parse_arguments():
    parser = argparse.ArgumentParser(description='CloudSaves - Менеджер игровых сохранений')
    parser.add_argument(
        '--minimized', action='store_true', help='Запуск свёрнутым в трей'
    )
    return parser.parse_args()


class _AppController:
    """Связывает главное окно с треем (без monkey-patching closeEvent)."""

    def __init__(self, app, window, tray_manager):
        self.app = app
        self.window = window
        self.tray_manager = tray_manager
        self._quitting = False

        # Перехватываем закрытие через сабкласс-подобный паттерн:
        # при event.spontaneous() сворачиваем, иначе закрываем
        self._original_close = window.closeEvent
        window.closeEvent = self._on_close

        tray_manager.quit_app.connect(self._quit)

    def _on_close(self, event):
        if self._quitting:
            self._original_close(event)
            return

        if event.spontaneous():
            event.ignore()
            self.tray_manager.minimize_to_tray()
        else:
            self._original_close(event)

    def _quit(self):
        self._quitting = True
        self.window.close()


def main():
    args = parse_arguments()

    logger.info("=" * 60)
    logger.info(f"CloudSaves v{__version__} - Запуск")
    logger.info(f"Директория данных: {STORAGE_DIR}")
    logger.info(f"Файл логов: {LOG_FILE}")
    if args.minimized:
        logger.info("Режим: Запуск свёрнутым в трей")
    logger.info("=" * 60)

    app = QtWidgets.QApplication(sys.argv)
    app.setStyleSheet(STEAM_STYLE)
    app.setApplicationName("CloudSaves")
    app.setApplicationVersion(__version__)

    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f'CloudSaves.Manager.{__version__}'
        )

    app.setQuitOnLastWindowClosed(False)

    window = ModernWindow()
    tray_manager = TrayManager(app, window)
    _AppController(app, window, tray_manager)

    if args.minimized:
        logger.info("Приложение запущено в трее")
        tray_manager.show_notification(
            "CloudSaves запущен",
            "Приложение работает в фоновом режиме"
        )
    else:
        window.show()
        logger.info("Главное окно открыто")

    exit_code = app.exec()
    logger.info("Приложение завершено")
    sys.exit(exit_code)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        logger.critical(f"Критическая ошибка: {e}", exc_info=True)
        sys.exit(1)
