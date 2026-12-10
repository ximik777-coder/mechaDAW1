"""Download engines and models for Suno Local Studio.

Default: YuE2 engine + models (required set).
`--ace`: also fetch the ACE-Step engine (acestep.cpp win64 build) and its
GGUF models into acestep/ (~7.9 GB more) - enables the Hybrid mode and the
ACE-Step second engine.

Usage:
  python download_all.py            # YuE2 only
  python download_all.py --ace      # YuE2 + ACE-Step
"""

import argparse
import hashlib
import json
import os
import urllib.request
import zipfile

MANIFEST_FILE = "models_manifest.json"

os.makedirs("engine_win", exist_ok=True)
os.makedirs("models", exist_ok=True)

hf = "huggingface.co"
downloads = [
    (f"https://{hf}/Audante/yue2-cpp-windows/resolve/main/yue2-cpp-windows.zip", "engine_win/yue2-cpp-windows.zip"),
    (f"https://{hf}/Audante/YuE2-3B-GGUF/resolve/main/YuE2-3B-Q8_0.gguf", "models/YuE2-3B-Q8_0.gguf"),
    (f"https://{hf}/Audante/YuE2-Vae-GGUF/resolve/main/YuE2-Vae-F32.gguf", "models/YuE2-Vae-F32.gguf"),
    # Heads: the audio tokenizer GGUF, the MERT encoder it expects beside it
    # (without MERT every /tokenize job fails and vocal binding is silently OFF)
    # and the SheetSage2 transcriber for the ACE hybrid mode.
    (f"https://{hf}/Audante/YuE2-Heads-GGUF/resolve/main/yue2-mothersuperior-realaudio-tokenizer-v4-Q8_0.gguf", "models/yue2-mothersuperior-realaudio-tokenizer-v4-Q8_0.gguf"),
    (f"https://{hf}/Audante/YuE2-Heads-GGUF/resolve/main/MERT-v2-FullSong-Q8_0.gguf", "models/MERT-v2-FullSong-Q8_0.gguf"),
    (f"https://{hf}/Audante/YuE2-Heads-GGUF/resolve/main/SheetSage2-Q8_0.gguf", "models/SheetSage2-Q8_0.gguf"),
]

# acestep.cpp win64 build (Serveurperso): loose files, no zip. Engine + DLLs
# go to acestep/, GGUFs to acestep/models/ (ace-server --models models).
ACE_BIN_URL = "https://www.serveurperso.com/temp/acestep.cpp-win64/build/Release/"
ACE_BINS = [
    "ace-server.exe",
    "ace-lm.exe",
    "ace-synth.exe",
    "ace-understand.exe",
    "mp3-codec.exe",
    "neural-codec.exe",
    "ggml.dll",
    "ggml-base.dll",
    "ggml-cuda.dll",
    "ggml-vulkan.dll",
    "ggml-cpu-x64.dll",
    "ggml-cpu-haswell.dll",
    "ggml-cpu-skylakex.dll",
]
ACE_MODEL_URL = f"https://{hf}/Serveurperso/ACE-Step-1.5-GGUF/resolve/main/"
ACE_MODELS = [
    "acestep-5Hz-lm-4B-Q8_0.gguf",
    "Qwen3-Embedding-0.6B-Q8_0.gguf",
    "acestep-v15-turbo-Q8_0.gguf",
    "vae-BF16.gguf",
]


