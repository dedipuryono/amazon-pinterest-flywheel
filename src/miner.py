import os
import re
import sys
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
]

INTENT_PREFIXES = [
    "best ",
    "top ",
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
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "application/json",
    }
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        payload = resp.json()
        suggestions = [
            item.get("value", "").strip().lower()
            for item in payload.get("suggestions", [])
            if item.get("value")
        ]
        return list(dict.fromkeys(suggestions))
    except Exception as exc:
        print(f"[WARN] Gagal mengambil autocomplete untuk '{seed}': {exc}")
        return []


def clean_product_title(raw_title: str) -> str:
    """Membersihkan embel-embel Amazon dan menghapus nominal harga."""
    title = re.sub(r"^Amazon\.com\s*:\s*", "", raw_title, flags=re.IGNORECASE)
    title = re.sub(r"\s*[-|:]\s*Amazon\.com.*$", "", title, flags=re.IGNORECASE)
    title = re.sub(
        r"\s*:\s*(?:Home & Kitchen|Office Products|Electronics|Industrial & Scientific|Tools & Home Improvement).*$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    title = re.sub(r"\$\s?\d+(?:[.,]\d+)?", "", title)
    title = re.sub(r"\s+", " ", title).strip(" -:|")
    return title[:95] if len(title) > 95 else title


def clean_snippet_text(raw_snippet: str, keyword: str) -> str:
    text = raw_snippet.replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\$\s?\d+(?:[.,]\d+)?", "", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\s*out of\s*5\s*stars\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 35:
        return f"Selected for {keyword} setups based on practical build quality and everyday usability."
    return (text[:155] + "...") if len(text) > 155 else text


def execute_cse_request(query_str: str, api_key: str, cx: str) -> tuple[list[dict], bool]:
    endpoint = "https://www.googleapis.com/customsearch/v1"
    params = {
        "key": api_key,
        "cx": cx,
        "q": query_str,
        "num": 10,
        "gl": "us",
        "hl": "en",
    }
    resp = requests.get(endpoint, params=params, timeout=20)
    if resp.status_code != 200:
        print(f"[ERROR] Google CSE HTTP {resp.status_code}: {resp.text[:350]}")
        return [], False

    data = resp.json()
    items = data.get("items", [])
    print(f"[DEBUG] Kueri '{query_str}' -> {len(items)} hasil mentah")
    return items, True


def query_google_cse(
    search_term: str,
    used_asins: set,
    api_key: str,
    cx: str,
    max_items: int = 5,
) -> tuple[list[dict], bool]:
    """Mengambil produk ber-ASIN valid melalui Google Custom Search JSON API."""
    found = []
    seen_local = set()

    queries = [
        f"site:amazon.com inurl:dp {search_term}",
        f"site:amazon.com {search_term}",
    ]

    try:
        for q_str in queries:
            if len(found) >= max_items:
                break

            items, ok = execute_cse_request(q_str, api_key, cx)
            if not ok:
                return [], False

            for item in items:
                link = urllib.parse.unquote(item.get("link", ""))
                asin_match = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?&#]|$)", link)
                if not asin_match:
                    continue

                asin = asin_match.group(1)
                if asin in used_asins or asin in seen_local:
                    continue

                title = clean_product_title(item.get("title", ""))
                if len(title) < 10:
                    continue

                highlight = clean_snippet_text(item.get("snippet", ""), search_term)
                seen_local.add(asin)
                found.append({
                    "asin": asin,
                    "title": title,
                    "badge": BADGE_LABELS[len(found) % len(BADGE_LABELS)],
                    "highlight": highlight,
                })

                if len(found) >= max_items:
                    break

            if found:
                break

        return found, True

    except Exception as exc:
        print(f"[WARN] Exception Google CSE untuk '{search_term}': {exc}")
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
        print("[ERROR] GOOGLE_CSE_API_KEY atau GOOGLE_CSE_CX kosong! Periksa GitHub Secrets dan daily_run.yml.")
        sys.exit(1)

    config = load_json(CONFIG_PATH, {})
    state = load_json(STATE_PATH, {
        "processed_keywords": [],
        "used_asins": [],
        "queued_clusters": [],
        "published_items": [],
    })
    state.setdefault("queued_clusters", [])
    state.setdefault("published_items", [])

    if not state["published_items"] and not state["queued_clusters"]:
        state["processed_keywords"] = []

    batch_size = int(os.getenv("BATCH_SIZE", "8"))
    override_niche = os.getenv("OVERRIDE_NICHE", "").strip()
    products_per_bridge = int(config.get("products_per_bridge", 5))

    seeds = [override_niche] if override_niche else config.get("seed_niches", [])
    if not seeds:
        print("[ERROR] Tidak ada seed_niches di config/settings.json.")
        sys.exit(1)

    processed_set = set(state.get("processed_keywords", []))
    used_asins_set = set(state.get("used_asins", []))

    shuffled_seeds = list(seeds)
    random.shuffle(shuffled_seeds)

    created_count = 0
    for seed in shuffled_seeds:
        if created_count >= batch_size:
            break

        prefix = f"{random.choice(INTENT_PREFIXES)}{seed}".strip()
        suggestions = fetch_amazon_suggestions(prefix)
        search_pool = [seed.lower()] + [s for s in suggestions if s not in processed_set][:3]

        collected_products = []
        chosen_keyword = seed.lower()

        for term in search_pool:
            if len(collected_products) >= products_per_bridge:
                break

            needed = products_per_bridge - len(collected_products)
            batch_items, can_continue = query_google_cse(
                search_term=term,
                used_asins=used_asins_set,
                api_key=api_key,
                cx=cx,
                max_items=needed,
            )

            if not can_continue:
                save_json(STATE_PATH, state)
                sys.exit(1)

            for prod in batch_items:
                prod["badge"] = BADGE_LABELS[len(collected_products) % len(BADGE_LABELS)]
                collected_products.append(prod)
                used_asins_set.add(prod["asin"])

            if batch_items and term != seed.lower():
                chosen_keyword = term

            time.sleep(random.uniform(1.2, 2.5))

        if len(collected_products) >= 3:
            slug = f"{slugify(chosen_keyword)}-{int(time.time()) % 10000}"
            cluster = {
                "slug": slug,
                "keyword": chosen_keyword,
                "hook_title": build_hook_title(chosen_keyword, len(collected_products)),
                "products": collected_products,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "pin_rendered": False,
                "site_built": False,
            }
            state["queued_clusters"].append(cluster)
            processed_set.add(chosen_keyword)
            created_count += 1
            print(f"[OK] Klaster '{slug}' berhasil dibuat ({len(collected_products)} produk ASIN).")
        else:
            print(f"[SKIP] Produk untuk '{seed}' kurang dari 3 ({len(collected_products)} ditemukan).")

    state["processed_keywords"] = list(processed_set)
    state["used_asins"] = list(used_asins_set)
    save_json(STATE_PATH, state)
    print(f"[DONE] Layer 1 selesai. Total klaster baru: {created_count}")


if __name__ == "__main__":
    run_miner()
