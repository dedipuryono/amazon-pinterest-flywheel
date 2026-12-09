import os
import re
import json
import time
import random
import urllib.parse
from datetime import datetime, timezone
import requests

CONFIG_PATH = "config/settings.json"
STATE_PATH = "data/state.json"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
]

INTENT_PREFIXES = [
    "best ",
    "top rated ",
    "ergonomic ",
    "minimalist ",
    "compact ",
]

BADGE_LABELS = [
    "Top Pick",
    "Best Value",
    "Editor Choice",
    "Compact Design",
    "Popular Choice",
    "Daily Essential",
]


def load_json(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def get_headers() -> dict:
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }


def slugify(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9\s-]", "", text.lower()).strip()
    return re.sub(r"[\s-]+", "-", clean)[:70]


def fetch_amazon_suggestions(seed: str) -> list[str]:
    """Menarik kata kunci populer dari Amazon Search Autocomplete."""
    url = "https://completion.amazon.com/api/2017/suggestions"
    params = {
        "mid": "ATVPDKIKX0DER",
        "alias": "aps",
        "prefix": seed,
    }
    try:
        resp = requests.get(url, params=params, headers=get_headers(), timeout=15)
        resp.raise_for_status()
        payload = resp.json()
        suggestions = [
            item.get("value", "").strip().lower()
            for item in payload.get("suggestions", [])
            if item.get("value")
        ]
        return list(dict.fromkeys(suggestions))
    except Exception as exc:
        print(f"[WARN] Gagal mengambil saran kata kunci untuk '{seed}': {exc}")
        return []


def clean_product_title(raw_title: str) -> str:
    """Membersihkan awalan/akhiran Amazon dan menghapus nominal harga statis."""
    title = re.sub(r"^Amazon\.com\s*:\s*", "", raw_title, flags=re.IGNORECASE)
    title = re.sub(r"\s*[-|:]\s*Amazon\.com.*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s*:\s*(?:Home & Kitchen|Office Products|Electronics|Industrial & Scientific|Tools & Home Improvement).*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\$\s?\d+(?:[.,]\d+)?", "", title)
    title = re.sub(r"\s+", " ", title).strip(" -:|")
    return title[:95] if len(title) > 95 else title


def clean_snippet_text(raw_snippet: str, keyword: str) -> str:
    """Membersihkan deskripsi cuplikan Google agar bebas angka harga dan rapi."""
    text = raw_snippet.replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\$\s?\d+(?:[.,]\d+)?", "", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\s*out of\s*5\s*stars\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 35:
        return f"Selected for {keyword} setups based on practical build quality and everyday usability."
    return (text[:155] + "...") if len(text) > 155 else text


def discover_asins_via_google_cse(
    keyword: str,
    used_asins: set,
    api_key: str,
    cx: str,
    target_count: int = 5,
) -> tuple[list[dict], bool]:
    """
    Mengekstrak kode ASIN 10 karakter melalui Google Custom Search JSON API.
    Mengembalikan tuple: (daftar_produk, lanjutkan_eksekusi_batch).
    """
    endpoint = "https://www.googleapis.com/customsearch/v1"
    params = {
        "key": api_key,
        "cx": cx,
        "q": f"site:amazon.com/dp/ {keyword}",
        "num": 10,
        "gl": "us",
        "hl": "en",
    }

    products = []
    seen_in_batch = set()

    try:
        resp = requests.get(endpoint, params=params, timeout=20)
        if resp.status_code in (403, 429):
            print(f"[ERROR] Google CSE API dibatasi atau kuota harian habis (HTTP {resp.status_code}): {resp.text[:200]}")
            return [], False

        resp.raise_for_status()
        data = resp.json()
        items = data.get("items", [])

        for item in items:
            link = urllib.parse.unquote(item.get("link", ""))
            asin_match = re.search(r"/dp/([A-Z0-9]{10})(?:[/?&#]|$)", link)
            if not asin_match:
                continue

            asin = asin_match.group(1)
            if asin in used_asins or asin in seen_in_batch:
                continue

            raw_title = item.get("title", "")
            title = clean_product_title(raw_title)
            if len(title) < 12:
                continue

            raw_snippet = item.get("snippet", "")
            highlight = clean_snippet_text(raw_snippet, keyword)

            seen_in_batch.add(asin)
            products.append({
                "asin": asin,
                "title": title,
                "badge": BADGE_LABELS[len(products) % len(BADGE_LABELS)],
                "highlight": highlight,
            })

            if len(products) >= target_count:
                break

        return products, True

    except Exception as exc:
        print(f"[WARN] Permintaan Google CSE untuk '{keyword}' gagal: {exc}")
        return [], True


