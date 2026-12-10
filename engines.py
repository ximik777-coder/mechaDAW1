"""Pure HTTP client layer for the local engines (yue2-cpp, acestep.cpp, audio.cpp).

No studio state here on purpose: every function takes explicit parameters
(base URL, timeout, session), so the layer is fully testable headless.
studio.py keeps thin adapters that add the VRAM guard, benchmark timing and
the OOM-log scan + engine restart around these calls.
"""

import asyncio
import email
import io
import json
import time

import aiohttp
import numpy as np
import soundfile as sf

from audioops import _sniff_audio


def _blob_diag(ctype, payload):
    """Describe a skipped non-audio part. Float32 stats separate raw PCM
    (values inside +-1) from latent/metadata blobs - no disassembly needed."""
    diag = ""
    if len(payload) >= 4 and len(payload) % 4 == 0:
        try:
            f = np.frombuffer(payload, dtype="<f4")
            f = f[np.isfinite(f)]
            if len(f):
                diag = (f", float32: first={[round(float(x), 4) for x in f[:4]]}, "
                        f"min={f.min():.3f}, max={f.max():.3f}")
        except Exception:
            pass
    return f"ctype={ctype}, {len(payload)} bytes, head={payload[:12]!r}{diag}"


def parse_multipart(raw_bytes, content_type):
    msg_bytes = b"Content-Type: " + content_type.encode("utf-8") + b"\r\n\r\n" + raw_bytes
    msg = email.message_from_bytes(msg_bytes)
    results = list()
    skipped = list()
    meta = {}
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if ctype == "application/json" and payload:
            try:
                meta = json.loads(payload.decode("utf-8"))
            except Exception:
                meta = {}
        elif payload and (ctype.startswith("audio/") or ctype == "application/octet-stream" or payload[:4] == b"RIFF"):
            if not _sniff_audio(payload):
                skipped.append(_blob_diag(ctype, payload))
                continue
            ext = "wav" if ("wav" in ctype or payload[:4] == b"RIFF") else "mp3"
            results.append({"meta": meta, "audio": payload, "ext": ext})
            meta = {}
    for s in skipped:
        print(f"[Parse warn] skipped non-audio part: {s}")
    return results


def _poll_deadline(timeout_s):
    return time.monotonic() + timeout_s


def _poll_check(deadline, what, timeout_s):
    if time.monotonic() > deadline:
        raise RuntimeError(f"{what}: engine timeout after {timeout_s:.0f}s (stuck or crashed)")


async def _poll_job(session, base, jid, what, timeout_s, interval=0.5):
    """Poll /job?id= until done; returns None when done, or the engine's
    failure status dict (so callers can log the server-side error body)."""
    deadline = _poll_deadline(timeout_s)
    while True:
        _poll_check(deadline, what, timeout_s)
        await asyncio.sleep(interval)
        async with session.get(f"{base}/job?id={jid}") as st_resp:
            st = await st_resp.json()
            if st.get("status") == "done":
                return None
            if st.get("status") in ("failed", "cancelled"):
                return st


async def _job_result_audio(session, base, jid):
    async with session.get(f"{base}/job?id={jid}&result=1") as res_resp:
        raw = await res_resp.read()
        items = parse_multipart(raw, res_resp.headers.get("Content-Type", ""))
    items = [i for i in items if i["ext"] == "wav"] or items[:1]
    if not items:
        raise RuntimeError("engine returned no audio")
    return items[0]["audio"]


