@echo off
echo ========================================
echo CloudSaves - Сборка EXE файла
echo ========================================
echo.

REM Установка зависимостей
echo [1/3] Установка зависимостей...
pip install -r requirements.txt
if errorlevel 1 (
    echo Ошибка установки зависимостей!
    pause
    exit /b 1
)
echo.

REM Сборка EXE
echo [2/3] Сборка EXE файла...
pyinstaller --name="CloudSaves" ^
    --onefile ^
    --windowed ^
    --icon=icon.ico ^
    --add-data="core;core" ^
    --add-data="ui;ui" ^
    --hidden-import=PySide6.QtCore ^
    --hidden-import=PySide6.QtGui ^
    --hidden-import=PySide6.QtWidgets ^
    --hidden-import=cryptography ^
    --clean ^
    main.py

if errorlevel 1 (
    echo Ошибка при сборке!
    pause
    exit /b 1
)
echo.

REM Копирование в корень
echo [3/3] Копирование EXE в корень проекта...
copy /Y "dist\CloudSaves.exe" "CloudSaves.exe"

echo.
echo ========================================
echo Сборка завершена успешно!
echo EXE файл: CloudSaves.exe
echo ========================================
echo.
pause
