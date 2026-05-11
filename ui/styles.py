"""Стили интерфейса в стиле Steam"""

STEAM_STYLE = """
QMainWindow, QWidget { background-color: #1b2838; color: #c5c3c0; font-family: 'Segoe UI', sans-serif; }
#Sidebar { background-color: #171a21; min-width: 200px; border-right: 1px solid #000; }
#Sidebar QPushButton { text-align: left; padding: 15px; border: none; background: transparent; color: #8f98a0; font-weight: bold; }
#Sidebar QPushButton:checked { color: #ffffff; background-color: #2a475e; border-right: 3px solid #66c0f4; }
#GameCard { background-color: #232d3b; border-radius: 4px; border: 1px solid #3d4450; margin-bottom: 10px; }
#GameCard:hover { border: 1px solid #66c0f4; background-color: #2a394d; }
QLabel#GameTitle { font-size: 18px; font-weight: bold; color: white; }
QPushButton#PrimaryBtn { background-color: #66c0f4; color: #171a21; border: none; padding: 10px 20px; font-weight: bold; border-radius: 2px; }
QPushButton#SecondaryBtn { background-color: #3d4450; color: white; border: none; padding: 6px 12px; font-size: 11px; }
QPushButton#ArchiveBtn { background-color: #4c6b22; color: white; border: none; padding: 6px 12px; font-size: 11px; }
QMenu { background-color: #3d4450; color: white; border: 1px solid #66c0f4; }
QMenu::item:selected { background-color: #66c0f4; color: #171a21; }
QProgressBar { border: 2px solid #3d4450; border-radius: 5px; text-align: center; background-color: #1b2838; }
QProgressBar::chunk { background-color: #66c0f4; }
"""
