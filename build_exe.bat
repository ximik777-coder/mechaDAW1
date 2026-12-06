@echo off
rem Build SunoLocal.exe (needs: pip install pyinstaller - the script will install it itself)
cd /d "%~dp0"
python build_exe.py
pause
