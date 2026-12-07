"""Collector — Agent 1: lấy sản phẩm Shopee Affiliate về.

Hai cách (theo lựa chọn của user):
  A. Shopee Affiliate Open API (GraphQL) — cần SHOPEE_APP_ID / SHOPEE_APP_SECRET
     trong .env. Endpoint: https://open-api.affiliate.shopee.com/graphql
     Docs VN: https://affiliate.shopee.vn/open_api/list
  B. Link-list mode (không cần credential): đọc products.csv, parse shopId/itemId
     từ URL, lấy thông tin public qua Shopee API public / meta tag, tải ảnh về.

Lưu ý: Shopee chặn scrape mạnh. Cách B chỉ là fallback cho v1; cách A (API
chính thức) mới là đường bền. Các API AMS (Affiliate Marketing Solutions)
là phía seller, KHÔNG phải creator affiliate — đừng nhầm.
"""
import csv
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

UA = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
    "Referer": "https://shopee.vn/",
    "X-Requested-With": "XMLHttpRequest",
}

# Session dùng chung (giữ header giống trình duyệt như prototype
# ~/workspace/shopee-affiliate/collector.py).
_session = requests.Session()
_session.headers.update(UA)

# Kết quả nghiên cứu 2026-12-07 (đã verify): endpoint public /api/v4/*
# trả đủ dữ liệu khi gọi từ trình duyệt/IP dân cư, nhưng request trực tiếp
# từ VM (IP datacenter) thường bị HTTP 403. Ảnh CDN cf.shopee.vn/file
# thì VM tải được (200). Public endpoint KHÔNG trả tỷ lệ hoa hồng — hoa hồng
# chỉ có qua Affiliate API GraphQL chính thức.

SHORT_HOSTS = {"s.shopee.vn", "shp.ee", "shope.ee"}


def expand_short_link(url, timeout=15):
    """Mở short link (s.shopee.vn / shp.ee) để lấy URL đầy đủ (theo redirect)."""
    try:
        r = requests.get(url, headers=UA, timeout=timeout, allow_redirects=True)
        return r.url
    except Exception:
        return url


def parse_shopee_url(url):
    """Parse URL Shopee -> (shop_id, item_id) hoặc (None, None).

    Hỗ trợ:
      - https://shopee.vn/<slug>-i.<shopid>.<itemid>
      - https://shopee.vn/product/<shopid>/<itemid>
      - short link s.shopee.vn / shp.ee (được expand trước)
    """
    if not url:
        return None, None
    host = urlparse(url).netloc.lower()
    if host in SHORT_HOSTS:
        url = expand_short_link(url)
    m = re.search(r"-i\.(\d+)\.(\d+)", url)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"/product/(\d+)/(\d+)", url)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


# ---------------- Cách A: Shopee Affiliate Open API (GraphQL) ----------------
PRODUCT_OFFER_QUERY = """
query productOfferV2($itemId: Long, $shopId: Long, $sortType: Int, $page: Int, $limit: Int) {
  productOfferV2(itemId: $itemId, shopId: $shopId, sortType: $sortType, page: $page, limit: $limit) {
    nodes {
      itemId shopId productName priceMin priceMax commissionRate
      imageUrl productLink ratingStar sales offerLink
    }
  }
}
"""

SEARCH_PRODUCT_QUERY = """
query searchProduct($keyword: String, $page: Int, $limit: Int, $sortType: Int) {
  searchProduct(keyword: $keyword, page: $page, limit: $limit, sortType: $sortType) {
    nodes {
      itemId shopId productName priceMin priceMax commissionRate
      imageUrl productLink ratingStar sales offerLink
    }
  }
}
"""

GENERATE_LINK_MUTATION = """
mutation generateShortLink($originUrl: String) {
  generateShortLink(originUrl: $originUrl) { shortLink }
}
"""