async def yue_synth(session, base, payload, timeout_s, log_oom=None, on_oom=None):
    """Sing one chunk on the yue engine. Returns wav bytes.

    On a failed job the studio-provided log_oom() scans the engine log; when it
    reports OOM the studio on_oom() coroutine restarts the engine before this
    raises, so the caller only sees the final user-facing error.
    """
    async with session.post(f"{base}/synth", json=payload) as resp:
        if resp.status != 200:
            raise RuntimeError(f"synth failed: {resp.status}")
        yue_id = (await resp.json())["id"]
    fail = await _poll_job(session, base, yue_id, "synth", timeout_s)
    if fail:
        oom = log_oom() if callable(log_oom) else None
        if oom and callable(on_oom):
            await on_oom()
            raise RuntimeError("engine job failed (CUDA OOM \u2014 \u0434\u0432\u0438\u0436\u043e\u043a \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0449\u0435\u043d, \u043f\u043e\u043f\u0440\u043e\u0431\u0443\u0439 \u043f\u0440\u043e\u0444\u0438\u043b\u044c Low VRAM)")
        try:
            detail = json.dumps({k: v for k, v in fail.items() if k != "status"}, ensure_ascii=False)[:500]
        except Exception:
            detail = ""
        hint = ""
        if not detail and payload.get("source_tokens"):
            # yue2-cpp answers a failed binding job with an empty body {}.
            # The most common cause is a binding window outside the token
            # stream - surface the arithmetic so the log alone explains it.
            try:
                n_tok = len([x for x in str(payload["source_tokens"]).split(",") if x.strip()])
                codes_s = n_tok / 25.0
                ss = float(payload.get("source_start") or 0.0)
                se = payload.get("source_end")
                se = float(se) if se is not None and float(se) >= 0 else ss + 8.0
                if ss > 0.5 or se > codes_s + 0.5:
                    hint = (f" (binding window {ss:.1f}-{se:.1f}s vs codes length "
                            f"{codes_s:.1f}s - offset beyond the token stream is the usual cause)")
            except Exception:
                hint = ""
        raise RuntimeError(f"engine job failed{': ' + detail if detail else ''}{hint} "
                           f"[payload: steps={payload.get('steps')}, "
                           f"source_tokens={bool(payload.get('source_tokens'))}, "
                           f"n_codes={len(str(payload.get('source_tokens') or '').split(','))}]")
    return await _job_result_audio(session, base, yue_id)


async def yue_tokenize(session, base, timeout_s, audio_bytes) -> str:
    """Tokenize a reference wav into source codes ('' when unavailable)."""
    try:
        form = aiohttp.FormData()
        form.add_field("audio", audio_bytes, filename="ref.wav", content_type="audio/wav")
        async with session.post(f"{base}/tokenize", data=form) as resp:
            if resp.status != 200:
                print(f"[!!] tokenize: HTTP {resp.status} from /tokenize (no tokenizer route? check the --tokenizer flag on yue-server)")
                return ""
            jid = (await resp.json())["id"]
        if await _poll_job(session, base, jid, "tokenize", timeout_s):
            print("[!!] tokenize job FAILED in engine - binding will be OFF (vocals float, genre drifts)")
            print("     Top cause: models/MERT-v2-FullSong-Q8_0.gguf missing - the tokenizer GGUF expects it beside it.")
            print("     Check the yue-server console for '[Tokenizer] FATAL: ... expects ... beside it', then re-run download_all.py")
            return ""
        async with session.get(f"{base}/job?id={jid}&result=1") as res_resp:
            raw = await res_resp.read()
            ctype = res_resp.headers.get("Content-Type", "")
        msg = email.message_from_bytes(b"Content-Type: " + ctype.encode("utf-8") + b"\r\n\r\n" + raw)
        for part in msg.walk():
            if part.get_content_type() == "application/json":
                codes = json.loads(part.get_payload(decode=True).decode("utf-8")).get("codes", "")
                if codes:
                    print(f"[Super] tokenize: {len([x for x in codes.split(',') if x.strip()])} codes")
                else:
                    print("[!!] tokenize: engine returned empty codes")
                return codes
        print(f"[!!] tokenize: no application/json part in engine answer (ctypes: {[p.get_content_type() for p in msg.walk()]})")
    except Exception as e:
        print(f"[Super] tokenize unavailable: {e}")
    return ""


