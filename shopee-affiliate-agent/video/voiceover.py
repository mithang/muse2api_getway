"""Agent 4 — voiceover (v2): đọc giọng từng scene bằng edge-tts rồi ghép vào video.

Giọng mặc định: vi-VN-HoaiMyNeural (nữ, tiếng Việt tự nhiên) — đã kiểm chứng
tồn tại qua `edge-tts --list-voices` (VM, 2026-12-07). Giọng nam thay thế:
vi-VN-NamMinhNeural. Microsoft edge-tts miễn phí, không cần API key.

Cách chạy:
    .venv-tts/bin/python -m video.voiceover <script_json> <video_silent.mp4> \
        --out video_tiktok_v2.mp4 [--voice vi-VN-NamMinhNeural] [--burn-subs]

Hoặc qua pipeline:  python3 run_pipeline.py ... --voice [--voice-name ...]

Lưu ý môi trường VM (2026-12-07): egress proxy của VM MITM TLS bằng CA riêng
(SSL_CERT_FILE=/run/hatch/egress-tls/ca-bundle.pem) trong khi edge-tts hardcode
certifi bundle, và websocket TTS không dùng proxy mặc định. Module này tự xử
lý cả hai (xem _prepare_edge_tts) — KHÔNG tắt xác minh TLS, chỉ dùng đúng CA
của hệ thống. Trên máy thường (Mac) đoạn này không làm gì thêm.

Trạng thái thật (2026-12-07): trên VM này, endpoint synthesize của Microsoft
bị egress policy chặn (HTTP 403, X-Hatch-Policy: sentinel-policy, detail
"proactivity_read_only_preparation") nên KHÔNG tổng hợp được giọng thật tại
đây; fallback gTTS cũng 403 từ translate.google.com. Vì vậy video_tiktok_v2.mp4
chưa được tạo trên VM — code đã sẵn, chạy lại ở nơi Microsoft TTS reachable
(Mac / phiên foreground) là có video có giọng. Không tạo audio giả.
"""
import asyncio
import json
import os
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

DEFAULT_VOICE = "vi-VN-HoaiMyNeural"
ALT_VOICE = "vi-VN-NamMinhNeural"
# Tốc độ tối đa chấp nhận khi rút ngắn giọng cho vừa scene (1.25 = nhanh hơn 25%).
# Vượt quá thì cắt (atrim) và ghi warning — không kéo giãn giọng quá đà.
MAX_SPEEDUP = 1.25

# Trạng thái lần chạy cuối (để assemble.py / pipeline báo cáo thật).
last_run = {"voice": DEFAULT_VOICE, "scenes": [], "warnings": [], "error": None}


def _prepare_edge_tts():
    """Trả về (edge_tts module, proxy) sau khi xử lý TLS/proxy của VM.

    - edge-tts hardcode SSL_CTX = create_default_context(cafile=certifi.where())
      nên không tin CA của egress proxy -> patch lại bằng context mặc định của
      hệ thống (tôn trọng SSL_CERT_FILE do runtime cấp). Xác minh TLS vẫn bật.
    - Websocket TTS của edge-tts không tự lấy proxy từ env (ws_connect cần
      proxy= tường minh) -> truyền proxy từ https_proxy/HTTPS_PROXY.
    Trên máy không có SSL_CERT_FILE / proxy thì hai bước này là no-op.
    """
    import edge_tts
    import edge_tts.communicate as _comm
    import edge_tts.voices as _voices

    if os.environ.get("SSL_CERT_FILE"):
        ctx = ssl.create_default_context()
        _comm.SSL_CTX = ctx
        _voices.SSL_CTX = ctx
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") \
        or os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY")
    return edge_tts, proxy


def _probe_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {r.stderr.strip()[:200]}")
    return float(r.stdout.strip())


def _fit_audio(src, target_s, out):
    """Vừa audio đúng target_s: pad nếu ngắn, atempo nếu dài vừa phải, trim nếu quá dài.

    Trả về dict {speedup, trimmed: bool}. Không kéo giãn quá MAX_SPEEDUP.
    """
    dur = _probe_duration(src)
    warn = None
    if dur <= target_s:
        # Ngắn hơn: pad im lặng tới đúng target.
        filt = f"apad=whole_dur={target_s:.3f}"
        speedup, trimmed = 1.0, False
    else:
        speedup = dur / target_s
        if speedup <= MAX_SPEEDUP:
            filt = f"atempo={speedup:.4f},apad=whole_dur={target_s:.3f}"
            trimmed = False
        else:
            filt = f"atempo={MAX_SPEEDUP:.4f},apad=whole_dur={target_s:.3f},atrim=0:{target_s:.3f}"
            trimmed = True
            warn = (f"scene audio {dur:.1f}s > {target_s:.1f}s x{MAX_SPEEDUP}: "
                    f"đã tăng tốc tối đa rồi cắt còn {target_s:.1f}s")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src),
           "-af", filt, "-t", f"{target_s:.3f}", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg fit failed for {src}: {r.stderr.strip()[:300]}")
    return {"speedup": round(speedup, 3), "trimmed": trimmed, "warn": warn}


