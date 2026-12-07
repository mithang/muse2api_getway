#!/usr/bin/env python3
"""Pipeline tổng: collector -> analyzer -> scriptwriter -> video.

Chạy: python3 run_pipeline.py --csv products.csv --index 0
      python3 run_pipeline.py --url "https://shopee.vn/..." --platforms tiktok,shorts
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyzer.analyze import analyze_product
from collector.collect import make_api
from collector.shopee_api import collect_one, read_products_csv
from common import load_dotenv
from scriptwriter.write_script import PLATFORMS, write_script
from video.assemble import assemble

load_dotenv()


def main():
    ap = argparse.ArgumentParser(description="Shopee Affiliate multi-agent pipeline v1")
    ap.add_argument("--url", help="1 link sản phẩm Shopee")
    ap.add_argument("--csv", default="products.csv")
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--platforms", default="tiktok,shopee_video,shorts,reels",
                    help="tiktok,shopee_video,shorts,reels (hoặc all)")
    ap.add_argument("--voice", action="store_true",
                    help="v2: tổng hợp giọng edge-tts, xuất thêm video_{plat}_v2.mp4")
    ap.add_argument("--voice-name", default=None,
                    help="giọng edge-tts, vd. vi-VN-HoaiMyNeural (mặc định)")
    ap.add_argument("--burn-subs", action="store_true",
                    help="burn-in phụ đề .srt vào bản v2")
    ap.add_argument("--out", default="data/products")
    args = ap.parse_args()

    plats = list(PLATFORMS) if args.platforms == "all" else \
        [p.strip() for p in args.platforms.split(",") if p.strip() in PLATFORMS]
    api = make_api()
    print(f"[pipeline] API mode: {'Shopee Affiliate Open API' if api else 'link-list'} | platforms: {plats}")

    if args.url:
        rows = [{"url": args.url, "keyword": "", "category": "", "note": "cli --url"}]
    else:
        rows = read_products_csv(args.csv)
        rows = [rows[args.index]]

    for row in rows:
        url = (row.get("url") or "").strip()
        out_dir = Path(args.out) / f"item_{hashlib.md5(url.encode()).hexdigest()[:8]}"
        print(f"\n[1/4 collector] {url}")
        product = collect_one(url, out_dir, keyword=row.get("keyword", ""),
                              category=row.get("category", ""), note=row.get("note", ""),
                              api=api)
        print(f"  title: {product.get('title') or '(chưa lấy được)'}")
        print(f"  price: {product.get('price')} | rating: {product.get('rating')} | sold: {product.get('sold')}")
        print(f"  ảnh: {len(product['local_images'])} | lỗi public: {product.get('public_fetch_error') or '-'}")

        print("[2/4 analyzer]")
        analysis = analyze_product(product)
        (out_dir / "analysis.json").write_text(
            json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  source: {analysis.get('analysis_source')}")

        print("[3/4 scriptwriter]")
        for plat in plats:
            script = write_script(product, analysis, plat)
            (out_dir / f"script_{plat}.json").write_text(
                json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  {plat}: {script.get('total_duration_s')}s | {script.get('script_source')}")

        print("[4/4 video]")
        for plat in plats:
            res = assemble(out_dir / f"script_{plat}.json", out_dir / "product.json",
                           out_dir, voice=args.voice, voice_name=args.voice_name,
                           burn_subs=args.burn_subs)
            print(f"  {plat}: video={res.get('video') or '-'} | lỗi={res.get('error') or '-'}"
                  f" | v2={res.get('video_v2') or '-'}"
                  f" | voice_error={res.get('voice_error') or '-'}")
        print(f"\n[done] Output: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
