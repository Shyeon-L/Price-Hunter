"""
최저가 헌터 — 실시간 에누리 검색 백엔드 (하이브리드)

· GitHub Pages: index.html 이 정적 파일만으로 동작하고, API 가 없으면 offers.json 비교표 모드로 뜬다.
· 이 서버(Render 등): 같은 파일을 그대로 서빙하면서 /api/search 실시간 검색을 함께 제공한다.
· 프론트엔드는 /api/health 를 찔러 보고 실시간 모드로 자동 전환한다.

실행:
    pip install -r requirements.txt
    python app.py            # 기본 포트 8000
    또는  gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 30
"""

import html
import json
import os
import re
import sqlite3
import time
import urllib.parse

import requests
from flask import Flask, Response, jsonify, request, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)

# Render 무료 인스턴스는 파일 시스템이 읽기 전용이라 캐시는 /tmp 에 둔다.
DATA_DIR = os.environ.get("DATA_DIR") or "/tmp"
DB_PATH = os.path.join(DATA_DIR, "price_hunter_cache.sqlite3")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

PRESETS = [
    {"label": "생수 2L", "cat": "식품"},
    {"label": "신라면", "cat": "식품"},
    {"label": "햇반", "cat": "식품"},
    {"label": "닭가슴살", "cat": "식품"},
    {"label": "계란 30구", "cat": "식품"},
    {"label": "우유 900ml", "cat": "식품"},
    {"label": "물티슈", "cat": "생필품"},
    {"label": "세탁세제", "cat": "생필품"},
    {"label": "화장지 30롤", "cat": "생필품"},
    {"label": "에어팟 프로", "cat": "가전"},
]

# ── 캐시 (sqlite, TTL) ──────────────────────────────────────────────


def _get_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, v TEXT NOT NULL, ts INTEGER NOT NULL)"
    )
    return conn


def _cache_get(key: str, ttl: int = 300):
    try:
        with _get_db() as conn:
            row = conn.execute("SELECT v, ts FROM cache WHERE k = ?", (key,)).fetchone()
            if row and (time.time() - row[1]) < ttl:
                return json.loads(row[0])
    except Exception:
        pass
    return None


def _cache_set(key: str, val):
    try:
        with _get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cache (k, v, ts) VALUES (?, ?, ?)",
                (key, json.dumps(val, ensure_ascii=False), int(time.time())),
            )
    except Exception:
        pass


# ── 에누리 파싱 ────────────────────────────────────────────────────


def _parse_unit_prices(raw_html: str) -> dict:
    """검색 결과 HTML 에서 카탈로그별 단위가격(예: 100ml당 22원)을 뽑는다."""
    unit_map = {}
    pattern = re.compile(
        r'href="/catalog/(\d+)"[^>]*>.*?</a></h3>.*?'
        r'<span class="[^"]*unitPrice[^"]*">([^<]+)</span>',
        re.S,
    )
    for m in pattern.finditer(raw_html):
        sku, unit = m.group(1), html.unescape(m.group(2)).strip()
        if sku not in unit_map:
            unit_map[sku] = unit
    return unit_map


def _search_enuri(query: str) -> list:
    cached = _cache_get(f"search:{query}", ttl=300)
    if cached is not None:
        return cached

    url = "https://m.enuri.com/search.jsp?keyword=" + urllib.parse.quote(query)
    r = requests.get(url, headers=HEADERS, timeout=7)
    r.raise_for_status()
    raw = r.text

    unit_map = _parse_unit_prices(raw)
    ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', raw, re.S)

    items = []
    for block in ld_blocks:
        try:
            data = json.loads(block)
        except Exception:
            continue
        if isinstance(data, dict) and data.get("@type") == "ItemList":
            for entry in data.get("itemListElement", [])[:30]:
                prod = entry.get("item", {})
                sku = str(prod.get("sku", "")).strip()
                if not sku:
                    continue
                offers = prod.get("offers") or {}
                rating = prod.get("aggregateRating") or {}
                low_price = offers.get("lowPrice")
                if low_price is None:
                    continue
                try:
                    low_price_int = int(float(low_price))
                except Exception:
                    continue
                items.append(
                    {
                        "sku": sku,
                        "name": html.unescape(str(prod.get("name", ""))).strip(),
                        "price": low_price_int,
                        "offerCount": int(offers.get("offerCount") or 0),
                        "unitPrice": unit_map.get(sku, ""),
                        "rating": rating.get("ratingValue"),
                        "reviewCount": rating.get("reviewCount") or 0,
                        "image": prod.get("image") or "",
                        "url": prod.get("url") or f"https://mobile.enuri.com/catalog/{sku}",
                    }
                )
            break

    _cache_set(f"search:{query}", items)
    return items


