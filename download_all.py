import urllib.request
import zipfile
import os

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

for url, dest in downloads:
    if os.path.exists(dest) and os.path.getsize(dest) > 10000:
        print(f"[Already downloaded] {dest}")
        continue
    print(f"[Downloading] {dest} ...")
    urllib.request.urlretrieve(url, dest)
    print(f"[Done] {dest} ({round(os.path.getsize(dest)/1024/1024, 1)} MB)")

with zipfile.ZipFile("engine_win/yue2-cpp-windows.zip", "r") as z:
    z.extractall("engine_win")
print("Engine package extracted to engine_win!")
