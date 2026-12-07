"""Hàm dùng chung: đọc .env (không cần python-dotenv), gọi muse2api gateway."""
import json
import os
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


def load_dotenv(path=None):
    """Đọc file .env dạng KEY=VALUE vào os.environ (không ghi đè biến đã có)."""
    p = Path(path) if path else PROJECT_ROOT / ".env"
    if not p.exists():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        out[k] = v
        os.environ.setdefault(k, v)
    return out


def gateway_api_key():
    """Đọc API key gateway: ưu tiên env MUSE2API_API_KEY, sau đó file data/api_key.

    KHÔNG in/log giá trị key ở bất cứ đâu.
    """
    key = os.environ.get("MUSE2API_API_KEY")
    if key:
        return key
    key_file = Path.home() / "workspace" / "muse2api_getway" / "data" / "api_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    return ""


def gateway_chat(prompt, model=None, base_url=None, timeout=120):
    """Gọi gateway muse2api (OpenAI-compatible) -> trả về text của reply.

    Trả về dict {"text": ..., "raw": ..., "error": ...}.
    Gateway trên VM đang chạy driver mock nên reply có thể là mock echo
    bắt đầu bằng [mock:...] — caller phải tự phát hiện và ghi rõ nguồn.
    """
    import requests

    load_dotenv()
    base = (base_url or os.environ.get("MUSE2API_BASE_URL")
            or "http://127.0.0.1:18610/v1").rstrip("/")
    model = model or os.environ.get("MUSE2API_MODEL") or "muse-chat"
    key = gateway_api_key()
    if not key:
        return {"text": "", "raw": None, "error": "no_gateway_api_key"}
    try:
        r = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"model": model,
                  "messages": [{"role": "user", "content": prompt}],
                  "temperature": 0.7},
            timeout=timeout,
        )
    except Exception as e:  # gateway chết / không tới được
        return {"text": "", "raw": None, "error": f"gateway_unreachable: {e}"}
    if r.status_code != 200:
        return {"text": "", "raw": None, "error": f"gateway_http_{r.status_code}"}
    try:
        data = r.json()
        text = data["choices"][0]["message"]["content"]
    except Exception as e:
        return {"text": "", "raw": None, "error": f"gateway_bad_response: {e}"}
    return {"text": text, "raw": data, "error": None}


def extract_json(text):
    """Lấy object JSON đầu tiên trong text (cho phép LLM trả kèm chữ)."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def is_mock_reply(text):
    return bool(text) and text.strip().startswith("[mock:")