def _parse_delivery(text: str) -> int:
    if not text:
        return 0
    t = text.strip()
    if "무료" in t:
        return 0
    nums = re.findall(r"[\d,]+", t)
    if not nums:
        return 0
    try:
        return int(nums[0].replace(",", ""))
    except Exception:
        return 0


def _fetch_detail(sku: str) -> dict:
    if not re.fullmatch(r"\d+", sku):
        return {"offers": [], "error": "invalid_sku"}

    cached = _cache_get(f"detail:{sku}", ttl=300)
    if cached is not None:
        return cached

    url = f"https://mobile.enuri.com/catalog/{sku}"
    r = requests.get(url, headers=HEADERS, timeout=7)
    r.raise_for_status()
    raw = r.text
    unescaped = raw.replace('\\"', '"').replace("\\u0026", "&")

    offers = []
    seen = set()
    pattern = re.compile(
        r'\{"shopCode":"[^"]*","shopName":"([^"]+)","deliveryText":"([^"]*)",'
        r'"plno":"([^"]+)","goodsCode":"[^"]*","price":(\d+).*?'
        r'"bridgePageLink":"(https://[^"]+)"',
        re.S,
    )
    for m in pattern.finditer(unescaped):
        shop, delivery_text, _, price_str, link = (
            m.group(1),
            m.group(2),
            m.group(3),
            m.group(4),
            m.group(5),
        )
        key = (shop, price_str, delivery_text)
        if key in seen:
            continue
        seen.add(key)
        price = int(price_str)
        delivery_fee = _parse_delivery(delivery_text)
        offers.append(
            {
                "shop": shop,
                "price": price,
                "deliveryText": delivery_text or "무료배송",
                "deliveryFee": delivery_fee,
                "total": price + delivery_fee,
                "link": link,
            }
        )

    offers.sort(key=lambda x: (x["total"], x["price"]))
    result = {"sku": sku, "offers": offers[:15], "catalogUrl": url}
    _cache_set(f"detail:{sku}", result)
    return result


# ── 정적 파일 (GitHub Pages 와 동일한 루트 파일) ──────────────────


def _static(name):
    return send_from_directory(BASE_DIR, name)


@app.get("/")
def index():
    return _static("index.html")


@app.get("/index.html")
def index_html():
    return _static("index.html")


@app.get("/offers.json")
def offers():
    return _static("offers.json")


@app.get("/manifest.webmanifest")
def manifest():
    return _static("manifest.webmanifest")


@app.get("/sw.js")
def sw():
    resp = _static("sw.js")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/icon-192.png")
def icon_192():
    return _static("icon-192.png")


@app.get("/icon-512.png")
def icon_512():
    return _static("icon-512.png")


# ── API ───────────────────────────────────────────────────────────


@app.get("/api/health")
def health():
    return jsonify(ok=True, service="price-hunter", source="enuri", version=2)


@app.get("/api/presets")
def presets():
    return jsonify(presets=PRESETS)


@app.get("/api/load")
def load():
    # 준규 님 앱과 같은 경로. 프리셋 + 실시간 가능 여부.
    return jsonify(presets=PRESETS, live=True)


@app.get("/api/search")
def search():
    q = (request.args.get("q") or "").strip()
    sort = (request.args.get("sort") or "popular").strip()
    if not q:
        return jsonify(items=[], query="")
    try:
        items = _search_enuri(q)
        sorted_items = list(items)
        if sort == "low_price":
            sorted_items.sort(key=lambda x: x["price"])
        elif sort == "review":
            sorted_items.sort(key=lambda x: -(int(x.get("reviewCount") or 0)))
        return jsonify(items=sorted_items, query=q, sort=sort)
    except Exception as e:
        return jsonify(items=[], query=q, error=str(e)), 502


@app.get("/api/detail/<sku>")
def detail(sku: str):
    try:
        return jsonify(_fetch_detail(sku))
    except Exception as e:
        return jsonify(sku=sku, offers=[], error=str(e)), 502


@app.get("/api/img")
def proxy_img():
    img_url = (request.args.get("url") or "").strip()
    if not img_url.startswith("https://img.danuri.io/"):
        return Response(status=404)
    try:
        r = requests.get(img_url, headers=HEADERS, timeout=4)
        if r.status_code != 200:
            return Response(status=404)
        ctype = r.headers.get("Content-Type", "image/jpeg")
        return Response(
            r.content,
            mimetype=ctype,
            headers={"Cache-Control": "public, max-age=86400"},
        )
    except Exception:
        return Response(status=404)


@app.after_request
def _cors(resp):
    # GitHub Pages(정적 페이지)에서 Render 백엔드를 직접 부를 수 있도록 허용.
    if request.path.startswith("/api/"):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        resp.headers["Access-Control-Max-Age"] = "86400"
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
