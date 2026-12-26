@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYINSTALLER_CONFIG_DIR=%CD%\build\cache"
python -c "import webview, PyInstaller" 2>nul || set "PYTHONPATH=%CD%\build\outils"
python -c "import webview, PyInstaller" || (
    echo Installez les outils avec python -m pip install --target build\outils pyinstaller pywebview
    exit /b 1
)
python -m PyInstaller --noconfirm --onefile --windowed --name Resell --icon "%CD%\resell.ico" --specpath build --collect-all webview --hidden-import clr app_resell.py
if errorlevel 1 exit /b 1
if not exist dist\Resell.exe exit /b 1
echo OK - %CD%\dist\Resell.exe
