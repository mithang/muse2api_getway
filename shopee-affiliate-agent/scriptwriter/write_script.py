"""Agent 3 — scriptwriter: viết kịch bản video 30-60s (JSON) từ product + analysis.

Mỗi kịch bản: hook 3s, 5 cảnh (scene) với voiceover, on-screen text, ảnh dùng,
CTA gắn link affiliate. Có 4 biến thể theo nền tảng (TikTok / Shopee Video /
YouTube Shorts / Facebook Reels) — cùng nội dung lõi, khác nhịp, độ dài, CTA.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import extract_json, gateway_chat, is_mock_reply

PLATFORMS = {
    "tiktok": {"name": "TikTok", "duration": "30-45s", "style": "nhanh, bắt trend, hook mạnh, chữ to, CTA giỏ hàng"},
    "shopee_video": {"name": "Shopee Video", "duration": "30-60s", "style": "tập trung giá + voucher + link mua, CTA mua ngay"},
    "shorts": {"name": "YouTube Shorts", "duration": "30-60s", "style": "giữ chân bằng thông tin hữu ích, CTA xem link mô tả"},
    "reels": {"name": "Facebook Reels", "duration": "30-45s", "style": "gần gũi, gia đình, CTA bình luận / link bio"},
}

SCRIPT_PROMPT = """Bạn là biên kịch video affiliate Shopee. Viết kịch bản video cho sản phẩm sau, CHỈ trả JSON hợp lệ:

Sản phẩm: {title}
Giá: {price} VND, đánh giá {rating}/5, đã bán {sold}
Điểm bán: {points}
Đối tượng: {audience}
Hook gợi ý: {hooks}
Link affiliate: {affiliate_link}

