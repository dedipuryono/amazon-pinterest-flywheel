import os
import json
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


def build_rss_xml(published_items: list[dict], site_base_url: str, site_name: str) -> str:
    """Menghasilkan RSS 2.0 XML yang kompatibel dengan Pinterest Business Auto-Publish."""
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

        title_esc = escape(item["hook_title"][:100])
        keyword_clean = item.get("keyword", "").strip()
        hashtag_kw = "#" + "".join(ch for ch in keyword_clean.title() if ch.isalnum())

        raw_desc = (
            f"{item['hook_title']}. Compare {item['product_count']} curated {keyword_clean} picks "
            f"side-by-side to find the best fit for your setup. "
            f"Save this guide for later reference! #ad #amazonfinds {hashtag_kw}"
        )
        desc_esc = escape(raw_desc[:790])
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

    # Render ulang RSS feed (public/feed.xml)
    rss_xml = build_rss_xml(
        published_items=state["published_items"],
        site_base_url=site_base_url,
        site_name=site_name,
    )
    with open(FEED_PATH, "w", encoding="utf-8") as f:
        f.write(rss_xml)

    save_json(STATE_PATH, state)
    print(f"[DONE] Layer 3 & 4 selesai. Halaman baru: {built_count} | Total aktif: {len(state['published_items'])}")


if __name__ == "__main__":
    run_site_builder()

