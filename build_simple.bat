@echo off
echo ========================================
echo CloudSaves - Быстрая сборка EXE
echo ========================================
echo.

echo Установка PyInstaller...
pip install pyinstaller
echo.

echo Сборка EXE...
pyinstaller --name="CloudSaves" ^
    --onefile ^
    --windowed ^
    --clean ^
    main.py

if errorlevel 1 (
    echo Ошибка при сборке!
    pause
    exit /b 1
)

echo.
echo Копирование EXE...
copy /Y "dist\CloudSaves.exe" "CloudSaves.exe"

echo.
echo ========================================
echo Готово! EXE файл: CloudSaves.exe
echo ========================================
echo.
echo Запустите CloudSaves.exe для использования
pause
