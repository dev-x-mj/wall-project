from datetime import datetime, timezone
from io import BytesIO
import json
import os
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import cloudscraper
import random   
from PIL import Image, ImageOps

CONFIG_FILE = "config.json"
OUTPUT_FILE = "current.webp"
STATE_FILE = "last_url.txt"
TARGET_SIZE = (1920, 1080)


def load_config():
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def fetch_html(scraper, url):
    resp = scraper.get(url, timeout=25)
    # Si GitHub Actions recibe 403 por IP de datacenter, usa el mirror de lectura
    if resp.status_code == 403:
        mirror_url = f"https://r.jina.ai/{url}"
        resp = scraper.get(mirror_url, timeout=25)
    resp.raise_for_status()
    return resp.text


def get_wallpaper_candidates(scraper, category_url):
    html = fetch_html(scraper, category_url)
    # Extrae tanto enlaces HTML como URLs en texto plano/markdown del mirror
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

    print(f"Descargando: {img_url}")
    headers = {"Referer": chosen_page}
    img_resp = scraper.get(img_url, headers=headers, timeout=30)

    # Si GitHub Actions recibe 403 en el archivo binario, descarga vía proxy abierto wsrv.nl
    if img_resp.status_code == 403:
        proxy_img_url = f"https://wsrv.nl/?url={img_url}&w=1920&h=1080&fit=cover&output=webp&q=85"
        print(f"Usando proxy de imagen: {proxy_img_url}")
        img_resp = scraper.get(proxy_img_url, timeout=30)

    img_resp.raise_for_status()

    with Image.open(BytesIO(img_resp.content)) as img:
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