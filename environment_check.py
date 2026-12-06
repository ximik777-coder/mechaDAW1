"""environment_check.py - diagnostics before the studio starts (roadmap #9).

Every check returns a dict:
    {"name": str, "status": "ok"|"warn"|"fail"|"skip", "detail": str, "fix": str}

run_checks() aggregates them; "ok" overall means no check failed. The module is
pure stdlib so it can run before any dependency is installed:
    python environment_check.py            # text report
    python environment_check.py --hash     # verify model sha256 (slow on GGUF)
"""

import argparse
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

MIN_PYTHON = (3, 9)
REQUIRED_MODULES = {
    "aiohttp": "engine HTTP calls",
    "fastapi": "backend API",
    "uvicorn": "backend server",
    "jinja2": "browser templates",
    "numpy": "audio pipeline",
    "soundfile": "WAV read/write",
}
OPTIONAL_MODULES = {
    "PySide6": "desktop UI (otherwise browser)",
    "httpx": "test client",
}
CUDA_DLLS = ["cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"]
REQUIRED_MODELS = [
    "models/YuE2-3B-Q8_0.gguf",
    "models/YuE2-Vae-F32.gguf",
    "models/yue2-mothersuperior-realaudio-tokenizer-v4-Q8_0.gguf",
    "models/MERT-v2-FullSong-Q8_0.gguf",
    "models/SheetSage2-Q8_0.gguf",
]
ENGINES = [
    {"name": "yue2", "port": 8087, "path": "/health"},
    {"name": "ace", "port": 8089, "path": "/health"},
    {"name": "minimax", "port": 8090, "path": "/health"},
]
OLLAMA_URL = "http://127.0.0.1:11434/api/tags"
NVIDIA_SMI = ("nvidia-smi" if os.name != "nt"
              else r"C:\Windows\System32\nvidia-smi.exe")
MIN_FREE_VRAM_MI = 1500.0
MANIFEST_FILE = "models_manifest.json"


def _mk(name, status, detail, fix=""):
    return {"name": name, "status": status, "detail": detail, "fix": fix}


def check_python():
    v = sys.version_info
    ok = (v.major, v.minor) >= MIN_PYTHON
    return _mk("Python", "ok" if ok else "fail",
               f"{v.major}.{v.minor}.{v.micro}",
               "" if ok else f"нужен Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+")


def check_modules():
    missing = [m for m in sorted(REQUIRED_MODULES) if not importlib.util.find_spec(m)]
    if missing:
        hints = ", ".join(f"{m} ({REQUIRED_MODULES[m]})" for m in missing)
        return _mk("Python-модули", "fail", f"нет: {hints}",
                   f"pip install {' '.join(missing)}")
    extra = [m for m in sorted(OPTIONAL_MODULES) if not importlib.util.find_spec(m)]
    if extra:
        hints = ", ".join(f"{m} ({OPTIONAL_MODULES[m]})" for m in extra)
        return _mk("Python-модули", "warn", f"нет опциональных: {hints}", "")
    return _mk("Python-модули", "ok", "все обязательные и опциональные на месте")


def _nvidia_query(timeout=3.0):
    exe = NVIDIA_SMI if os.path.exists(NVIDIA_SMI) else None
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,driver_version,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=timeout).stdout
        parts = out.strip().splitlines()[0].split(", ")
        return {"name": parts[0], "driver": parts[1],
                "used_mi": float(parts[2]), "total_mi": float(parts[3])}
    except Exception:
        return None


def check_gpu():
    gpu = _nvidia_query()
    if gpu:
        return _mk("GPU", "ok",
                   f"{gpu['name']}, драйвер {gpu['driver']}, "
                   f"VRAM {gpu['used_mi']:.0f}/{gpu['total_mi']:.0f} MiB")
    return _mk("GPU", "warn", "nvidia-smi не найден",
               "движки не смогут генерировать: проверь установку драйвера NVIDIA")


def check_vram(gpu=None):
    gpu = gpu or _nvidia_query()
    if not gpu:
        return _mk("VRAM", "skip", "нет данных GPU")
    free = gpu["total_mi"] - gpu["used_mi"]
    if free >= MIN_FREE_VRAM_MI:
        return _mk("VRAM", "ok", f"свободно {free:.0f} MiB (минимум {MIN_FREE_VRAM_MI:.0f})")
    return _mk("VRAM", "warn", f"свободно только {free:.0f} MiB",
               "закрой другие GPU-приложения или включи профиль Low VRAM")


def check_cuda_dlls(base_dir):
    if os.name != "nt":
        return _mk("CUDA DLL", "skip", "не Windows - проверка не нужна")
    d = os.path.join(base_dir, "engine_win")
    if not os.path.isdir(d):
        return _mk("CUDA DLL", "skip", "engine_win/ нет (движок не скачан)",
                   "python download_all.py")
    missing = [dll for dll in CUDA_DLLS if not os.path.exists(os.path.join(d, dll))]
    if missing:
        return _mk("CUDA DLL", "fail", f"нет в engine_win: {', '.join(missing)}",
                   "возьми из NVIDIA CUDA redistrib 12.9.1 (cudart + cublas) и положи в engine_win/")
    return _mk("CUDA DLL", "ok", "cudart/cublas на месте в engine_win")


