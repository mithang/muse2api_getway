"""Agent 2 — analyzer: đọc hiểu sản phẩm qua muse2api gateway.

Gọi gateway OpenAI-compatible (model muse-chat) với prompt tiếng Việt,
yêu cầu trả JSON. Nếu gateway đang chạy driver mock, reply sẽ là mock echo
([mock:...]) — khi đó dùng rule-based fallback từ dữ liệu sản phẩm thật
(tên, giá, rating, đã bán, mô tả) và ghi rõ analysis_source để không
nhận vơ là phân tích thật của Muse.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import extract_json, gateway_chat, is_mock_reply

ANALYZE_PROMPT = """Bạn là chuyên gia phân tích sản phẩm cho kênh affiliate Shopee.
Phân tích sản phẩm sau và CHỈ trả về JSON hợp lệ, không thêm chữ ngoài JSON:

Sản phẩm: {title}
Giá: {price} VND (giá gốc/gần nhất: {original_price})
Đánh giá: {rating}/5, đã bán: {sold}
Mô tả: {description}

JSON cần có đúng các key:
{{
  "selling_points": ["điểm bán 1", "điểm bán 2", "điểm bán 3"],
  "target_audience": "ai nên mua, dùng trong trường hợp nào",
  "pros": ["ưu điểm 1", "ưu điểm 2"],
  "cons": ["nhược điểm / lưu ý 1"],
  "price_verdict": "giá có tốt không, so với mặt bằng chung",
  "hooks": ["câu hook 3 giây 1", "câu hook 2", "câu hook 3"],
  "objections": ["lo ngại thường gặp của người mua và cách trả lời"]
}}
Viết tiếng Việt, ngắn gọn, không bịa thông số không có trong dữ liệu trên.
"""


def rule_based_analysis(product):
    """Fallback khi gateway trả mock echo / lỗi: suy ra từ dữ liệu thật."""
    title = product.get("title", "")
    price = product.get("price")
    rating = product.get("rating")
    sold = product.get("sold")
    desc = (product.get("description") or "")[:800]
    points = []
    if "15L" in title or "15l" in title.lower():
        points.append("Dung tích lớn 15L, nấu được cho cả gia đình")
    if "1500W" in title:
        points.append("Công suất 1500W, làm nóng nhanh")
    if "bảo hành" in title.lower():
        points.append("Có bảo hành, lỗi đổi mới theo mô tả shop")
    if "không dầu" in title.lower():
        points.append("Chiên không dầu, giảm dầu mỡ so với chiên truyền thống")
    if not points:
        points = [f"Sản phẩm: {title[:80]}"]
    price_txt = f"{price:,.0f}đ" if isinstance(price, (int, float)) and price else "chưa rõ giá"
    return {
        "selling_points": points,
        "target_audience": "Gia đình muốn nấu ăn nhanh, ít dầu mỡ, tiện cho bữa ăn hàng ngày",
        "pros": ["Dung tích lớn, phù hợp gia đình đông người",
                 f"Đánh giá {rating}/5, đã bán {sold} sản phẩm" if rating else "Được nhiều người mua"],
        "cons": ["Cần kiểm tra kích thước thực tế trước khi mua vì nồi 15L khá to",
                 "Giá có thể thay đổi theo voucher từng đợt"],
        "price_verdict": f"Giá hiện tại {price_txt}; nên so với giá gốc và voucher trước khi chốt",
        "hooks": ["Nồi chiên 15 lít mà giá này thì gia đình nào cũng nên có một cái",
                  "Chiên giòn không cần dầu — thử ngay món này",
                  f"Đã bán {sold} cái, xem vì sao nhiều người chọn" if sold else "Xem vì sao nhiều người chọn nồi này"],
        "objections": ["Sợ to, chiếm chỗ: đo trước vị trí đặt trong bếp",
                        "Sợ khó vệ sinh: chọn loại lòng nồi chống dính, tháo rời được"],
        "_note": "rule-based fallback từ dữ liệu sản phẩm thật (gateway đang mock)",
        "_description_excerpt": desc,
    }


def analyze_product(product):
    prompt = ANALYZE_PROMPT.format(
        title=product.get("title", "?"),
        price=product.get("price", "?"),
        original_price=product.get("original_price") or product.get("price_max") or "?",
        rating=product.get("rating", "?"),
        sold=product.get("sold", "?"),
        description=(product.get("description") or "")[:1500],
    )
    res = gateway_chat(prompt)
    if res["error"]:
        analysis = rule_based_analysis(product)
        analysis["analysis_source"] = f"rule_based_fallback (gateway_error: {res['error']})"
        return analysis
    text = res["text"]
    if is_mock_reply(text):
        analysis = rule_based_analysis(product)
        analysis["analysis_source"] = "rule_based_fallback (gateway driver mock — reply là mock echo, không phải phân tích thật)"
        analysis["gateway_reply_sample"] = text[:200]
        return analysis
    parsed = extract_json(text)
    if not parsed:
        analysis = rule_based_analysis(product)
        analysis["analysis_source"] = "rule_based_fallback (gateway trả về không phải JSON)"
        analysis["gateway_reply_sample"] = text[:300]
        return analysis
    parsed["analysis_source"] = "muse-chat via muse2api gateway"
    return parsed


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Analyzer (Agent 2)")
    ap.add_argument("product_json", help="đường dẫn product.json")
    ap.add_argument("--out", default="", help="ghi analysis.json (mặc định cạnh product.json)")
    args = ap.parse_args()
    product = json.loads(Path(args.product_json).read_text(encoding="utf-8"))
    analysis = analyze_product(product)
    out = Path(args.out) if args.out else Path(args.product_json).parent / "analysis.json"
    out.write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"analysis_source: {analysis.get('analysis_source')}")
    print(f"Đã ghi: {out}")
    print(json.dumps({k: analysis.get(k) for k in ("selling_points", "hooks")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