class ShopeeAffiliateAPI:
    """Client GraphQL cho Shopee Affiliate Open API.

    Auth: Shopee yêu cầu App-Id/App-Secret theo docs tại
    https://affiliate.shopee.vn/open_api/list (ký request / header theo
    hướng dẫn trong docs khi tạo app). Code này gửi app-id qua header
    `X-App-Id` và app-secret qua `Authorization: Bearer <secret>`; nếu
    Shopee trả 401/403, lỗi sẽ ghi rõ để user đối chiếu lại docs — không
    tự bịa signature.
    """

    def __init__(self, app_id, app_secret,
                 endpoint="https://open-api.affiliate.shopee.com/graphql"):
        self.app_id = app_id
        self.app_secret = app_secret
        self.endpoint = endpoint

    def _post(self, query, variables):
        headers = {
            "Content-Type": "application/json",
            "X-App-Id": self.app_id or "",
            "Authorization": f"Bearer {self.app_secret or ''}",
        }
        r = requests.post(self.endpoint, headers=headers,
                          json={"query": query, "variables": variables},
                          timeout=30)
        return r.status_code, r.json() if r.content else {}

    def product_offer(self, shop_id, item_id):
        return self._post(PRODUCT_OFFER_QUERY,
                          {"itemId": item_id, "shopId": shop_id,
                           "sortType": 1, "page": 1, "limit": 1})

    def search_product(self, keyword, limit=10):
        return self._post(SEARCH_PRODUCT_QUERY,
                          {"keyword": keyword, "page": 1,
                           "limit": limit, "sortType": 1})

    def generate_short_link(self, origin_url):
        return self._post(GENERATE_LINK_MUTATION, {"originUrl": origin_url})


# ---------------- Cách B: public product info (không cần credential) ----------------
def fetch_public_product(shop_id, item_id, timeout=20):
    """Lấy thông tin public của 1 sản phẩm qua Shopee API v4.

    Trả về dict chuẩn hoá hoặc {"error": ...} nếu Shopee chặn/trả lỗi.
    """
    url = "https://shopee.vn/api/v4/item/get"
    try:
        r = _session.get(url, params={"itemid": item_id, "shopid": shop_id},
                         timeout=timeout)
    except Exception as e:
        return {"error": f"request_failed: {e}"}
    if r.status_code != 200:
        return {"error": f"http_{r.status_code}"}
    try:
        data = r.json().get("data") or {}
    except Exception:
        return {"error": "bad_json"}
    if not data:
        return {"error": "empty_data (Shopee có thể đã chặn / yêu cầu cookie)"}
    images = [f"https://cf.shopee.vn/file/{img}" for img in (data.get("images") or [])]
    price = (data.get("price") or 0) / 100000
    price_max = (data.get("price_max") or 0) / 100000
    price_min = (data.get("price_min") or 0) / 100000
    return {
        "shop_id": shop_id, "item_id": item_id,
        "title": data.get("name", ""),
        "description": data.get("description", ""),
        "price": price or price_min, "price_min": price_min, "price_max": price_max,
        "original_price": (data.get("historical_sold") is not None and price_max) or price,
        "discount": data.get("discount") or "",
        "rating": data.get("item_rating", {}).get("rating_star"),
        "sold": data.get("historical_sold"),
        "shop_name": (data.get("shop_location") or ""),
        "images": images,
        "attributes": [{"name": a.get("name"), "value": a.get("value")}
                       for a in (data.get("attributes") or [])],
        "categories": [c.get("display_name") for c in (data.get("categories") or [])],
        "stock": data.get("stock"),
        "source": "shopee_public_api_v4",
    }


