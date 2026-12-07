"""CLI cho Agent 1 (collector)."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collector.shopee_api import (ShopeeAffiliateAPI, collect_one,
                                  read_products_csv)
from common import load_dotenv

load_dotenv()


def make_api():
    app_id = os.environ.get("SHOPEE_APP_ID", "")
    secret = os.environ.get("SHOPEE_APP_SECRET", "")
    endpoint = os.environ.get("SHOPEE_AFFILIATE_ENDPOINT",
                              "https://open-api.affiliate.shopee.com/graphql")
    if app_id and secret:
        return ShopeeAffiliateAPI(app_id, secret, endpoint)
    return None


def main():
    ap = argparse.ArgumentParser(description="Shopee Affiliate collector (Agent 1)")
    ap.add_argument("--url", help="1 link sản phẩm Shopee")
    ap.add_argument("--csv", default="products.csv", help="file CSV link-list")
    ap.add_argument("--out", default="data/products", help="thư mục output")
    ap.add_argument("--index", type=int, default=0, help="dòng CSV để chạy (mặc định 0)")
    args = ap.parse_args()

    api = make_api()
    print(f"API mode: {'Shopee Affiliate Open API' if api else 'link-list (không credential)'}")

    rows = []
    if args.url:
        rows = [{"url": args.url, "keyword": "", "category": "", "note": "cli --url"}]
    else:
        rows = read_products_csv(args.csv)
        if not rows:
            print("CSV trống."); return 1
        rows = [rows[args.index]]

    for row in rows:
        url = (row.get("url") or "").strip()
        slug = f"{row.get('keyword') or 'product'}".strip()
        out_dir = Path(args.out) / f"item_{hashlib.md5(url.encode()).hexdigest()[:8]}"
        product = collect_one(url, out_dir, keyword=row.get("keyword", ""),
                              category=row.get("category", ""), note=row.get("note", ""),
                              api=api)
        print(json.dumps({k: product.get(k) for k in
                          ("title", "price", "rating", "sold", "shop_id", "item_id",
                           "commission_rate", "affiliate_link", "public_fetch_error",
                           "api_error")}, ensure_ascii=False, indent=2))
        print(f"Ảnh đã tải: {len(product['local_images'])} -> {out_dir}")
        print(f"product.json: {out_dir / 'product.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
