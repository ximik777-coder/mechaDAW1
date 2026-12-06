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
import os
import urllib.request
import zipfile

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


def fetch(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 10000:
        print(f"[Already downloaded] {dest}")
        return
    print(f"[Downloading] {dest} ...")
    urllib.request.urlretrieve(url, dest)
    print(f"[Done] {dest} ({round(os.path.getsize(dest)/1024/1024, 1)} MB)")


def main():
    ap = argparse.ArgumentParser(description="Suno Local downloader")
    ap.add_argument("--ace", action="store_true",
                    help="also download the ACE-Step engine + models (~7.9 GB)")
    a = ap.parse_args()

    for url, dest in downloads:
        fetch(url, dest)

    with zipfile.ZipFile("engine_win/yue2-cpp-windows.zip", "r") as z:
        z.extractall("engine_win")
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
