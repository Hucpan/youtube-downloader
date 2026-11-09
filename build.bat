@echo off
chcp 65001 >nul
rem Сборка "YouTube Downloader.exe" из исходников. Нужен Python 3.10+.
cd /d "%~dp0"
python -m pip install --upgrade -r requirements.txt pyinstaller || goto :err
python -m PyInstaller --noconfirm --onefile --windowed --name "YouTube Downloader" ^
  --icon icon.ico --add-data "icon.ico;." ^
  --collect-all customtkinter --collect-all yt_dlp_ejs --collect-all curl_cffi ^
  yt_downloader.py || goto :err
echo.
echo Готово: dist\YouTube Downloader.exe
pause
exit /b 0
:err
echo Ошибка сборки
pause
exit /b 1
