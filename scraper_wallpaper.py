from io import BytesIO
import json
import os
import random
import re
from urllib.parse import quote, urljoin
from bs4 import BeautifulSoup
import cloudscraper
from PIL import Image, ImageOps
import time

CONFIG_FILE = "config.json"
OUTPUT_FILE = "current.webp"
STATE_FILE = "last_url.txt"
TARGET_SIZE = (1920, 1080)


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

    return candidates[:20]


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

    raise RuntimeError(f"No se pudo descargar la imagen desde ninguna ruta: {img_url}")


def main():
    config = load_config()
    category_url = config.get("category_url", "https://4kwallpapers.com/celebrations/christmas/")

    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "mobile": False}
    )

    candidates = get_wallpaper_candidates(scraper, category_url)
    if not candidates:
        raise RuntimeError("No se encontraron wallpapers en la URL proporcionada.")

    last_page = ""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            last_page = f.readline().strip()

    available = [c for c in candidates if c != last_page] or candidates
    chosen_page = random.choice(available)

    img_url = extract_direct_image_url(scraper, chosen_page)
    if not img_url:
        raise RuntimeError(f"No se pudo extraer la imagen directa desde {chosen_page}")

    img_bytes = download_image_bytes(scraper, img_url, chosen_page)

    with Image.open(BytesIO(img_bytes)) as img:
        if img.height > img.width:
            raise RuntimeError("La imagen descargada es vertical; omitiendo actualización.")
        img = img.convert("RGB")
        resized = ImageOps.fit(img, TARGET_SIZE, method=Image.Resampling.LANCZOS)
        resized.save(OUTPUT_FILE, "WEBP", quality=85, method=6)

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(f"{chosen_page}\n{img_url}\n")
        # Dentro de main(), después de guardar STATE_FILE:
    timestamp = int(time.time())
    playlist_data = [
        {
            "url": f"https://raw.githubusercontent.com/dev-x-mj/wall-project/main/current.webp?v={timestamp}"
        }
    ]
    with open("playlist.json", "w", encoding="utf-8") as f:
        json.dump(playlist_data, f, indent=2)

    print(f"current.webp y playlist.json actualizados (v={timestamp}).")


if __name__ == "__main__":
    main()