def _sha256_of(path, buf=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(buf)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def check_models(base_dir, manifest_file=MANIFEST_FILE, verify_hash=False):
    mpath = os.path.join(base_dir, manifest_file)
    manifest = {}
    if os.path.exists(mpath):
        try:
            with open(mpath) as f:
                manifest = json.load(f) or {}
        except Exception:
            return _mk("Модели", "warn",
                       f"{manifest_file} повреждён - хэши недоступны",
                       "удали файл и перезапусти download_all.py для перебазировки")
    rows = []
    for rel in REQUIRED_MODELS:
        p = os.path.join(base_dir, rel)
        if not os.path.exists(p):
            rows.append(_mk("Модели", "fail", f"НЕТ: {rel}", "python download_all.py"))
        else:
            mb = os.path.getsize(p) // (1024 * 1024)
            rows.append(_mk("Модели", "ok", f"{rel} ({mb} МБ)"))
    if verify_hash and manifest:
        for rel, want in manifest.items():
            p = os.path.join(base_dir, rel)
            if not os.path.exists(p):
                continue
            got = _sha256_of(p)
            if got != want:
                rows.append(_mk("Модели", "fail", f"sha256 не совпал: {rel}",
                               "файл побит - удали его и перезапусти download_all.py"))
    missing = [r for r in rows if r["status"] == "fail"]
    if missing:
        return missing[0]
    return _mk("Модели", "ok",
               f"{len(REQUIRED_MODELS)} обязательных на месте"
               + (", sha256 проверен" if verify_hash and manifest else ""))


def _port_free(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def check_ports(ports=(8087, 8088, 8089, 8090), own=()):
    free, busy = [], []
    for p in ports:
        (free if _port_free(p) else busy).append(p)
    detail = (f"свободны: {', '.join(map(str, free))}" if free else "все заняты")
    if busy:
        detail += f" | заняты: {', '.join(map(str, busy))}"
        own_b = [p for p in busy if p in own]
        if len(busy) == len(own_b):
            return _mk("Порты", "ok", detail + " (сама студия)")
    return _mk("Порты", "ok", detail)


def _http_json(url, timeout=2.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


_ENGINE_ORDER = {"skip": 0, "ok": 1, "warn": 2, "fail": 3}


def check_engines():
    status, fix, parts = "skip", "", []
    for eng in ENGINES:
        if _port_free(eng["port"]):
            parts.append(f"{eng['name']}: не запущен (порт {eng['port']} свободен)")
            if not fix:
                fix = "стартует launcher.py"
            continue
        data = _http_json(f"http://127.0.0.1:{eng['port']}{eng['path']}")
        if data is not None:
            parts.append(f"{eng['name']}: отвечает на {eng['path']}")
            status = "ok" if status == "skip" else status
        else:
            parts.append(f"{eng['name']}: порт {eng['port']} занят, но {eng['path']} не отвечает")
            status = "warn"
            fix = "зомби-процесс? launcher.py --stop или перезапуск"
    return _mk("Движки", status, " | ".join(parts), fix)


def check_ollama(url=OLLAMA_URL, timeout=2.0):
    data = _http_json(url, timeout)
    if data is None:
        return _mk("Ollama", "skip", "не отвечает (опционально)",
                   "AI-текст недоступен: ollama serve + ollama pull llama3.2")
    models = data.get("models") or []
    names = ", ".join(m.get("name", "?") for m in models[:3]) or "нет моделей"
    return _mk("Ollama", "ok", f"запущен, моделей: {len(models)} ({names})")


def run_checks(base_dir=None, verify_hash=False, own_ports=(8088,),
               ports=(8087, 8088, 8089, 8090)):
    base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    gpu = _nvidia_query()
    checks = [
        check_python(),
        check_modules(),
        check_gpu(),
        check_vram(gpu),
        check_cuda_dlls(base_dir),
        check_models(base_dir, verify_hash=verify_hash),
        check_ports(ports, own=set(own_ports)),
        check_engines(),
        check_ollama(),
    ]
    return {"ok": all(c["status"] != "fail" for c in checks),
            "checks": checks, "at": time.strftime("%Y-%m-%d %H:%M:%S")}


ICON = {"ok": "[OK]", "warn": "[!!]", "fail": "[XX]", "skip": "[--]"}


def format_report(result):
    lines = [f"Environment check {result.get('at', '')}"]
    for c in result["checks"]:
        lines.append(f"{ICON[c['status']]} {c['name']}: {c['detail']}")
        if c.get("fix"):
            lines.append(f"     fix: {c['fix']}")
    lines.append("ИТОГ: зелёный свет" if result.get("ok") else "ИТОГ: есть проблемы - чини [XX]")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Suno Local environment check")
    ap.add_argument("--hash", action="store_true",
                    help="verify model sha256 against models_manifest.json (slow)")
    args = ap.parse_args(argv)
    result = run_checks(verify_hash=args.hash)
    print(format_report(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
