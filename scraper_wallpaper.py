from io import BytesIO
import json
import os
import random
import re
from urllib.parse import urljoin
from PIL import Image, ImageOps
from playwright.sync_api import sync_playwright
from playwright_stealth import Stealth

CONFIG_FILE = "config.json"
OUTPUT_FILE = "current.webp"
STATE_FILE = "last_url.txt"
TARGET_SIZE = (1920, 1080)


def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {"category_url": "https://4kwallpapers.com/celebrations/christmas/"}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    config = load_config()
    category_url = config.get("category_url", "https://4kwallpapers.com/celebrations/christmas/")

    last_page = ""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            last_page = f.readline().strip()

    with Stealth().use_sync(sync_playwright()) as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
        )
        page = context.new_page()

        print(f"Abriendo galería: {category_url}")
        page.goto(category_url, wait_until="domcontentloaded", timeout=45000)

        # Espera a que Cloudflare resuelva el challenge y aparezcan los enlaces de wallpapers
        try:
            page.wait_for_selector("a[href*='-']", timeout=15000)
            page.wait_for_timeout(2000)
        except Exception:
            print(f"Título actual de la página: {page.title()}")

        hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))")
        candidates = []
        for href in hrefs:
            if href and re.search(r"-\d+\.html$", href):
                full_url = urljoin(category_url, href)
                if "iphone" not in full_url.lower() and "vertical" not in full_url.lower():
                    if full_url not in candidates:
                        candidates.append(full_url)

        if not candidates:
            raise RuntimeError(f"No se encontraron wallpapers (Título: {page.title()}).")

        available = [c for c in candidates[:20] if c != last_page] or candidates[:20]
        chosen_page = random.choice(available)

        print(f"Abriendo ficha: {chosen_page}")
        page.goto(chosen_page, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_selector("a[href*='/images/wallpapers/']", timeout=15000)

        img_hrefs = page.eval_on_selector_all(
            "a[href*='/images/wallpapers/']", "els => els.map(e => e.getAttribute('href'))"
        )
        direct_links = [
            urljoin(chosen_page, h)
            for h in img_hrefs
            if h and h.lower().endswith((".jpg", ".jpeg", ".png"))
        ]

        img_url = None
        for preferred in ("1920x1080", "2560x1440", "3840x2160"):
            for link in direct_links:
                if preferred in link:
                    img_url = link
                    break
            if img_url:
                break
        if not img_url and direct_links:
            img_url = direct_links[0]

        if not img_url:
            raise RuntimeError(f"No se encontró enlace de descarga en {chosen_page}")

        print(f"Descargando imagen: {img_url}")
        api_resp = context.request.get(img_url, headers={"Referer": chosen_page}, timeout=45000)
        if not api_resp.ok:
            raise RuntimeError(f"Error HTTP {api_resp.status} al descargar {img_url}")

        img_bytes = api_resp.body()
        browser.close()

    with Image.open(BytesIO(img_bytes)) as img:
        if img.height > img.width:
            raise RuntimeError("La imagen descargada es vertical; omitiendo actualización.")
        img = img.convert("RGB")
        resized = ImageOps.fit(img, TARGET_SIZE, method=Image.Resampling.LANCZOS)
        resized.save(OUTPUT_FILE, "WEBP", quality=85, method=6)

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(f"{chosen_page}\n{img_url}\n")

    print("current.webp actualizado correctamente en 1920x1080.")


if __name__ == "__main__":
    main()