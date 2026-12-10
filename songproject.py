"""Song Project bundler for Suno Local Studio.

Turns a track (WAV + library record) into a self-contained project folder:

    projects/<id>/
        project.json        # full musical context (seed, bpm, chunks, history)
        lyrics.txt  style.txt  score.abc  song_plan.json
        chunks/             # copies of the chunk WAVs
        versions/           # versioned finals (-vN.wav)
        reports/            # qc_report.json, generation_log.txt

Pure python + soundfile-free: only copies files, never mutates the track.
"""

import io
import json
import os
import re
import shutil
import time
import zipfile

from planner import parse_bpm, section_duration

SEC_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")

# Windows-illegal characters + emoji/surrogates break folder and file names
# (run #7: title with a trophy emoji -> "[Project] auto-build failed:
# [WinError 123]"). Track titles keep their emoji in the library; anything
# that becomes a PATH goes through _safe_name.
_UNSAFE_RE = re.compile(r"[<>:\"/\\|?*\x00-\x1f\U0001F000-\U0001FAFF\u2600-\u27bf\ufe0f]")


def safe_name(name, fallback="part"):
    """Filesystem-safe name component: emoji, control and reserved chars -> _."""
    out = _UNSAFE_RE.sub("_", str(name or "")).strip(". ")
    return out or fallback


def projects_dir(output_dir):
    return os.path.join(output_dir, "projects")


def project_dir(track_id, output_dir):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(track_id))
    return os.path.join(projects_dir(output_dir), safe)


def _sections(lyrics):
    out, cur_tag, cur = [], "Verse", []
    for line in str(lyrics or "").splitlines():
        m = SEC_RE.match(line)
        if m:
            if cur:
                out.append((cur_tag, "\n".join(cur).strip()))
            cur_tag, cur = m.group(1).strip(), []
        elif line.strip() or cur:
            cur.append(line)
    if cur:
        out.append((cur_tag, "\n".join(cur).strip()))
    return [(t, x) for t, x in out if x]


def make_plan(track, chunk_cap=90.0):
    """Song plan: sections from lyrics with planned durations (no engine)."""
    bpm = parse_bpm(track.get("style", ""), track.get("abc", ""))
    secs = []
    for tag, text in _sections(track.get("lyrics", "")):
        try:
            dur = round(section_duration(tag, text, bpm, cap=chunk_cap), 1)
        except Exception:
            dur = None
        secs.append({"tag": tag, "lines": [l for l in text.splitlines() if l.strip()], "dur_s": dur})
    return {"bpm": bpm, "sections": secs,
            "total_s": round(sum(s["dur_s"] or 0 for s in secs), 1) if secs else 0.0}


def _copy(src, dst):
    if src and os.path.exists(src):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        return True
    return False


def _generation_log(track):
    lines = [f"# {track.get('title', '')} — журнал генерации",
             f"# seed: {track.get('seed', '')} | version: v{track.get('version', 0) or 0}"]
    for r in (track.get("repairs") or []):
        lines.append(f"[repair {r.get('at', '')}] declick x{len(r.get('times') or [])} -> {r.get('file', '')}")
    for a in (track.get("ab") or []):
        lines.append(f"[ab {a.get('at', '')}] chunk {a.get('chunk')} accepted from {a.get('child', '')} -> v{a.get('version')}")
    rb = track.get("rebuild") or {}
    if rb:
        lines.append(f"[rebuild {rb.get('at', '')}] order={rb.get('order')} dropped={rb.get('dropped')} "
                     f"eq={rb.get('eq')} fades={rb.get('fade_in')}/{rb.get('fade_out')}")
    for q in (track.get("qc") or []):
        lines.append(f"[qc] chunk {q.get('chunk')} tag={q.get('tag')} ref={q.get('ref')} dur={q.get('dur')}")
    return "\n".join(lines) + "\n"


