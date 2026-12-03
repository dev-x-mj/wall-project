import glob
from io import BytesIO
import json
import os
import random
import re
import time
from urllib.parse import quote, urljoin
from bs4 import BeautifulSoup
import cloudscraper
from PIL import Image, ImageOps

CONFIG_FILE = "config.json"
STATE_FILE = "last_urls.json"
PLAYLIST_FILE = "playlist.json"
TARGET_SIZE = (1920, 1080)
BATCH_SIZE = 5


def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {"category_url": "https://4kwallpapers.com/celebrations/christmas/"}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def fetch_html(scraper, url):
    resp = scraper.get(url, timeout=25)
    if resp.status_code == 403:
        resp = scraper.get(f"https://r.jina.ai/{url}", timeout=25)
    resp.raise_for_status()
    return resp.text


def get_wallpaper_candidates(scraper, category_url):
    html = fetch_html(scraper, category_url)
    matches = re.findall(r"https?://4kwallpapers\.com/[^\s\"'<>)]+-\d+\.html", html)
    if not matches:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.select("a[href]"):
            href = a["href"]
            if re.search(r"-\d+\.html$", href):
                matches.append(urljoin(category_url, href))

    candidates = []
    for full_url in matches:
        if "iphone" not in full_url.lower() and "vertical" not in full_url.lower():
            if full_url not in candidates:
                candidates.append(full_url)

    return candidates[:30]


def extract_direct_image_url(scraper, page_url):
    html = fetch_html(scraper, page_url)
    direct_links = re.findall(
        r"https?://4kwallpapers\.com/images/wallpapers/[^\s\"'<>)]+\.(?:jpg|jpeg|png)",
        html,
        flags=re.IGNORECASE,
    )
    if not direct_links:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.select("a[href*='/images/wallpapers/']"):
            img_url = urljoin(page_url, a["href"])
            if img_url.lower().endswith((".jpg", ".jpeg", ".png")):
                direct_links.append(img_url)

    for preferred in ("1920x1080", "2560x1440", "3840x2160"):
        for link in direct_links:
            if preferred in link:
                return link

    return direct_links[0] if direct_links else None


def download_image_bytes(scraper, img_url, referer):
    clean_no_scheme = re.sub(r"^https?://", "", img_url)
    attempts = [
        ("Directo", img_url, {"Referer": referer}),
        ("Photon CDN", f"https://i0.wp.com/{clean_no_scheme}", {}),
        ("DuckDuckGo Proxy", f"https://external-content.duckduckgo.com/iu/?u={quote(img_url, safe='')}", {}),
    ]

    for label, target_url, headers in attempts:
        print(f"Intentando descarga ({label}): {target_url}")
        resp = scraper.get(target_url, headers=headers, timeout=30)
        if resp.status_code == 200 and resp.headers.get("Content-Type", "").startswith("image/"):
            return resp.content

    return None


def main():
    config = load_config()
    category_url = config.get("category_url", "https://4kwallpapers.com/celebrations/christmas/")

    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "mobile": False}
    )

    candidates = get_wallpaper_candidates(scraper, category_url)
    if not candidates:
        raise RuntimeError("No se encontraron wallpapers en la URL proporcionada.")

    previous_urls = set()
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            try:
                previous_urls = set(json.load(f))
            except Exception:
                previous_urls = set()

    fresh_pool = [c for c in candidates if c not in previous_urls]
    if len(fresh_pool) < BATCH_SIZE:
        fresh_pool = candidates[:]

    random.shuffle(fresh_pool)

    # Limpia las imágenes .webp del lote anterior para no acumular peso
    for old_file in glob.glob("w_*.jpg") + glob.glob("w_*.webp") + ["current.webp", "current.jpg"]:
        if os.path.exists(old_file):
             os.remove(old_file)

    batch_id = int(time.time())
    saved_files = []
    used_pages = []

    for page_url in fresh_pool:
        if len(saved_files) >= BATCH_SIZE:
            break

        try:
            img_url = extract_direct_image_url(scraper, page_url)
            if not img_url:
                continue

            img_bytes = download_image_bytes(scraper, img_url, page_url)
            if not img_bytes:
                continue

            with Image.open(BytesIO(img_bytes)) as img:
                if img.height > img.width:
                    continue
                img = img.convert("RGB")
                resized = ImageOps.fit(img, TARGET_SIZE, method=Image.Resampling.LANCZOS)
                filename = f"w_{batch_id}_{len(saved_files) + 1}.jpg"
                resized.save(filename, "JPEG", quality=85, optimize=True)

            saved_files.append(filename)
            used_pages.append(page_url)
            print(f"[{len(saved_files)}/{BATCH_SIZE}] Guardado: {filename}")
        except Exception as e:
            print(f"Omitiendo {page_url}: {e}")

    if not saved_files:
        raise RuntimeError("No se pudo descargar ninguna imagen válida en este lote.")

# Formato JSON oficial de Overflight para imágenes estáticas
    base_raw = "https://raw.githubusercontent.com/dev-x-mj/wall-project/main"
    playlist_data = [
        {
            "location": "4kwallpapers",
            "title": f"Wallpaper {idx + 1}",
            "author": "wall-project",
            "url_img": f"{base_raw}/{fname}",
        }
        for idx, fname in enumerate(saved_files)
    ]

    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(playlist_data, f, indent=2)

    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(playlist_data, f, indent=2)

    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(playlist_data, f, indent=2)

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(used_pages, f, indent=2)

    print(f"Lote completado con {len(saved_files)} imágenes en {PLAYLIST_FILE}.")


if __name__ == "__main__":
    main()