async def yue_tokenize_long(session, base, timeout_s, audio_bytes, part_s=100.0):
    data, sr = sf.read(io.BytesIO(audio_bytes), always_2d=True)
    part = int(part_s * sr)
    codes_parts = list()
    for off in range(0, len(data) - sr // 2, part):
        piece = data[off:off + part]
        buf = io.BytesIO()
        sf.write(buf, piece, sr, format="WAV", subtype="FLOAT")
        c = await yue_tokenize(session, base, timeout_s, buf.getvalue())
        if not c:
            print(f"[Super] long tokenize: part {len(codes_parts) + 1} failed at {off / sr:.0f}s")
            return ""
        codes_parts.append(c)
    codes = ",".join(codes_parts)
    print(f"[Super] long tokenize: {len(codes_parts)} parts, {len([x for x in codes.split(',') if x.strip()])} codes")
    return codes


def slim_wav(audio_bytes, mono_16k=False):
    data, sr = sf.read(io.BytesIO(audio_bytes), always_2d=True)
    if mono_16k:
        step = max(1, int(round(sr / 16000.0)))
        data = data[::step]
        sr = sr // step
        if data.shape[1] > 1:
            data = data.mean(axis=1, keepdims=True)
    elif data.shape[1] > 1:
        data = data.mean(axis=1, keepdims=True)
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


async def yue_transcribe(session, base, timeout_s, audio_bytes):
    """SheetSage2 transcription of a minus into an ABC score ('' when absent)."""
    for slim in (False, True):
        payload = slim_wav(audio_bytes, mono_16k=slim)
        form = aiohttp.FormData()
        form.add_field("audio", payload, filename="minus.wav", content_type="audio/wav")
        async with session.post(f"{base}/transcribe", data=form) as resp:
            if resp.status == 413:
                print(f"[Super] transcribe: 413 payload too large ({len(payload) // 1024 // 1024} MB), retrying smaller")
                continue
            if resp.status != 200:
                raise RuntimeError(f"transcribe failed: {resp.status}")
            job = await resp.json()
            job_id = job["id"]
            break
    else:
        raise RuntimeError("transcribe failed: 413")
    if await _poll_job(session, base, job_id, "transcribe", timeout_s, interval=1.0):
        raise RuntimeError("transcribe job failed")
    async with session.get(f"{base}/job?id={job_id}&result=1") as res_resp:
        raw = await res_resp.read()
        ctype = res_resp.headers.get("Content-Type", "")
        msg = email.message_from_bytes(b"Content-Type: " + ctype.encode("utf-8") + b"\r\n\r\n" + raw)
        for part in msg.walk():
            if part.get_content_type() == "application/json":
                payload = json.loads(part.get_payload(decode=True).decode("utf-8"))
                return (payload.get("abc") or "").strip()
    return ""


async def ace_minus(session, base, caption, duration, timeout_s):
    """Instrumental minus from acestep.cpp (ACE-Step 1.5).

    The server is synchronous: POST /synth answers with multipart/mixed
    (audio + latent parts) after the full render, so this needs the long
    timeout_s instead of the old /job polling API.
    """
    payload = {"caption": caption, "lyrics": "[Instrumental]", "duration": round(float(duration), 1), "output_format": "wav32", "lm_batch_size": 1, "synth_batch_size": 1, "seed": -1}
    print(f"[ACE] /synth: dur={duration:.0f}s (LM + DiT render, can take a while - no progress until done)")
    async with session.post(f"{base}/synth", json=payload,
                            timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"ace synth failed: {resp.status}")
        raw = await resp.read()
    items = parse_multipart(raw, resp.headers.get("Content-Type", ""))
    wav_items = [i for i in items if i["ext"] == "wav"]
    if not wav_items:
        raise RuntimeError("ace returned no audio")
    return wav_items[0]["audio"]


async def mm_minus(session, base, synth_path, caption, duration, timeout_s):
    """Instrumental minus from audio.cpp (MiniMax Music 3), experimental third engine.

    Wire API mirrors acestep.cpp (/synth -> multipart wav). 7B model: on 8 GB
    VRAM run only in Low VRAM profile, never together with YuE2.
    """
    payload = {"caption": caption, "lyrics": "[Instrumental]",
               "duration": round(float(duration), 1), "seed": -1}
    print(f"[MiniMax] {synth_path}: dur={duration:.0f}s (7B - slow, no progress until done)")
    async with session.post(f"{base}{synth_path}", json=payload,
                            timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"minimax synth failed: {resp.status}")
        raw = await resp.read()
    items = parse_multipart(raw, resp.headers.get("Content-Type", ""))
    wav_items = [i for i in items if i["ext"] == "wav"]
    if not wav_items:
        raise RuntimeError("minimax returned no audio")
    return wav_items[0]["audio"]