def build(track, output_dir, chunk_cap=90.0):
    """(Re)build the project folder for a track. Never raises on missing files."""
    tid = track.get("id", "")
    pdir = project_dir(tid, output_dir)
    os.makedirs(pdir, exist_ok=True)
    # Bulletproofing: any track-title-derived path component is sanitized.
    title = safe_name(track.get("title", ""), "untitled")

    with open(os.path.join(pdir, "lyrics.txt"), "w", encoding="utf-8") as f:
        f.write(str(track.get("lyrics", "") or ""))
    with open(os.path.join(pdir, "style.txt"), "w", encoding="utf-8") as f:
        f.write(str(track.get("style", "") or ""))

    abc = str(track.get("abc", "") or "")
    abc_file = os.path.join(output_dir, f"{tid}-score.abc")
    if not abc and os.path.exists(abc_file):
        try:
            with open(abc_file, "r", encoding="utf-8", errors="replace") as f:
                abc = f.read()
        except Exception:
            abc = ""
    with open(os.path.join(pdir, "score.abc"), "w", encoding="utf-8") as f:
        f.write(abc)

    plan = make_plan(track, chunk_cap=chunk_cap)
    with open(os.path.join(pdir, "song_plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)

    chunks = list()
    for c in (track.get("chunks") or []):
        src = os.path.join(output_dir, os.path.basename(str(c.get("url", ""))))
        if os.path.basename(str(c.get("url", ""))) and os.path.exists(src):
            name = f"chunk{c.get('chunk', '?')}-{re.sub(r'[^A-Za-z0-9_-]', '_', str(c.get('tag', ''))) or 'part'}.wav"
            _copy(src, os.path.join(pdir, "chunks", safe_name(name, "chunk.wav")))
            chunks.append({"chunk": c.get("chunk"), "tag": c.get("tag", ""), "file": f"chunks/{name}"})

    versions = list()

    def _add_version(src, vname, final=False):
        if _copy(src, os.path.join(pdir, "versions", vname)):
            if not any(v["file"] == f"versions/{vname}" for v in versions):
                versions.append({"file": f"versions/{vname}", "final": final})

    ver = int(track.get("version", 0) or 0)
    orig = os.path.join(output_dir, f"{tid}.wav")
    if os.path.exists(orig):
        _add_version(orig, "v0.wav", final=(ver == 0))
    final = os.path.basename(str(track.get("url", "")))
    if final and os.path.exists(os.path.join(output_dir, final)):
        _add_version(os.path.join(output_dir, final), f"v{ver}.wav", final=True)
    for i in range(1, ver + 1):
        vsrc = os.path.join(output_dir, f"{tid}-v{i}.wav")
        if os.path.exists(vsrc):
            _add_version(vsrc, f"v{i}.wav", final=(i == ver))

    qc = list(track.get("qc") or [])
    os.makedirs(os.path.join(pdir, "reports"), exist_ok=True)
    with open(os.path.join(pdir, "reports", "qc_report.json"), "w", encoding="utf-8") as f:
        json.dump({"id": tid, "title": title, "qc": qc}, f, ensure_ascii=False, indent=2)
    with open(os.path.join(pdir, "reports", "generation_log.txt"), "w", encoding="utf-8") as f:
        f.write(_generation_log(track))

    meta = {
        "id": tid,
        "title": track.get("title", ""),
        "style": track.get("style", ""),
        "lyrics": track.get("lyrics", ""),
        "abc": abc,
        "seed": track.get("seed", ""),
        "bpm": plan["bpm"],
        "duration": track.get("duration"),
        "version": track.get("version", 0),
        "format": track.get("format", ""),
        "created_at": track.get("created_at", ""),
        "chunks": chunks,
        "versions": versions,
        "qc": qc,
        "repairs": track.get("repairs", []),
        "ab": track.get("ab", []),
        "rebuild": track.get("rebuild", {}),
        "origin": track.get("origin", {}),
        "rebuilt_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    with open(os.path.join(pdir, "project.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return pdir


def list_files(pdir):
    out = list()
    for root, _dirs, files in os.walk(pdir):
        for fn in sorted(files):
            rel = os.path.relpath(os.path.join(root, fn), pdir).replace(os.sep, "/")
            out.append(rel)
    return sorted(out)


def zip_bytes(pdir):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in list_files(pdir):
            z.write(os.path.join(pdir, rel), arcname=os.path.join(os.path.basename(pdir), rel))
    return buf.getvalue()