def sha256_of(path, buf=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(buf)
            if not b:
                break
            h.update(b)
    return h.hexdigest()

def _manifest_load():
    try:
        with open(MANIFEST_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def _manifest_save(m):
    tmp = MANIFEST_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2, sort_keys=True)
    os.replace(tmp, MANIFEST_FILE)

def fetch(url, dest):
    """Download with sha256 manifest: expected hash is verified on re-download,
    existing files are hash-checked (or baselined on the first run)."""
    man = _manifest_load()
    want = man.get(dest)
    if os.path.exists(dest) and os.path.getsize(dest) > 10000:
        if want:
            print(f"[Check] {dest}: sha256 ...", end=" ", flush=True)
            if sha256_of(dest) == want:
                print("ok")
                return
            print("MISMATCH - re-downloading")
        else:
            print(f"[Already downloaded] {dest} - recording sha256 baseline")
            man[dest] = sha256_of(dest)
            _manifest_save(man)
            return
    print(f"[Downloading] {dest} ...")
    tmp = dest + ".part"
    urllib.request.urlretrieve(url, tmp)
    digest = sha256_of(tmp)
    if want and digest != want:
        os.remove(tmp)
        raise RuntimeError(f"sha256 mismatch for {dest}: got {digest}, expected {want} "
                           f"(upstream file changed? delete {MANIFEST_FILE} to re-baseline)")
    os.replace(tmp, dest)
    man[dest] = digest
    _manifest_save(man)
    print(f"[Done] {dest} ({round(os.path.getsize(dest)/1024/1024, 1)} MB, sha256 ok)")

def safe_extract(zf, dest):
    """extractall that refuses absolute paths / traversal outside dest."""
    base = os.path.abspath(dest)
    for info in zf.infolist():
        name = info.filename.replace("\\", "/").lstrip("/")
        target = os.path.abspath(os.path.join(base, name))
        if not target.startswith(base + os.sep) and target != base:
            raise RuntimeError(f"unsafe zip entry: {info.filename}")
    zf.extractall(dest)


# ---------------------------------------------------------------------------
# Stage 29: structured component registry for the in-app "Движки и Модели"
# manager (studio.py /api/models/*) and the first-run setup wizard. The CLI
# path (main) is unchanged; these helpers add per-component status, a
# progress-reporting fetch and cancellation without any new dependency.
# ---------------------------------------------------------------------------

YUE_EXE_CANDIDATES = ("yue2-server.exe", "yue-server.exe")
CUDA_DLLS = ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")

COMPONENTS = {
    "yue2": {
        "label": "YuE2-3B GGUF", "port": 8087, "required": True,
        "files": [d for d in downloads if d[1].startswith("models/YuE2")],
    },
    "heads": {
        "label": "MERT / Tokenizer", "port": 8087, "required": True,
        "files": [d for d in downloads if d[1].startswith("models/") and not d[1].startswith("models/YuE2")],
    },
    "cuda": {
        "label": "CUDA binaries", "port": 8087, "required": True,
        "files": [d for d in downloads if d[1].startswith("engine_win/")],
        "extract": "engine_win/yue2-cpp-windows.zip",
    },
    "ace": {
        "label": "ACE-Step 1.5 GGUF", "port": 8089, "required": False,
        "files": ([(ACE_BIN_URL + n, "acestep/" + n) for n in ACE_BINS]
                  + [(ACE_MODEL_URL + n, "acestep/models/" + n) for n in ACE_MODELS]),
    },
}


class DownloadCancelled(Exception):
    pass


def _rel(root, dest):
    return os.path.join(root, *dest.split("/")) if root else dest


def component_status(name, root=None):
    """Install status of one component: per-file presence, size on disk and
    sha256 manifest verification state (baseline recorded / missing)."""
    comp = COMPONENTS[name]
    man_path = _rel(root, MANIFEST_FILE)
    try:
        with open(man_path, encoding="utf-8") as f:
            man = json.load(f)
    except Exception:
        man = {}
    files, have, size = [], 0, 0
    for _url, dest in comp["files"]:
        path = _rel(root, dest)
        ok = os.path.exists(path) and os.path.getsize(path) > 10000
        sz = os.path.getsize(path) if ok else 0
        size += sz
        have += 1 if ok else 0
        files.append({"dest": dest, "present": ok, "bytes": sz,
                      "sha256": "manifest" if dest in man else ("none" if ok else "missing")})
    extracted = True
    if name == "cuda":
        eng = _rel(root, "engine_win")
        extracted = any(os.path.exists(os.path.join(eng, e)) for e in YUE_EXE_CANDIDATES)
    total = len(comp["files"])
    installed = have == total and extracted
    verified = installed and all(f["sha256"] == "manifest" for f in files)
    return {"name": name, "label": comp["label"], "port": comp["port"],
            "required": comp["required"], "installed": installed,
            "verified": verified, "present": have, "total": total,
            "bytes": size, "extracted": extracted, "files": files}


def all_status(root=None):
    return [component_status(n, root) for n in COMPONENTS]


def missing_required(root=None):
    """Labels of required components that are not installed (wizard trigger)."""
    return [s["label"] for s in all_status(root) if s["required"] and not s["installed"]]


def fetch_progress(url, dest, progress=None, cancel=None, force=False, root=None, chunk=1 << 20):
    """Streaming download with progress callback(done, total) and a cancel
    event; resumes .part files via HTTP Range (Докачать). Same sha256
    manifest contract as fetch()."""
    path = _rel(root, dest)
    man_path = _rel(root, MANIFEST_FILE)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    try:
        with open(man_path, encoding="utf-8") as f:
            man = json.load(f)
    except Exception:
        man = {}
    want = man.get(dest)
    if not force and os.path.exists(path) and os.path.getsize(path) > 10000:
        if not want:
            man[dest] = sha256_of(path)
            _save_manifest_at(man_path, man)
            return "baseline"
        if sha256_of(path) == want:
            return "ok"
    tmp = path + ".part"
    start = os.path.getsize(tmp) if (os.path.exists(tmp) and not force) else 0
    req = urllib.request.Request(url, headers={"User-Agent": "SunoLocal/2.2"})
    if start:
        req.add_header("Range", f"bytes={start}-")
    with urllib.request.urlopen(req, timeout=60) as r:
        if start and getattr(r, "status", 200) != 206:
            start = 0
        total = int(r.headers.get("Content-Length") or 0) + start
        done = start
        with open(tmp, "ab" if start else "wb") as f:
            while True:
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled(dest)
                b = r.read(chunk)
                if not b:
                    break
                f.write(b)
                done += len(b)
                if progress:
                    progress(done, total)
    digest = sha256_of(tmp)
    if want and digest != want and not force:
        os.remove(tmp)
        raise RuntimeError(f"sha256 mismatch for {dest}")
    os.replace(tmp, path)
    man[dest] = digest
    _save_manifest_at(man_path, man)
    return "downloaded"


def _save_manifest_at(path, m):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


def install_component(name, progress=None, log=None, cancel=None, force=False, root=None):
    """Download (or resume / refresh with force=True) every file of a component
    and extract the engine zip. progress(file_idx, n_files, done, total)."""
    comp = COMPONENTS[name]
    n = len(comp["files"])
    for i, (url, dest) in enumerate(comp["files"]):
        if log:
            log(f"[{comp['label']}] {dest}")
        res = fetch_progress(url, dest, progress=(lambda d, t, i=i: progress(i, n, d, t)) if progress else None,
                             cancel=cancel, force=force, root=root)
        if log:
            log(f"[{comp['label']}] {dest}: {res}")
    if comp.get("extract"):
        with zipfile.ZipFile(_rel(root, comp["extract"]), "r") as z:
            safe_extract(z, _rel(root, "engine_win"))
        if log:
            log(f"[{comp['label']}] engine extracted to engine_win")
    return component_status(name, root)


def main():
    ap = argparse.ArgumentParser(description="Suno Local downloader")
    ap.add_argument("--ace", action="store_true",
                    help="also download the ACE-Step engine + models (~7.9 GB)")
    a = ap.parse_args()

    for url, dest in downloads:
        fetch(url, dest)

    with zipfile.ZipFile("engine_win/yue2-cpp-windows.zip", "r") as z:
        safe_extract(z, "engine_win")
    print("Engine package extracted to engine_win!")

    if not a.ace:
        print("[Skip] ACE-Step second engine (run `python download_all.py --ace` "
              "to enable the Hybrid mode, ~7.9 GB)")
        return

    os.makedirs("acestep", exist_ok=True)
    os.makedirs("acestep/models", exist_ok=True)
    for name in ACE_BINS:
        fetch(ACE_BIN_URL + name, os.path.join("acestep", name))
    for name in ACE_MODELS:
        fetch(ACE_MODEL_URL + name, os.path.join("acestep", "models", name))
    print("ACE-Step engine ready in acestep/ (ace-server.exe + 4 GGUF models)!")


if __name__ == "__main__":
    main()