def search_products(keyword, limit=10):
    """Tìm sản phẩm theo từ khóa qua /api/v4/search/search_items (public)."""
    from urllib.parse import quote
    url = ("https://shopee.vn/api/v4/search/search_items"
           f"?by=relevancy&keyword={quote(keyword)}&limit={limit}"
           "&newest=0&order=desc&page_type=search&scenario=PAGE_GLOBAL_SEARCH&version=2")
    try:
        r = _session.get(url, timeout=20)
    except Exception as e:
        return {"error": f"request_failed: {e}"}
    if r.status_code != 200:
        return {"error": f"http_{r.status_code}"}
    items = (r.json().get("items") or [])
    out = []
    for it in items:
        b = it.get("item_basic") or {}
        out.append({"shop_id": b.get("shopid"), "item_id": b.get("itemid"),
                    "title": b.get("name"),
                    "price": (b.get("price") or 0) / 100000,
                    "price_min": (b.get("price_min") or 0) / 100000,
                    "price_max": (b.get("price_max") or 0) / 100000,
                    "rating": (b.get("item_rating") or {}).get("rating_star"),
                    "sold": b.get("historical_sold"),
                    "shop_name": b.get("shop_name") or "",
                    "images": [f"https://cf.shopee.vn/file/{b.get('image')}"] if b.get("image") else [],
                    "source_url": f"https://shopee.vn/{quote(b.get('name') or 'san-pham')}-i.{b.get('shopid')}.{b.get('itemid')}"})
    return {"results": out, "count": len(out)}


def fetch_meta_fallback(url, timeout=20):
    """Fallback: đọc og:title / og:image / og:description từ trang sản phẩm."""
    try:
        r = requests.get(url, headers=UA, timeout=timeout)
    except Exception as e:
        return {"error": f"request_failed: {e}"}
    html = r.text
    def meta(prop):
        m = re.search(rf'<meta[^>]+property="{prop}"[^>]+content="([^"]+)"', html)
        return m.group(1) if m else ""
    title = meta("og:title")
    if not title:
        return {"error": "no_og_title (Shopee chặn bot / trang yêu cầu JS)"}
    return {"title": title, "description": meta("og:description"),
            "images": [meta("og:image")] if meta("og:image") else [],
            "source": "og_meta_fallback"}


def download_images(product, out_dir, limit=6):
    """Tải ảnh sản phẩm về out_dir/images, trả về list đường dẫn local."""
    out_dir = Path(out_dir)
    img_dir = out_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for i, img_url in enumerate((product.get("images") or [])[:limit]):
        if not img_url:
            continue
        ext = ".jpg"
        fname = f"img_{i+1:02d}{ext}"
        dest = img_dir / fname
        try:
            r = requests.get(img_url, headers=UA, timeout=30)
            if r.status_code == 200 and len(r.content) > 1000:
                dest.write_bytes(r.content)
                saved.append(str(dest))
        except Exception:
            continue
        time.sleep(0.3)
    return saved


def collect_one(url, out_dir, keyword="", category="", note="",
                api: ShopeeAffiliateAPI | None = None):
    """Thu thập 1 sản phẩm -> ghi product.json + ảnh vào out_dir. Trả về dict."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shop_id, item_id = parse_shopee_url(url)
    product = {"source_url": url, "keyword": keyword, "category": category,
               "note": note, "shop_id": shop_id, "item_id": item_id,
               "affiliate_link": "", "commission_rate": None}

    if shop_id and item_id:
        pub = fetch_public_product(shop_id, item_id)
        if "error" in pub:
            product["public_fetch_error"] = pub["error"]
            fb = fetch_meta_fallback(url)
            if "error" not in fb:
                product.update(fb)
            else:
                product["meta_fetch_error"] = fb["error"]
        else:
            product.update(pub)
    else:
        product["public_fetch_error"] = "cannot_parse_shop_item_id_from_url"

    # Cách A: nếu có API credential, bổ sung offer/commission + link affiliate
    if api and api.app_id and shop_id and item_id:
        try:
            status, data = api.product_offer(shop_id, item_id)
            product["api_status"] = status
            nodes = (data.get("data") or {}).get("productOfferV2", {}).get("nodes") or []
            if nodes:
                n = nodes[0]
                product["commission_rate"] = n.get("commissionRate")
                product["affiliate_link"] = n.get("offerLink") or ""
                product["api_product"] = n
            elif data.get("errors"):
                product["api_error"] = str(data["errors"])[:500]
        except Exception as e:
            product["api_error"] = str(e)[:300]

    product["local_images"] = download_images(product, out_dir)
    (out_dir / "product.json").write_text(
        json.dumps(product, ensure_ascii=False, indent=2), encoding="utf-8")
    return product


def read_products_csv(csv_path):
    with open(csv_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