async def _synthesize_scene(edge_tts, proxy, text, voice, out_path):
    comm = edge_tts.Communicate(text, voice, proxy=proxy)
    await comm.save(str(out_path))


def synthesize_script(script, out_dir, voice=DEFAULT_VOICE):
    """Tổng hợp giọng từng scene. Trả về list dict {n, duration_s, raw, fitted, ...}.

    Ném RuntimeError với thông báo gốc nếu TTS không reachable (không bịa audio).
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    edge_tts, proxy = _prepare_edge_tts()
    scenes = script.get("scenes") or []
    results, warnings = [], []
    for s in scenes:
        n = s.get("n")
        target = float(s.get("duration_s", 5))
        text = (s.get("voiceover") or "").strip()
        raw = out_dir / f"voice_scene_{n:02d}.mp3"
        fitted = out_dir / f"voice_scene_{n:02d}_fit.wav"
        if not text:
            results.append({"n": n, "duration_s": target, "raw": None,
                            "fitted": None, "skipped": "empty_voiceover"})
            continue
        try:
            asyncio.run(_synthesize_scene(edge_tts, proxy, text, voice, raw))
        except Exception as e:  # giữ đúng lỗi gốc: 403 policy, mất mạng, ...
            raise RuntimeError(
                f"edge-tts scene {n} failed ({type(e).__name__}): {e}") from e
        if not raw.exists() or raw.stat().st_size == 0:
            raise RuntimeError(f"edge-tts scene {n}: no audio returned (empty file)")
        fit = _fit_audio(raw, target, fitted)
        entry = {"n": n, "duration_s": target, "raw": str(raw),
                 "fitted": str(fitted), "raw_duration_s": round(_probe_duration(raw), 2),
                 "speedup": fit["speedup"], "trimmed": fit["trimmed"]}
        if fit["warn"]:
            warnings.append(f"scene {n}: {fit['warn']}")
        results.append(entry)
    last_run.update({"voice": voice, "scenes": results, "warnings": warnings,
                     "error": None})
    return results


def combine_scene_audio(fitted_paths, out_path):
    """Nối các đoạn wav đã vừa đúng từng scene thành 1 track giọng hoàn chỉnh."""
    out_path = Path(out_path)
    inputs, filt = [], []
    for i, p in enumerate(fitted_paths):
        inputs += ["-i", str(p)]
        filt.append(f"[{i}:a]")
    filt_str = "".join(filt) + f"concat=n={len(fitted_paths)}:v=0:a=1[aout]"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs,
           "-filter_complex", filt_str, "-map", "[aout]",
           "-c:a", "pcm_s16le", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg concat audio failed: {r.stderr.strip()[:300]}")
    return str(out_path)


def mix_voiceover(silent_video, voice_track, out_path):
    """Ghép track giọng vào video câm (copy video, encode audio AAC)."""
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(silent_video),
           "-i", str(voice_track), "-map", "0:v", "-map", "1:a",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
           "-shortest", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg mux failed: {r.stderr.strip()[:300]}")
    return str(out_path)


def _srt_to_ass(srt_path, ass_path, font="NotoSans-Bold", font_size=64):
    """Đổi .srt sang .ass với PlayRes đúng 1080x1920.

    Cần bước này vì filter `subtitles` mặc định PlayResY=288 nên cỡ chữ bị
    phóng to ~6.7x trên video 1920 cao; .ass tự viết thì FontSize là pixel thật.
    """
    import re
    text = Path(srt_path).read_text(encoding="utf-8")
    blocks = re.split(r"\n\s*\n", text.strip())
    events = []
    for b in blocks:
        lines = [l for l in b.strip().splitlines() if l.strip()]
        if len(lines) < 3:
            continue
        m = re.match(r"(\d\d:\d\d:\d\d),(\d\d\d)\s*-->\s*(\d\d:\d\d:\d\d),(\d\d\d)",
                     lines[1])
        if not m:
            continue
        start = f"{m.group(1)}.{m.group(2)[:2]}"
        end = f"{m.group(3)}.{m.group(4)[:2]}"
        body = "\\N".join(lines[2:]).replace("{", "").replace("}", "")
        events.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{body}")
    header = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n"
              "WrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
              "[V4+ Styles]\n"
              "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
              "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
              "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
              "Alignment, MarginL, MarginR, MarginV, Encoding\n"
              f"Style: Default,{font},{font_size},&H00FFFFFF,&H000000FF,&H00000000,"
              f"&H80000000,0,0,0,0,100,100,0,0,1,3,0,2,80,80,140,1\n\n"
              "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, "
              "MarginV, Effect, Text\n")
    Path(ass_path).write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return str(ass_path)


def burn_subtitles(video, srt_path, out_path, font="NotoSans-Bold", font_size=64):
    """Burn-in phụ đề .srt bằng libass (qua .ass trung gian, PlayRes 1080x1920).

    Cần font có tiếng Việt (Noto Sans có). font_size là pixel thật trên video.
    """
    ass_path = Path(out_path).with_suffix(".ass")
    _srt_to_ass(srt_path, ass_path, font=font, font_size=font_size)
    esc = str(ass_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    vf = (f"ass=filename='{esc}':fontsdir=/usr/share/fonts/truetype/noto")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(video),
           "-vf", vf, "-c:a", "copy", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg subtitles failed: {r.stderr.strip()[:300]}")
    return str(out_path)


def add_voiceover(script, silent_video, out_dir, out_name=None, voice=DEFAULT_VOICE,
                  burn_subs=False, srt_path=None):
    """Pipeline đầy đủ: synth từng scene -> fit -> nối -> mux (+ burn subs tuỳ chọn).

    Trả về dict kết quả thật. Nếu TTS lỗi thì ném RuntimeError (không tạo file giả).
    """
    out_dir = Path(out_dir)
    work = out_dir / "_voice"
    work.mkdir(parents=True, exist_ok=True)
    scenes = synthesize_script(script, work, voice=voice)
    fitted = [s["fitted"] for s in scenes if s.get("fitted")]
    if not fitted:
        raise RuntimeError("no voiceover audio synthesized (all scenes empty?)")
    track = combine_scene_audio(fitted, work / "voice_full.wav")
    out_name = out_name or (Path(silent_video).stem + "_v2.mp4")
    out_path = out_dir / out_name
    mix_voiceover(silent_video, track, out_path)
    subs_burned = False
    if burn_subs and srt_path:
        burned = out_dir / (out_path.stem + "_subs.mp4")
        burn_subtitles(out_path, srt_path, burned)
        burned.replace(out_path)
        subs_burned = True
    return {"video": str(out_path), "voice": voice,
            "voice_track": track, "scenes": scenes,
            "warnings": last_run["warnings"], "subtitles_burned": subs_burned,
            "duration_s": _probe_duration(out_path),
            "size_bytes": out_path.stat().st_size}


def verify_voiced_video(path):
    """Kiểm chứng bằng ffprobe + volumedetect: duration, audio stream, độ lớn thật."""
    path = Path(path)
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration,size:stream=codec_type,codec_name,duration",
         "-of", "json", str(path)], capture_output=True, text=True)
    info = json.loads(r.stdout) if r.returncode == 0 else {}
    r2 = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path),
         "-af", "volumedetect", "-vn", "-sn", "-dn", "-f", "null", "-"],
        capture_output=True, text=True)
    mean_vol = max_vol = None
    for line in (r2.stderr or "").splitlines():
        if "mean_volume" in line:
            mean_vol = line.strip().split("mean_volume:")[-1].strip()
        if "max_volume" in line:
            max_vol = line.strip().split("max_volume:")[-1].strip()
    audio = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    video = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    return {"path": str(path),
            "duration_s": float(info.get("format", {}).get("duration") or 0),
            "size_bytes": int(info.get("format", {}).get("size") or 0),
            "video_streams": video, "audio_streams": audio,
            "mean_volume": mean_vol, "max_volume": max_vol,
            "has_real_audio": bool(audio) and mean_vol not in (None, "-inf dB")}


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Voiceover v2 (edge-tts) cho video affiliate")
    ap.add_argument("script_json")
    ap.add_argument("silent_video")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--out-name", default=None)
    ap.add_argument("--voice", default=DEFAULT_VOICE)
    ap.add_argument("--burn-subs", action="store_true")
    ap.add_argument("--srt", default=None)
    args = ap.parse_args()
    script = json.loads(Path(args.script_json).read_text(encoding="utf-8"))
    try:
        res = add_voiceover(script, args.silent_video, args.out_dir,
                            out_name=args.out_name, voice=args.voice,
                            burn_subs=args.burn_subs, srt_path=args.srt)
    except RuntimeError as e:
        last_run["error"] = str(e)
        print(json.dumps({"error": str(e), "voice": args.voice},
                         ensure_ascii=False, indent=2))
        return 1
    res["verify"] = verify_voiced_video(res["video"])
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
