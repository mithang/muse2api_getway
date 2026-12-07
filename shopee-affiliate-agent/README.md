# Shopee Affiliate Multi-Agent — v1

Hệ thống 4 agent chạy nối tiếp, biến 1 link / từ khóa Shopee thành video
affiliate dọc 9:16 cho TikTok, Shopee Video, YouTube Shorts, Facebook Reels.

```
products.csv / --url
      │  (1) collector
      ▼
product.json + ảnh            ← Shopee Affiliate Open API (có key)
      │  (2) analyzer          ← hoặc link-list public (không key)
      ▼
analysis.json                 ← muse2api gateway (muse-chat)
      │  (3) scriptwriter
      ▼
script_{tiktok,shopee_video,shorts,reels}.json
      │  (4) video (ffmpeg)
      ▼
video_{platform}.mp4 (1080x1920) + .srt + .tts.txt + .shot_list.md
```

## 1. Cài đặt

```bash
cd ~/workspace/shopee-affiliate-agent
pip install -r requirements.txt   # chỉ cần requests
cp .env.example .env              # điền key sau (không commit .env)
ffmpeg -version                   # VM đã có ffmpeg 8.1.2
```

## 2. Chạy thử 1 sản phẩm (không cần credential)

```bash
# Dùng link trong products.csv (mặc định: nồi chiên không dầu Camel 15L)
python3 run_pipeline.py --csv products.csv --index 0

# Hoặc 1 link bất kỳ:
python3 run_pipeline.py --url "https://shopee.vn/...-i.<shopid>.<itemid>"

# Chỉ 1-2 nền tảng:
python3 run_pipeline.py --url "..." --platforms tiktok,shorts
```

Chạy từng agent riêng:

```bash
python3 collector/collect.py --csv products.csv --index 0
python3 analyzer/analyze.py data/products/item_XXX/product.json
python3 scriptwriter/write_script.py data/products/item_XXX/product.json data/products/item_XXX/analysis.json
python3 video/assemble.py data/products/item_XXX/script_tiktok.json data/products/item_XXX/product.json --out-dir data/products/item_XXX
```

## 3. Hai cách lấy sản phẩm

### Cách A — Shopee Affiliate Open API (đường bền, nên dùng)
1. Đăng ký chương trình Shopee Affiliate, vào
   https://affiliate.shopee.vn/open_api/list tạo app lấy **App-Id** và
   **App-Secret**.
2. Điền vào `.env`:
   ```
   SHOPEE_APP_ID=...
   SHOPEE_APP_SECRET=...
   SHOPEE_AFFILIATE_ENDPOINT=https://open-api.affiliate.shopee.com/graphql
   ```
3. Collector sẽ gọi GraphQL `productOfferV2` / `searchProduct` /
   `generateShortLink` để lấy **tỷ lệ hoa hồng + link affiliate thật**.
   Lưu ý: cách ký request/header chính xác phải đối chiếu docs trên trang
   trên khi tạo app — code hiện gửi `X-App-Id` + `Authorization: Bearer`,
   nếu Shopee trả 401/403 thì kiểm tra lại docs, không tự bịa signature.

### Cách B — Link-list (không cần credential, v1)
- Đưa link sản phẩm vào `products.csv` (cột `url,keyword,category,note`).
- Hỗ trợ cả short link `s.shopee.vn` / `shp.ee` (tự expand theo redirect).
- Collector parse `shopId/itemId`, lấy thông tin public qua
  `shopee.vn/api/v4/item/get` (+ fallback đọc `og:title/og:image`).
- **Không lấy được hoa hồng và link affiliate** bằng cách này.

## 4. Giới hạn đã kiểm chứng (v1, 2026-12-07)

