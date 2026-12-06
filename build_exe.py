#!/usr/bin/env python3
"""Build SunoLocal.exe - a one-file launcher with the app icon.

Run on Windows from the project root:
    pip install pyinstaller
    python build_exe.py

Result: dist\\SunoLocal.exe - the same launcher (engines + studio + desktop UI
via SunoLocal.exe --desktop), with the Warm Kenny icon on the exe and in the
taskbar. Start: double-click SunoLocal.exe (equals `python launcher.py`),
window mode: SunoLocal.exe --desktop, check: SunoLocal.exe --check.
"""

import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(BASE, "assets", "icon.ico")
NAME = "SunoLocal"

HIDDEN = [
    "desktop.suno_app",
    "desktop.bridge",
    "desktop.theme",
    "desktop.widgets",
    "desktop.widgets_kenny",
]


def main():
    if os.name != "nt":
        print("[!!] Build the exe on Windows (PySide6 + CUDA engines live there).")
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("[..] PyInstaller not found - installing...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    add_data = os.path.join(BASE, "assets") + os.pathsep + "assets"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile",
        "--name", NAME,
        "--icon", ICON,
        "--add-data", add_data,
        "--paths", os.path.join(BASE, "desktop"),
    ]
    for mod in HIDDEN:
        cmd += ["--hidden-import", mod]
    cmd.append(os.path.join(BASE, "launcher.py"))

    print("[..] PyInstaller:", " ".join(cmd))
    subprocess.check_call(cmd, cwd=BASE)
    out = os.path.join(BASE, "dist", NAME + ".exe")
    print()
    print("[OK] done:", out)
    print("     copy dist\\SunoLocal.exe next to start_suno.bat (project root) -")
    print("     it finds models/, engine_win/ and logs/ relative to its folder.")


if __name__ == "__main__":
    sys.exit(main())
