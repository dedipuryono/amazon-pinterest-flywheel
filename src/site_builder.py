import os
import re
import json
import random
from datetime import datetime, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape
from jinja2 import Environment, FileSystemLoader

STATE_PATH = "data/state.json"
TEMPLATES_DIR = "templates"
PUBLIC_DIR = "public"
GUIDES_DIR = "public/guides"
FEED_PATH = "public/feed.xml"
INDEX_PATH = "public/index.html"

STOPWORDS = {
    "for", "and", "the", "with", "to", "in", "on", "of", "a", "an",
    "best", "top", "ideas", "guide", "picks", "upgrades", "smart",
    "practical", "essentials", "worth", "buying", "your", "space",
}


def load_json(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def to_rfc2822(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except Exception:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return format_datetime(dt)


def smart_truncate(text: str, max_len: int) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_len:
        return clean
    cut = clean[:max_len].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-/|")


def shorten_product_label(raw_title: str) -> str:
    """Merapikan nama produk agar enak dibaca di dalam deskripsi Pinterest."""
    cleaned = re.sub(r"\s*[/|]\s*", " ", raw_title)
    cleaned = re.sub(r"\([^)]*\)", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -:|,")
    return smart_truncate(cleaned, 36)


def generate_pinterest_hashtags(keyword: str) -> str:
    """Menghasilkan 4-5 hashtag SEO Pinterest yang relevan dan bebas spam."""
    words = [
        re.sub(r"[^a-zA-Z0-9]", "", w)
        for w in keyword.lower().split()
    ]
    meaningful = [w for w in words if w and w not in STOPWORDS and len(w) > 2]
    tags = []

    def add_tag(word_list: list[str]) -> None:
        if not word_list:
            return
        camel = "".join(w.capitalize() for w in word_list)
        if 4 <= len(camel) <= 26:
            tag = f"#{camel}"
            if tag.lower() not in {t.lower() for t in tags}:
                tags.append(tag)

    # 1. Hashtag utama dari kata kunci (maksimal 3 kata pertama agar tidak kepanjangan)
    add_tag(meaningful[:3])

    # 2. Hashtag frasa akhir & frasa awal (long-tail)
    if len(meaningful) >= 2:
        add_tag(meaningful[-2:])
        add_tag(meaningful[:2])

    # 3. Hashtag kategori kontekstual berdasarkan niche
    kw_set = set(words)
    if kw_set & {"kitchen", "pantry", "spice", "sink", "fridge", "cabinet", "food"}:
        add_tag(["Kitchen", "Organization"])
        add_tag(["Home", "Organization"])
    elif kw_set & {"desk", "office", "workspace", "monitor", "cable", "ergonomic", "laptop"}:
        add_tag(["Desk", "Setup"])
        add_tag(["Home", "Office"])
    elif kw_set & {"closet", "bedroom", "bathroom", "laundry", "garage", "storage", "shelf"}:
        add_tag(["Home", "Organization"])
        add_tag(["Space", "Saving"])
    else:
        add_tag(["Home", "Finds"])
        add_tag(["Smart", "Living"])

    # 4. Hashtag komersial standar Pinterest
    add_tag(["Amazon", "Finds"])

    return " ".join(tags[:5])


def optimize_seo_title(hook_title: str, keyword: str, count: int) -> str:
    """Memastikan judul Pin front-loaded dengan kata kunci utama (maks 98 karakter)."""
    kw_title = keyword.strip().title()
    base = hook_title.strip()
    if kw_title and kw_title.lower() not in base.lower()[:45]:
        base = f"{kw_title}: {base}"
    return smart_truncate(base, 98)


def build_seo_description(
    keyword: str,
    product_count: int,
    product_labels: list[str],
) -> str:
    """Merakit deskripsi SEO Pinterest (400-495 karakter) lengkap dengan entity & hashtag."""
    kw_clean = keyword.strip().lower()
    hashtags_str = generate_pinterest_hashtags(kw_clean)

    openers = [
        f"Looking for the best {kw_clean}? Compare {product_count} smart {kw_clean} picks designed to save space and upgrade your daily setup.",
        f"Upgrade your space with {product_count} top-rated {kw_clean} ideas. Side-by-side comparison of practical, space-saving essentials.",
        f"Organize smarter with these {product_count} curated {kw_clean} finds built for everyday convenience and clean aesthetics.",
    ]
    opener = random.Random(kw_clean).choice(openers)

    feat_part = ""
    valid_labels = [lbl for lbl in product_labels if len(lbl) >= 6][:3]
    if valid_labels:
        if len(valid_labels) >= 3:
            feat_part = f" Featuring {valid_labels[0]}, {valid_labels[1]}, and {valid_labels[2]}."
        elif len(valid_labels) == 2:
            feat_part = f" Featuring {valid_labels[0]} and {valid_labels[1]}."
        else:
            feat_part = f" Featuring {valid_labels[0]}."

    cta_and_tags = f" Tap to compare specs & layouts. Save this Pin for later! #ad {hashtags_str}"

    # Pastikan total karakter aman di bawah 495 agar hashtag tidak terpotong Pinterest
    budget_for_body = 492 - len(cta_and_tags)
    body = f"{opener}{feat_part}"
    if len(body) > budget_for_body:
        body = opener
    if len(body) > budget_for_body:
        body = smart_truncate(opener, budget_for_body - 1) + "."

    return f"{body}{cta_and_tags}"


def build_rss_xml(
    published_items: list[dict],
    clusters_by_slug: dict[str, dict],
    site_base_url: str,
    site_name: str,
) -> str:
    """Menghasilkan RSS 2.0 XML yang dioptimalkan untuk Pinterest Business Auto-Publish."""
    now_rfc = format_datetime(datetime.now(timezone.utc))
    feed_url = f"{site_base_url}/feed.xml"

    items_xml = []
    # Pinterest membaca hingga 50 item terbaru pada feed RSS
    for item in published_items[:50]:
        slug = item["slug"]
        guide_url = f"{site_base_url}/guides/{slug}.html"
        pin_img_url = f"{site_base_url}/pins/{slug}.png"
        pin_local_path = os.path.join(PUBLIC_DIR, "pins", f"{slug}.png")
        file_size = os.path.getsize(pin_local_path) if os.path.exists(pin_local_path) else 0

        keyword_clean = item.get("keyword", "").strip()
        product_count = int(item.get("product_count", 5))

        # Ambil nama produk dari item atau fallback ke queued_clusters
        product_labels = item.get("product_labels", [])
        if not product_labels and slug in clusters_by_slug:
            product_labels = [
                shorten_product_label(p.get("title", ""))
                for p in clusters_by_slug[slug].get("products", [])
                if p.get("title")
            ]

        seo_title = optimize_seo_title(item["hook_title"], keyword_clean, product_count)
        seo_desc = build_seo_description(keyword_clean, product_count, product_labels)

        title_esc = escape(seo_title)
        desc_esc = escape(seo_desc)
        pub_date = to_rfc2822(item.get("published_at", ""))

        items_xml.append(f"""    <item>
      <title>{title_esc}</title>
      <link>{escape(guide_url)}</link>
      <guid isPermaLink="true">{escape(guide_url)}</guid>
      <pubDate>{pub_date}</pubDate>
      <description>{desc_esc}</description>
      <enclosure url="{escape(pin_img_url)}" type="image/png" length="{file_size}" />
      <media:content url="{escape(pin_img_url)}" medium="image" type="image/png" width="1000" height="1500" />
    </item>""")

    joined_items = "\n".join(items_xml)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:media="http://search.yahoo.com/mrss/"
     xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{escape(site_name)}</title>
    <link>{escape(site_base_url)}</link>
    <description>Curated product comparison guides and setup ideas from {escape(site_name)}.</description>
    <language>en-us</language>
    <lastBuildDate>{now_rfc}</lastBuildDate>
    <atom:link href="{escape(feed_url)}" rel="self" type="application/rss+xml" />
{joined_items}
  </channel>
</rss>
"""


def run_site_builder() -> None:
    amazon_tag = os.getenv("AMAZON_TAG", "").strip()
    if not amazon_tag:
        print("[WARN] Secret AMAZON_TAG belum diisi! Menggunakan placeholder sementara.")
        amazon_tag = "yourtag-20"

    site_base_url = os.getenv("SITE_BASE_URL", "https://example.pages.dev").strip().rstrip("/")
    site_name = os.getenv("SITE_NAME", "Curated Home & Gear Picks").strip()

    state = load_json(STATE_PATH, {"queued_clusters": [], "published_items": []})
    state.setdefault("published_items", [])

    os.makedirs(GUIDES_DIR, exist_ok=True)
    env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=True)
    bridge_tpl = env.get_template("bridge_page.html")
    index_tpl = env.get_template("index.html")

    now_utc = datetime.now(timezone.utc)
    updated_date_str = now_utc.strftime("%B %d, %Y")
    current_year = str(now_utc.year)

    existing_slugs = {item["slug"] for item in state["published_items"]}
    built_count = 0

    for cluster in state.get("queued_clusters", []):
        if not cluster.get("pin_rendered", False):
            continue
        if cluster.get("site_built", False):
            continue

        slug = cluster["slug"]
        products_with_links = []
        product_labels = []
        for prod in cluster.get("products", []):
            asin = prod["asin"]
            affiliate_url = f"https://www.amazon.com/dp/{asin}?tag={amazon_tag}"
            products_with_links.append({
                "asin": asin,
                "title": prod["title"],
                "badge": prod.get("badge", "Top Pick"),
                "highlight": prod.get("highlight", ""),
                "affiliate_url": affiliate_url,
            })
            product_labels.append(shorten_product_label(prod["title"]))

        html_out = bridge_tpl.render(
            hook_title=cluster["hook_title"],
            keyword=cluster["keyword"],
            products=products_with_links,
            site_name=site_name,
            pin_image_url=f"{site_base_url}/pins/{slug}.png",
            updated_date=updated_date_str,
            current_year=current_year,
        )

        guide_file = os.path.join(GUIDES_DIR, f"{slug}.html")
        with open(guide_file, "w", encoding="utf-8") as f:
            f.write(html_out)

        cluster["site_built"] = True
        built_count += 1

        if slug not in existing_slugs:
            state["published_items"].insert(0, {
                "slug": slug,
                "keyword": cluster["keyword"],
                "hook_title": cluster["hook_title"],
                "product_count": len(products_with_links),
                "product_labels": product_labels[:3],
                "published_at": now_utc.isoformat(),
            })
            existing_slugs.add(slug)

        print(f"[OK] Halaman bridge HTML dibuat: {guide_file}")

    # Urutkan terbaru di atas
    state["published_items"].sort(
        key=lambda x: x.get("published_at", ""),
        reverse=True,
    )

    # Render ulang halaman depan (public/index.html)
    index_html = index_tpl.render(
        site_name=site_name,
        guides=state["published_items"],
        current_year=current_year,
    )
    with open(INDEX_PATH, "w", encoding="utf-8") as f:
        f.write(index_html)

    clusters_by_slug = {
        c["slug"]: c for c in state.get("queued_clusters", []) if "slug" in c
    }

    # Render ulang RSS feed (public/feed.xml)
    rss_xml = build_rss_xml(
        published_items=state["published_items"],
        clusters_by_slug=clusters_by_slug,
        site_base_url=site_base_url,
        site_name=site_name,
    )
    with open(FEED_PATH, "w", encoding="utf-8") as f:
        f.write(rss_xml)

    save_json(STATE_PATH, state)
    print(f"[DONE] Layer 3 & 4 selesai. Halaman baru: {built_count} | Total aktif: {len(state['published_items'])}")


if __name__ == "__main__":
    run_site_builder()
