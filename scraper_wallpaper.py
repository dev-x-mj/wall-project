import glob
from io import BytesIO
import json
import os
import random
import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlparse, urlunparse
from bs4 import BeautifulSoup
import cloudscraper
from PIL import Image, ImageOps

CONFIG_FILE = "config.json"
STATE_FILE = "last_urls.json"
PLAYLIST_FILE = "playlist.json"
TARGET_SIZE = (1920, 1080)
BATCH_SIZE = 6
MAX_HISTORY = 120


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


def build_paged_url(base_url, page_num):
    parsed = urlparse(base_url)
    query = dict(parse_qsl(parsed.query))
    query["page"] = str(page_num)
    return urlunparse(parsed._replace(query=urlencode(query)))


def resolve_target_page(scraper, category_url):
    """Detecta paginación numérica (1..N) o botón 'Load more' y devuelve una página aleatoria."""
    parsed = urlparse(category_url)
    if "page" in dict(parse_qsl(parsed.query)):
        print(f"Paginación fija en URL: {category_url}")
        return category_url, None

    first_html = fetch_html(scraper, category_url)
    page_numbers = [1]

    for match in re.findall(r"(?:[?&]page=|/page/)(\d+)", first_html):
        page_numbers.append(int(match))

    max_page = max(page_numbers)

    # 1. Categorías con barra numérica (ej. /celebrations/christmas/ o /most-popular-4k-wallpapers/)
    if max_page > 1:
        chosen_page = random.randint(1, max_page)
        print(f"Paginación numérica detectada (1..{max_page}) -> Página elegida: {chosen_page}")
        if chosen_page == 1:
            return category_url, first_html
        return build_paged_url(category_url, chosen_page), None

    # 2. Etiquetas con botón "Load more" (ej. /christmas/)
    if re.search(r"load\s*more", first_html, flags=re.IGNORECASE):
        chosen_page = random.randint(1, 5)
        print(f"Botón 'Load more' detectado -> Intentando página: {chosen_page}")
        if chosen_page > 1:
            paged_url = build_paged_url(category_url, chosen_page)
            try:
                test_html = fetch_html(scraper, paged_url)
                if re.search(r"-\d+\.html", test_html):
                    return paged_url, test_html
            except Exception:
                pass
        print("Usando página 1 del listado 'Load more'.")
        return category_url, first_html

    print("Paginación: categoría de 1 sola página.")
    return category_url, first_html


def get_wallpaper_candidates(scraper, category_url):
    target_url, cached_html = resolve_target_page(scraper, category_url)
    html = cached_html if cached_html is not None else fetch_html(scraper, target_url)

    matches = re.findall(r"https?://4kwallpapers\.com/[^\s\"'<>)]+-\d+\.html", html)
    if not matches:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.select("a[href]"):
            href = a["href"]
            if re.search(r"-\d+\.html$", href):
                matches.append(urljoin(target_url, href))

    candidates = []
    for full_url in matches:
        if "iphone" not in full_url.lower() and "vertical" not in full_url.lower():
            if full_url not in candidates:
                candidates.append(full_url)

    return candidates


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

    previous_urls = []
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            try:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    previous_urls = loaded
            except Exception:
                previous_urls = []

    previous_set = set(previous_urls)
    fresh_pool = [c for c in candidates if c not in previous_set]
    if len(fresh_pool) < BATCH_SIZE:
        fresh_pool = candidates[:]

    random.shuffle(fresh_pool)

    # Limpia las imágenes del lote anterior para no acumular peso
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

    updated_history = (previous_urls + used_pages)[-MAX_HISTORY:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(updated_history, f, indent=2)

    print(f"Lote completado con {len(saved_files)} imágenes en {PLAYLIST_FILE}.")


if __name__ == "__main__":
    main()