def build_hook_title(keyword: str, count: int) -> str:
    clean_kw = keyword.title()
    templates = [
        f"{count} Smart {clean_kw} Upgrades Worth Checking Out",
        f"Top {count} {clean_kw} Picks for a Cleaner Setup",
        f"{count} Practical {clean_kw} Ideas to Elevate Your Space",
        f"Curated Guide: {count} Best {clean_kw} Finds",
    ]
    return random.choice(templates)


def run_miner() -> None:
    api_key = os.getenv("GOOGLE_CSE_API_KEY", "").strip()
    cx = os.getenv("GOOGLE_CSE_CX", "").strip()

    if not api_key or not cx:
        print("[ERROR] Secret GOOGLE_CSE_API_KEY atau GOOGLE_CSE_CX belum diatur di GitHub Secrets.")
        return

    config = load_json(CONFIG_PATH, {})
    state = load_json(STATE_PATH, {
        "processed_keywords": [],
        "used_asins": [],
        "queued_clusters": [],
        "published_items": [],
    })
    state.setdefault("queued_clusters", [])

    batch_size = int(os.getenv("BATCH_SIZE", "8"))
    override_niche = os.getenv("OVERRIDE_NICHE", "").strip()
    products_per_bridge = int(config.get("products_per_bridge", 5))
    delay_cfg = config.get("request_delay_seconds", {"min": 1.5, "max": 3.5})

    seeds = [override_niche] if override_niche else config.get("seed_niches", [])
    if not seeds:
        print("[ERROR] Tidak ada seed_niches di config/settings.json.")
        return

    processed_set = set(state.get("processed_keywords", []))
    used_asins_set = set(state.get("used_asins", []))

    # 1. Kumpulkan kandidat kata kunci dari Amazon Autocomplete
    candidate_keywords = []
    shuffled_seeds = list(seeds)
    random.shuffle(shuffled_seeds)

    for seed in shuffled_seeds[:4]:
        prefix = f"{random.choice(INTENT_PREFIXES)}{seed}".strip()
        suggestions = fetch_amazon_suggestions(prefix)
        for kw in suggestions:
            if kw not in processed_set and kw not in candidate_keywords:
                candidate_keywords.append(kw)
        time.sleep(random.uniform(1.0, 2.5))

    # Sertakan seed dasar sebagai cadangan jika saran autocomplete sudah terpakai semua
    for seed in shuffled_seeds:
        if seed.lower() not in processed_set and seed.lower() not in candidate_keywords:
            candidate_keywords.append(seed.lower())

    created_count = 0
    for keyword in candidate_keywords:
        if created_count >= batch_size:
            break

        print(f"[INFO] Mencari ASIN via Google CSE untuk: '{keyword}'")
        products, can_continue = discover_asins_via_google_cse(
            keyword=keyword,
            used_asins=used_asins_set,
            api_key=api_key,
            cx=cx,
            target_count=products_per_bridge,
        )

        if not can_continue:
            print("[STOP] Eksekusi dihentikan sementara karena batas API Google CSE.")
            break

        processed_set.add(keyword)

        # Minimal 3 produk valid agar halaman bridge layak lolos peninjauan Amazon
        if len(products) >= 3:
            slug = f"{slugify(keyword)}-{int(time.time()) % 10000}"
            cluster = {
                "slug": slug,
                "keyword": keyword,
                "hook_title": build_hook_title(keyword, len(products)),
                "products": products,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "pin_rendered": False,
                "site_built": False,
            }
            state["queued_clusters"].append(cluster)
            for p in products:
                used_asins_set.add(p["asin"])

            created_count += 1
            print(f"[OK] Klaster '{slug}' berhasil dibuat ({len(products)} ASIN valid).")
        else:
            print(f"[SKIP] ASIN valid ditemukan ({len(products)}) kurang dari batas minimal 3.")

        time.sleep(random.uniform(delay_cfg.get("min", 1.5), delay_cfg.get("max", 3.5)))

    state["processed_keywords"] = list(processed_set)
    state["used_asins"] = list(used_asins_set)
    save_json(STATE_PATH, state)
    print(f"[DONE] Layer 1 selesai. Total klaster baru di antrean: {created_count}")


if __name__ == "__main__":
    run_miner()
