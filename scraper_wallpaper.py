from datetime import datetime, timezone
from io import BytesIO
import json
import os
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import cloudscraper
from PIL import Image, ImageOps

CONFIG_FILE = "config.json"
OUTPUT_FILE = "current.webp"
STATE_FILE = "last_url.txt"
TARGET_SIZE = (1920, 1080)


def load_config():
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def get_wallpaper_candidates(scraper, category_url):
    resp = scraper.get(category_url, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    candidates = []
    # Busca enlaces a páginas individuales de wallpapers dentro de la galería
    for a in soup.select("a[href]"):
        href = a["href"]
        # Las fichas individuales suelen terminar en -<id>.html
        if re.search(r"-\d+\.html$", href):
            full_url = urljoin(category_url, href)
            # Evitar enlaces verticales si el slug lo indica explícitamente
            if "iphone" not in href.lower() and "vertical" not in href.lower():
                if full_url not in candidates:
                    candidates.append(full_url)

    return candidates[:20]


def extract_direct_image_url(scraper, page_url):
    resp = scraper.get(page_url, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Prioriza enlace directo 1920x1080 o 3840x2160 en /images/wallpapers/
    direct_links = []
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

    # Selecciona un índice distinto cada hora
    hour_index = int(datetime.now(timezone.utc).timestamp() // 3600) % len(candidates)
    chosen_page = candidates[hour_index]

    img_url = extract_direct_image_url(scraper, chosen_page)
    if not img_url:
        raise RuntimeError(f"No se pudo extraer la imagen directa desde {chosen_page}")

    print(f"Descargando: {img_url}")
    img_resp = scraper.get(img_url, timeout=30)
    img_resp.raise_for_status()

    # Verifica que sea horizontal (ancho > alto) para no poner fondos verticales en la TV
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