JSON:
{{
  "title": "tiêu đề video",
  "hook": "câu hook 3 giây đầu",
  "scenes": [
    {{"n": 1, "duration_s": 3, "voiceover": "...", "on_screen": "...", "visual": "ảnh nào / quay gì"}},
    {{"n": 2, "duration_s": 8, "voiceover": "...", "on_screen": "...", "visual": "..."}},
    {{"n": 3, "duration_s": 10, "voiceover": "...", "on_screen": "...", "visual": "..."}},
    {{"n": 4, "duration_s": 8, "voiceover": "...", "on_screen": "...", "visual": "..."}},
    {{"n": 5, "duration_s": 6, "voiceover": "...", "on_screen": "...", "visual": "..."}}
  ],
  "cta": "câu kêu gọi mua kèm link affiliate",
  "total_duration_s": 35
}}
Tổng 30-60 giây, tiếng Việt, không bịa thông số, không hứa hẹn quá mức.
"""


def rule_based_script(product, analysis, platform):
    """Fallback khi gateway mock/lỗi: dựng kịch bản từ analysis + dữ liệu thật."""
    title = product.get("title", "sản phẩm")
    price = product.get("price")
    price_txt = f"{price:,.0f}đ" if isinstance(price, (int, float)) and price else "giá đang sale"
    hooks = analysis.get("hooks") or ["Xem ngay sản phẩm này"]
    points = analysis.get("selling_points") or []
    link = product.get("affiliate_link") or product.get("source_url", "")
    images = product.get("local_images") or []
    def img(i):
        return Path(images[i]).name if i < len(images) else f"img_{i+1:02d}.jpg"
    p = PLATFORMS[platform]
    scenes = [
        {"n": 1, "duration_s": 3, "voiceover": hooks[0],
         "on_screen": hooks[0][:40], "visual": f"Ảnh chính sản phẩm ({img(0)}) — zoom nhẹ"},
        {"n": 2, "duration_s": 8,
         "voiceover": "Vấn đề là chiên rán truyền thống vừa ngấy dầu mỡ, vừa mất thời gian canh bếp.",
         "on_screen": "Chiên truyền thống = nhiều dầu mỡ", "visual": f"Ảnh sản phẩm góc nghiêng ({img(1)})"},
        {"n": 3, "duration_s": 10,
         "voiceover": f"Điểm hay của em này: {'; '.join(points[:2]) if points else title}.",
         "on_screen": points[0][:40] if points else title[:40],
         "visual": f"Ảnh chi tiết / thông số ({img(2)})"},
        {"n": 4, "duration_s": 8,
         "voiceover": (f"Giá hiện tại khoảng {price_txt}, đánh giá {product.get('rating')} sao, đã bán {product.get('sold')} sản phẩm."
                       if isinstance(price, (int, float)) and price and product.get("rating")
                       else "Giá và voucher thay đổi theo từng đợt — bấm link xem giá hiện tại trước khi chốt."),
         "on_screen": f"Giá {price_txt}" if isinstance(price, (int, float)) and price else "Xem giá + voucher trong link",
         "visual": f"Ảnh sản phẩm trong bếp ({img(3)})"},
        {"n": 5, "duration_s": 6,
         "voiceover": "Link mua mình để ở giỏ hàng / mô tả, tranh thủ lúc còn voucher nhé.",
         "on_screen": "Bấm link mua ngay", "visual": f"Ảnh chính + giá ({img(0)})"},
    ]
    total = sum(s["duration_s"] for s in scenes)
    return {
        "platform": platform, "platform_name": p["name"],
        "duration_target": p["duration"], "style": p["style"],
        "title": f"{title[:60]} — {price_txt}",
        "hook": hooks[0], "scenes": scenes,
        "cta": f"Mua ngay qua link affiliate: {link}",
        "affiliate_link": link, "total_duration_s": total,
        "script_source": "rule_based_fallback (gateway mock/lỗi — kịch bản dựng từ analysis + dữ liệu thật, cần duyệt lại trước khi đăng)",
    }


def write_script(product, analysis, platform="tiktok"):
    prompt = SCRIPT_PROMPT.format(
        title=product.get("title", "?"), price=product.get("price", "?"),
        rating=product.get("rating", "?"), sold=product.get("sold", "?"),
        points="; ".join(analysis.get("selling_points") or []),
        audience=analysis.get("target_audience", ""),
        hooks="; ".join(analysis.get("hooks") or []),
        affiliate_link=product.get("affiliate_link") or product.get("source_url", ""),
    )
    res = gateway_chat(prompt)
    if res["error"] or is_mock_reply(res["text"]):
        return rule_based_script(product, analysis, platform)
    parsed = extract_json(res["text"])
    if not parsed or "scenes" not in parsed:
        return rule_based_script(product, analysis, platform)
    parsed["platform"] = platform
    parsed["platform_name"] = PLATFORMS[platform]["name"]
    parsed["duration_target"] = PLATFORMS[platform]["duration"]
    parsed["style"] = PLATFORMS[platform]["style"]
    parsed["affiliate_link"] = product.get("affiliate_link") or product.get("source_url", "")
    parsed["script_source"] = "muse-chat via muse2api gateway"
    return parsed


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Scriptwriter (Agent 3)")
    ap.add_argument("product_json")
    ap.add_argument("analysis_json")
    ap.add_argument("--platforms", default="tiktok,shopee_video,shorts,reels")
    ap.add_argument("--out-dir", default="")
    args = ap.parse_args()
    product = json.loads(Path(args.product_json).read_text(encoding="utf-8"))
    analysis = json.loads(Path(args.analysis_json).read_text(encoding="utf-8"))
    out_dir = Path(args.out_dir) if args.out_dir else Path(args.product_json).parent
    for plat in [p.strip() for p in args.platforms.split(",") if p.strip() in PLATFORMS]:
        script = write_script(product, analysis, plat)
        out = out_dir / f"script_{plat}.json"
        out.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{plat}: {script.get('script_source')} -> {out} ({script.get('total_duration_s')}s)")


if __name__ == "__main__":
    main()
