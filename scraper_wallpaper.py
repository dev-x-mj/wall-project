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

URL_ALIASES = {
    "https://4kwallpapers.com/sci-fi": "https://4kwallpapers.com/sci-fi-wallpapers/",
    "https://4kwallpapers.com/sci-fi/": "https://4kwallpapers.com/sci-fi-wallpapers/",
}

PREFERRED_FETCH_IDX = 0


def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {"category_url": "https://4kwallpapers.com/celebrations/christmas/"}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw_url = data.get("category_url", "").strip()
    if raw_url in URL_ALIASES:
        data["category_url"] = URL_ALIASES[raw_url]
    return data


def fetch_html(scraper, url):
    global PREFERRED_FETCH_IDX
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://4kwallpapers.com/",
        "Upgrade-Insecure-Requests": "1",
    }

    def try_curl_cffi():
        from curl_cffi import requests as cffi_requests
        r = cffi_requests.get(url, headers=headers, impersonate="chrome", timeout=15)
        return r.status_code, r.text or ""

    def try_cloudscraper():
        r = scraper.get(url, headers=headers, timeout=15)
        return r.status_code, r.text or ""

    def try_jina():
        r = scraper.get(
            f"https://r.jina.ai/{url}",
            headers={"X-Return-Format": "html", "X-No-Cache": "true"},
            timeout=15,
        )
        return r.status_code, r.text or ""

    attempts = [
        ("curl_cffi (Chrome TLS)", try_curl_cffi),
        ("cloudscraper", try_cloudscraper),
        ("Jina Reader HTML", try_jina),
    ]

    ordered_indices = [PREFERRED_FETCH_IDX] + [i for i in range(len(attempts)) if i != PREFERRED_FETCH_IDX]

    last_error = None
    for idx in ordered_indices:
        label, fn = attempts[idx]
        try:
            status_code, text = fn()
            if status_code == 200 and len(text) > 500 and "Your request was blocked" not in text:
                PREFERRED_FETCH_IDX = idx
                return text
            snippet = " ".join(text.split())[:180]
            print(f"Fetch ({label}) HTTP {status_code} ({len(text)} chars): {snippet}")
        except Exception as e:
            last_error = e
            print(f"Fetch ({label}) error ({e}) -> siguiente...")

    raise RuntimeError(f"No se pudo obtener el HTML de {url}. Último error: {last_error}")


def build_paged_url(base_url, page_num):
    parsed = urlparse(base_url)
    query = dict(parse_qsl(parsed.query))
    query["page"] = str(page_num)
    return urlunparse(parsed._replace(query=urlencode(query)))


def extract_page_links(html):
    return set(re.findall(r"https?://4kwallpapers\.com/[^\s\"'<>)]+-\d+\.html", html))


def resolve_target_page(scraper, category_url):
    """Detecta paginación numérica, atributos JS o sondea ?page=N de forma rápida."""
    parsed = urlparse(category_url)
    if "page" in dict(parse_qsl(parsed.query)):
        print(f"Paginación fija en URL: {category_url}")
        return category_url, None

    first_html = fetch_html(scraper, category_url)
    first_links = extract_page_links(first_html)
    page_numbers = [1]

    patterns = [
        r"(?:[?&]page=|/page/)(\d+)",
        r"data-page=[\"'](\d+)[\"']",
        r"(?:total_?pages|max_?page|last_?page)[\"']?\s*[:=]\s*(\d+)",
    ]
    for pat in patterns:
        for match in re.findall(pat, first_html, flags=re.IGNORECASE):
            val = int(match)
            if 1 < val <= 500:
                page_numbers.append(val)

    max_page = max(page_numbers)

    if max_page > 1:
        chosen_page = random.randint(1, max_page)
        print(f"Paginación detectada (1..{max_page}) -> Página elegida: {chosen_page}")
        if chosen_page == 1:
            return category_url, first_html
        return build_paged_url(category_url, chosen_page), None

    test_p2_url = build_paged_url(category_url, 2)
    try:
        p2_html = fetch_html(scraper, test_p2_url)
        p2_links = extract_page_links(p2_html)
        if p2_links and p2_links != first_links:
            cand_page = random.choice([1, 2, 3, 4, 5, 6])
            if cand_page == 1:
                print("Paginación sondeada -> Página elegida: 1")
                return category_url, first_html
            if cand_page == 2:
                print("Paginación sondeada -> Página elegida: 2")
                return test_p2_url, p2_html
            cand_url = build_paged_url(category_url, cand_page)
            cand_html = fetch_html(scraper, cand_url)
            cand_links = extract_page_links(cand_html)
            if cand_links and cand_links != first_links:
                print(f"Paginación sondeada -> Página elegida: {cand_page}")
                return cand_url, cand_html
            print("Paginación sondeada -> Página elegida: 2")
            return test_p2_url, p2_html
    except Exception as e:
        print(f"Sondeo de paginación omitido: {e}")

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
        ("Photon CDN", f"https://i0.wp.com/{clean_no_scheme}", {}),
        ("DuckDuckGo Proxy", f"https://external-content.duckduckgo.com/iu/?u={quote(img_url, safe='')}", {}),
        ("Directo", img_url, {"Referer": referer}),
    ]

    for label, target_url, headers in attempts:
        print(f"Descargando ({label}): {target_url}")
        try:
            resp = scraper.get(target_url, headers=headers, timeout=12)
            if resp.status_code == 200 and resp.headers.get("Content-Type", "").startswith("image/"):
                return resp.content
        except Exception:
            continue

    return None


def main():
    config = load_config()
    category_url = config.get("category_url", "https://4kwallpapers.com/celebrations/christmas/")

    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "mobile": False}
    )

    candidates = get_wallpaper_candidates(scraper, category_url)
    if not candidates:
        raise RuntimeError(f"No se encontraron wallpapers en {category_url}")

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