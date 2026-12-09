import os
import re
import json
import time
import random
import urllib.parse
from datetime import datetime, timezone
import requests
from bs4 import BeautifulSoup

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
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }


def slugify(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9\s-]", "", text.lower()).strip()
    return re.sub(r"[\s-]+", "-", clean)[:70]


def fetch_amazon_suggestions(seed: str) -> list[str]:
    """Menarik kata kunci populer langsung dari Amazon Search Autocomplete."""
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
    """Membersihkan embel-embel Amazon dan memastikan tidak ada angka harga."""
    title = re.sub(r"^Amazon\.com\s*:\s*", "", raw_title, flags=re.IGNORECASE)
    title = re.sub(r"\s*[-|:]\s*Amazon\.com.*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\$\s?\d+(?:[.,]\d+)?", "", title)
    title = re.sub(r"\s+", " ", title).strip()
    return title[:95] if len(title) > 95 else title


def discover_asins_for_keyword(keyword: str, used_asins: set, target_count: int = 5) -> list[dict]:
    """Mengekstrak kode ASIN 10 karakter melalui indeks pencarian publik tanpa scraping amazon.com."""
    query = f'site:amazon.com/dp/ "{keyword}"'
    search_url = "https://html.duckduckgo.com/html/"
    products = []
    seen_in_batch = set()

    try:
        resp = requests.post(
            search_url,
            data={"q": query},
            headers=get_headers(),
            timeout=20,
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        for result in soup.select(".result"):
            link_tag = result.select_one("a.result__a")
            snippet_tag = result.select_one(".result__snippet")
            if not link_tag:
                continue

            href = urllib.parse.unquote(link_tag.get("href", ""))
            asin_match = re.search(r"/dp/([A-Z0-9]{10})(?:[/?&#]|$)", href)
            if not asin_match:
                continue

            asin = asin_match.group(1)
            if asin in used_asins or asin in seen_in_batch:
                continue

            title = clean_product_title(link_tag.get_text(" ", strip=True))
            if len(title) < 12:
                continue

            raw_snippet = snippet_tag.get_text(" ", strip=True) if snippet_tag else ""
            clean_snippet = re.sub(r"\$\s?\d+(?:[.,]\d+)?", "", raw_snippet).strip()
            highlight = (
                clean_snippet[:150] + "..."
                if len(clean_snippet) > 150
                else (clean_snippet or f"Selected for {keyword} setups based on build quality and everyday usability.")
            )

            seen_in_batch.add(asin)
            products.append({
                "asin": asin,
                "title": title,
                "badge": BADGE_LABELS[len(products) % len(BADGE_LABELS)],
                "highlight": highlight,
            })

            if len(products) >= target_count:
                break

    except Exception as exc:
        print(f"[WARN] Pencarian indeks untuk '{keyword}' terkendala: {exc}")

    return products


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
    delay_cfg = config.get("request_delay_seconds", {"min": 3.5, "max": 7.5})

    seeds = [override_niche] if override_niche else config.get("seed_niches", [])
    if not seeds:
        print("[ERROR] Tidak ada seed_niches di config/settings.json.")
        return

    processed_set = set(state.get("processed_keywords", []))
    used_asins_set = set(state.get("used_asins", []))

    # Kumpulkan kandidat kata kunci dari Amazon Autocomplete
    candidate_keywords = []
    random.shuffle(seeds)

    for seed in seeds[:3]:
        prefix = f"{random.choice(INTENT_PREFIXES)}{seed}".strip()
        suggestions = fetch_amazon_suggestions(prefix)
        for kw in suggestions:
            if kw not in processed_set and kw not in candidate_keywords:
                candidate_keywords.append(kw)
        time.sleep(random.uniform(delay_cfg["min"], delay_cfg["max"]))

    if not candidate_keywords:
        candidate_keywords = [s for s in seeds if s not in processed_set]

    created_count = 0
    for keyword in candidate_keywords:
        if created_count >= batch_size:
            break

        print(f"[INFO] Memproses kata kunci: {keyword}")
        products = discover_asins_for_keyword(
            keyword=keyword,
            used_asins=used_asins_set,
            target_count=products_per_bridge,
        )

        # Tandai keyword agar tidak diulang terus-menerus
        processed_set.add(keyword)

        # Minimal 3 produk valid agar halaman bridge layak lolos review Amazon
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
            print(f"[OK] Klaster '{slug}' berhasil dibuat dengan {len(products)} produk ASIN.")
        else:
            print(f"[SKIP] Produk valid ditemukan ({len(products)}) kurang dari batas minimal 3.")

        time.sleep(random.uniform(delay_cfg["min"], delay_cfg["max"]))

    state["processed_keywords"] = list(processed_set)
    state["used_asins"] = list(used_asins_set)
    save_json(STATE_PATH, state)
    print(f"[DONE] Layer 1 selesai. Total klaster baru di antrean: {created_count}")


if __name__ == "__main__":
    run_miner()