| Vấn đề | Kết quả test |
|---|---|
| Public API `/api/v4/item/get` gọi trực tiếp từ VM | **HTTP 403** — Shopee chặn IP datacenter. Chạy từ IP dân cư / máy Mac thì được (đã verify qua trình duyệt). |
| Fallback `og:meta` từ VM | Được: lấy được tiêu đề + mô tả + 1 ảnh (437 KB, 770×770). Nhưng **không có giá, rating, số đã bán**. |
| Ảnh CDN (`cf.shopee.vn` / `down-vn.img.susercontent.com`) | Tải được từ VM (200). |
| Gateway muse2api trên VM | Đang chạy driver **mock** → analyzer/scriptwriter phát hiện mock echo và dùng **rule-based fallback** từ dữ liệu thật, ghi rõ `analysis_source` / `script_source`. Muốn phân tích/kịch bản thật cần gateway có tài khoản Muse thật (driver browser). |
| Video ffmpeg | Được thật: 1080×1920, H.264, 35s, ~1 MB. Render ~40s/video trên VM (chậm). Video v1 **chưa có giọng đọc** — chỉ có ảnh + file `.tts.txt` và `.srt` để đọc/đăng kèm. |
| **Giọng đọc TTS (v2, 2026-12-07)** | Code đã tích hợp xong (`video/voiceover.py`, giọng `vi-VN-HoaiMyNeural`, đã verify tồn tại qua `edge-tts --list-voices`). **Nhưng trên VM này chưa tổng hợp được giọng thật**: endpoint synthesize của Microsoft bị egress policy chặn — `HTTP 403, X-Hatch-Policy: sentinel-policy, detail "proactivity_read_only_preparation"` (websocket `wss://speech.platform.bing.com/.../edge/v1`); fallback gTTS cũng 403 từ `translate.google.com`. Vì vậy `video_tiktok_v2.mp4` **chưa được tạo** — không tạo audio giả. Chạy lại ở nơi Microsoft TTS reachable (máy Mac / phiên foreground) là có video có giọng. Chi tiết chạy xem mục 5.3. |
| 1 ảnh duy nhất | 4 video nền tảng giống nhau về hình (mỗi cảnh dùng lại ảnh đó). Muốn mỗi cảnh khác nhau cần nhiều ảnh — chỉ có khi public API không bị chặn hoặc dùng Affiliate API. |

## 5. Cần user cung cấp để chạy thật

1. **Shopee Affiliate App-Id / App-Secret** (cách A) — để có hoa hồng +
   link affiliate thật. Chưa có thì vẫn chạy được cách B.
2. **Tài khoản Muse thật cho gateway** (driver browser + cookies) — để
   analyzer/scriptwriter viết thật thay vì fallback. Không có thì pipeline
   vẫn chạy nhưng nội dung là mẫu theo quy tắc.
3. **Giọng đọc (TTS) — v2 đã tích hợp, chờ mạng cho phép.** Cài đặt:
   ```bash
   python3 -m venv .venv-tts
   .venv-tts/bin/pip install edge-tts   # Microsoft TTS miễn phí, không cần key
   .venv-tts/bin/edge-tts --list-voices | grep vi-VN   # vi-VN-HoaiMyNeural (nữ), vi-VN-NamMinhNeural (nam)
   ```
   Chạy (giữ nguyên file v1 câm, xuất thêm `video_{platform}_v2.mp4`):
   ```bash
   python3 run_pipeline.py --csv products.csv --index 0 --voice [--burn-subs]
   # hoặc chỉ 1 video đã có sẵn:
   .venv-tts/bin/python video/assemble.py data/products/item_XXX/script_tiktok.json \
       data/products/item_XXX/product.json --out-dir data/products/item_XXX --voice --burn-subs
   ```
   Cơ chế: tổng hợp riêng từng scene → vừa đúng `duration_s` bằng pad / tăng
   tốc tối đa ×1.25 / cắt (ghi warning, không kéo giãn quá đà) → nối thành 1
   track → mux AAC vào video. Tuỳ chọn `--burn-subs` burn-in phụ đề bằng
   libass + font Noto Sans Bold (có tiếng Việt). Trên VM này module tự xử lý
   CA của egress proxy + proxy cho websocket (xem `video/voiceover.py`), nhưng
   endpoint synthesize vẫn bị policy chặn (mục 4) nên v2 chưa có file thật
   trên VM — chạy trên Mac hoặc phiên foreground để tạo `video_tiktok_v2.mp4`.
4. **Đăng video** — v1 chỉ xuất file MP4, chưa tự đăng TikTok/Shopee Video/
   Shorts/Reels (cần tài khoản + API từng nền tảng, làm ở v2).

## 6. Cấu trúc

```
common.py                  đọc .env, gọi gateway (key đọc từ data/api_key, không in/log)
collector/shopee_api.py    parse URL, GraphQL client, public API, tải ảnh
collector/collect.py       CLI agent 1
analyzer/analyze.py        CLI agent 2 (prompt tiếng Việt)
scriptwriter/write_script.py  CLI agent 3, 4 biến thể nền tảng
video/assemble.py          CLI agent 4 (ffmpeg 9:16, SRT, TTS text, shot list)
video/voiceover.py         v2: edge-tts từng scene + fit duration + mux + burn subs
.venv-tts/                 venv riêng cho edge-tts (đã gitignore)
run_pipeline.py            chạy cả 4 agent
products.csv               link-list mẫu
data/products/item_*/      output từng sản phẩm (đã gitignore)
```

## 7. Lưu ý khi đăng

- Không bịa giá / thông số / đánh giá không có trong dữ liệu.
- Ghi rõ link affiliate (mô tả/giỏ hàng) theo quy định từng nền tảng.
- Ảnh lấy từ Shopee chỉ dùng để làm video affiliate cho chính sản phẩm đó.
