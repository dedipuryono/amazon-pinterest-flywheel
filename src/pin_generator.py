import os
import json
import base64
import random
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import sync_playwright

CONFIG_PATH = "config/settings.json"
STATE_PATH = "data/state.json"
TEMPLATES_DIR = "templates"
BACKGROUNDS_DIR = "backgrounds"
OUTPUT_PINS_DIR = "public/pins"

COLOR_THEMES = [
    {
        "bg_gradient": "linear-gradient(160deg, #0f172a 0%, #1e293b 55%, #090d16 100%)",
        "accent": "#fbbf24",
    },
    {
        "bg_gradient": "linear-gradient(160deg, #14211d 0%, #1c312b 55%, #0b1310 100%)",
        "accent": "#34d399",
    },
    {
        "bg_gradient": "linear-gradient(160deg, #1f1627 0%, #2e203b 55%, #110b16 100%)",
        "accent": "#f472b6",
    },
    {
        "bg_gradient": "linear-gradient(160deg, #1c1917 0%, #292524 55%, #0c0a09 100%)",
        "accent": "#fb923c",
    },
    {
        "bg_gradient": "linear-gradient(160deg, #0c1e2c 0%, #163247 55%, #07121b 100%)",
        "accent": "#38bdf8",
    },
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


def pick_random_background_uri() -> str:
    """Mengambil foto latar acak dari folder backgrounds/ jika tersedia (opsional dari Colab)."""
    if not os.path.exists(BACKGROUNDS_DIR):
        return ""

    valid_exts = (".jpg", ".jpeg", ".png", ".webp")
    files = [
        os.path.join(BACKGROUNDS_DIR, f)
        for f in os.listdir(BACKGROUNDS_DIR)
        if f.lower().endswith(valid_exts)
    ]
    if not files:
        return ""

    chosen = random.choice(files)
    ext = os.path.splitext(chosen)[1].lower().lstrip(".")
    mime = "jpeg" if ext in ("jpg", "jpeg") else ext

    with open(chosen, "rb") as f:
        encoded = base64.b64encode(f.read()).decode("ascii")
    return f"data:image/{mime};base64,{encoded}"


def run_pin_generator() -> None:
    config = load_json(CONFIG_PATH, {})
    state = load_json(STATE_PATH, {"queued_clusters": []})

    dims = config.get("pin_dimensions", {"width": 1000, "height": 1500})
    width = int(dims.get("width", 1000))
    height = int(dims.get("height", 1500))
    batch_size = int(os.getenv("BATCH_SIZE", "8"))
    site_name = os.getenv("SITE_NAME", "Curated Home & Gear Picks")

    os.makedirs(OUTPUT_PINS_DIR, exist_ok=True)

    pending = [
        c for c in state.get("queued_clusters", [])
        if not c.get("pin_rendered", False)
    ][:batch_size]

    if not pending:
        print("[INFO] Tidak ada antrean klaster baru untuk dirender menjadi gambar Pin.")
        return

    env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=True)
    template = env.get_template("pin_card.html")

    rendered_count = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": width, "height": height},
            device_scale_factor=1,
        )
        page = context.new_page()

        for cluster in pending:
            slug = cluster["slug"]
            products = cluster.get("products", [])
            output_path = os.path.join(OUTPUT_PINS_DIR, f"{slug}.png")

            html_content = template.render(
                hook_title=cluster["hook_title"],
                product_count=len(products),
                preview_products=products[:4],
                theme=random.choice(COLOR_THEMES),
                bg_data_uri=pick_random_background_uri(),
                site_name=site_name,
            )

            page.set_content(html_content, wait_until="domcontentloaded")
            page.wait_for_timeout(250)
            page.screenshot(path=output_path, type="png")

            cluster["pin_rendered"] = True
            cluster["pin_image_rel"] = f"pins/{slug}.png"
            rendered_count += 1
            print(f"[OK] Gambar Pin 1000x1500 px selesai dicetak: {output_path}")

        browser.close()

    save_json(STATE_PATH, state)
    print(f"[DONE] Layer 2 selesai. Total gambar Pin baru: {rendered_count}")


if __name__ == "__main__":
    run_pin_generator()

