"""Agent 4 — video: ghép ảnh sản phẩm + kịch bản thành video dọc 9:16.

Dùng ffmpeg (đã kiểm tra có sẵn trên VM: ffmpeg 8.1.2). Mỗi scene = 1 ảnh
hiển thị đúng duration_s, scale/crop 1080x1920, nối bằng concat demuxer.
Không dùng drawtext (font tiếng Việt không chắc chắn) — thay vào đó xuất
kèm file phụ đề .srt từ lời thoại (voiceover) và file tts.txt. V2: giọng thật
qua video/voiceover.py (edge-tts, vi-VN-HoaiMyNeural) với cờ --voice; nếu
ffmpeg thiếu: không bịa video — ghi shot_list.md + srt + tts và báo rõ.
Nếu ffmpeg thiếu: không bịa video — ghi shot_list.md + srt + tts và báo rõ.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

W, H = 1080, 1920


def ffmpeg_available():
    return shutil.which("ffmpeg") is not None


def write_srt(script, out_path):
    """Phụ đề từ voiceover của từng scene."""
    lines, t = [], 0.0
    for i, s in enumerate(script.get("scenes") or [], 1):
        dur = float(s.get("duration_s", 5))
        def ts(sec):
            ms = int(sec * 1000)
            return f"{ms//3600000:02d}:{(ms//60000)%60:02d}:{(ms//1000)%60:02d},{ms%1000:03d}"
        lines.append(f"{i}\n{ts(t)} --> {ts(t+dur)}\n{s.get('voiceover','')}\n")
        t += dur
    Path(out_path).write_text("\n".join(lines), encoding="utf-8")
    return str(out_path)


def write_tts(script, out_path):
    lines = [f"# Giọng đọc — {script.get('platform_name','')} ({script.get('total_duration_s')}s)",
             f"# Hook: {script.get('hook','')}", ""]
    for s in script.get("scenes") or []:
        lines.append(f"[Cảnh {s.get('n')} — {s.get('duration_s')}s] {s.get('voiceover','')}")
    lines += ["", f"CTA: {script.get('cta','')}"]
    Path(out_path).write_text("\n".join(lines), encoding="utf-8")
    return str(out_path)


def write_shot_list(script, product, out_path):
    lines = [f"# Shot list — {product.get('title','')}",
             f"Nền tảng: {script.get('platform_name','')} | Tổng: {script.get('total_duration_s')}s",
             f"Link affiliate: {script.get('affiliate_link','')}", ""]
    for s in script.get("scenes") or []:
        lines.append(f"## Cảnh {s.get('n')} ({s.get('duration_s')}s)")
        lines.append(f"- Hình: {s.get('visual','')}")
        lines.append(f"- Lời thoại: {s.get('voiceover','')}")
        lines.append(f"- Chữ trên màn hình: {s.get('on_screen','')}")
    Path(out_path).write_text("\n".join(lines), encoding="utf-8")
    return str(out_path)


def assemble(script_path, product_json, out_dir, voice=False, voice_name=None,
             burn_subs=False):
    """Ghép video từ script + ảnh local. Trả về dict kết quả (thật, không bịa).

    voice=True: tổng hợp giọng từng scene bằng edge-tts (video/voiceover.py)
    và xuất thêm video_{plat}_v2.mp4 có giọng; file v1 câm giữ nguyên.
    burn_subs=True: burn-in phụ đề .srt vào bản v2 (cần font Noto Sans).
    Nếu TTS lỗi (vd. endpoint bị chặn) thì video v1 vẫn trả về, lỗi ghi vào
    result["voice_error"] — không tạo file v2 giả.
    """
    try:
        from video.voiceover import DEFAULT_VOICE, add_voiceover
    except ImportError:  # chạy trực tiếp: python video/assemble.py ...
        from voiceover import DEFAULT_VOICE, add_voiceover
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    script = json.loads(Path(script_path).read_text(encoding="utf-8"))
    product = json.loads(Path(product_json).read_text(encoding="utf-8"))
    plat = script.get("platform", "video")
    base = out_dir / f"video_{plat}"
    srt = write_srt(script, base.with_suffix(".srt"))
    tts = write_tts(script, base.with_suffix(".tts.txt"))
    shots = write_shot_list(script, product, base.with_suffix(".shot_list.md"))
    result = {"platform": plat, "srt": srt, "tts_text": tts, "shot_list": shots,
              "video": None, "ffmpeg": ffmpeg_available(), "error": None,
              "video_v2": None, "voice_error": None}
    if not ffmpeg_available():
        result["error"] = "ffmpeg_not_found"
        return result
    images = product.get("local_images") or []
    if not images:
        result["error"] = "no_local_images"
        return result
    # Mỗi scene 1 segment ảnh tĩnh 1080x1920
    tmp = out_dir / f"_tmp_{plat}"
    tmp.mkdir(exist_ok=True)
    segments, total = [], 0.0
    for i, s in enumerate(script.get("scenes") or []):
        img = images[min(i, len(images) - 1)]
        dur = float(s.get("duration_s", 5))
        seg = tmp / f"seg_{i+1:02d}.mp4"
        cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", str(dur),
               "-i", img, "-vf",
               f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},format=yuv420p",
               "-r", "30", "-an", str(seg)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            result["error"] = f"ffmpeg_segment_{i+1}_failed: {r.stderr[:300]}"
            return result
        segments.append(seg)
        total += dur
    concat_file = tmp / "concat.txt"
    concat_file.write_text("".join(f"file '{s.resolve()}'\n" for s in segments), encoding="utf-8")
    video_out = base.with_suffix(".mp4")
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
           "-i", str(concat_file), "-c", "copy", str(video_out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        result["error"] = f"ffmpeg_concat_failed: {r.stderr[:300]}"
        return result
    result["video"] = str(video_out)
    result["duration_s"] = total
    result["size_bytes"] = video_out.stat().st_size
    if voice:
        try:
            v2 = add_voiceover(script, video_out, out_dir,
                               out_name=f"video_{plat}_v2.mp4",
                               voice=voice_name or DEFAULT_VOICE,
                               burn_subs=burn_subs, srt_path=srt)
            result["video_v2"] = v2["video"]
            result["voice"] = v2["voice"]
            result["voice_warnings"] = v2["warnings"]
            result["subtitles_burned"] = v2["subtitles_burned"]
        except Exception as e:
            result["voice_error"] = str(e)
    return result


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Video assembler (Agent 4)")
    ap.add_argument("script_json")
    ap.add_argument("product_json")
    ap.add_argument("--out-dir", default="data/products")
    ap.add_argument("--voice", action="store_true",
                    help="tổng hợp giọng edge-tts, xuất thêm video_{plat}_v2.mp4")
    ap.add_argument("--voice-name", default=None,
                    help="giọng edge-tts, vd. vi-VN-HoaiMyNeural (mặc định)")
    ap.add_argument("--burn-subs", action="store_true",
                    help="burn-in phụ đề .srt vào bản v2")
    args = ap.parse_args()
    res = assemble(args.script_json, args.product_json, args.out_dir,
                   voice=args.voice, voice_name=args.voice_name,
                   burn_subs=args.burn_subs)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
