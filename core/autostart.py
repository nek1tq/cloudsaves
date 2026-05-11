"""Управление автозапуском с системой"""

import sys
import logging
import winreg
from pathlib import Path

logger = logging.getLogger("CloudSaves")

APP_NAME = "CloudSaves"
REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def is_autostart_enabled() -> bool:
    """Проверяет, включен ли автозапуск"""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ)
        try:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            winreg.CloseKey(key)
            return False
    except Exception as e:
        logger.error(f"Ошибка проверки автозапуска: {e}")
        return False


def enable_autostart(minimize_to_tray: bool = True) -> bool:
    """Включает автозапуск с системой"""
    try:
        # Получаем путь к исполняемому файлу
        if getattr(sys, 'frozen', False):
            # Если это скомпилированный EXE
            exe_path = sys.executable
        else:
            # Если это Python скрипт
            exe_path = sys.executable
            script_path = Path(__file__).parent.parent / "main.py"
            exe_path = f'"{exe_path}" "{script_path}"'

        # Добавляем флаг для сворачивания в трей
        if minimize_to_tray:
            exe_path += " --minimized"

        # Записываем в реестр
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_WRITE)
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, exe_path)
        winreg.CloseKey(key)

        logger.info(f"Автозапуск включен: {exe_path}")
        return True

    except Exception as e:
        logger.error(f"Ошибка включения автозапуска: {e}")
        return False


def disable_autostart() -> bool:
    """Отключает автозапуск с системой"""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_WRITE)
        try:
            winreg.DeleteValue(key, APP_NAME)
            logger.info("Автозапуск отключен")
            return True
        except FileNotFoundError:
            logger.info("Автозапуск уже был отключен")
            return True
        finally:
            winreg.CloseKey(key)

    except Exception as e:
        logger.error(f"Ошибка отключения автозапуска: {e}")
        return False


def toggle_autostart(enable: bool, minimize_to_tray: bool = True) -> bool:
    """Переключает автозапуск"""
    if enable:
        return enable_autostart(minimize_to_tray)
    else:
        return disable_autostart()
