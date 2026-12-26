from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SEOUL = ZoneInfo("Asia/Seoul")
HINTS_PATH = ROOT / "menu-today" / "dynamic_menu_hints.json"
COLLECTION_LOG_PATH = ROOT / "menu-today" / "collection_log.json"
STARVALLEY_NAME = "\uc2a4\ud0c0\ubc38\ub9ac\ud478\ub4dc\ud3ec\uc720"
STARVALLEY_PAGE_URL = "https://pf.kakao.com/_axkixdn/posts"
RETIRED_SOURCE_NAMES = {"\uc5d0\uc2a4\uc81c\uc774 \uad6c\ub0b4\uc2dd\ub2f9"}
NAV_TIMEOUT_MS = 60000
LOAD_TIMEOUT_MS = 15000
SELECTOR_TIMEOUT_MS = 20000
IMAGE_WAIT_TIMEOUT_MS = 30000
IMAGE_READY_JS = """
() => [...document.images].some(img => img.complete && img.naturalWidth >= 800 && img.naturalHeight >= 1000)
"""
DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/135.0.0.0 Safari/537.36"
    )
}


def load_collection_sources() -> list[dict]:
    if not COLLECTION_LOG_PATH.exists():
        return []
    data = json.loads(COLLECTION_LOG_PATH.read_text(encoding="utf-8-sig"))
    return data.get("sources", [])


def save_collection_sources(static_sources: list[dict], dynamic_sources: list[dict]) -> None:
    merged = {
        entry.get("name", ""): entry
        for entry in static_sources
        if entry.get("name") and entry.get("name") not in RETIRED_SOURCE_NAMES
    }
    for entry in dynamic_sources:
        if entry.get("name"):
            merged[entry["name"]] = entry
    COLLECTION_LOG_PATH.write_text(
        json.dumps({"sources": list(merged.values())}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def navigate(page, url: str) -> None:
    # networkidle never settles when pf.kakao.com stalls, so wait for the DOM
    # first and give the load event a bounded, best-effort window.
    page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    try:
        page.wait_for_load_state("load", timeout=LOAD_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass


def find_menu_image(page) -> list[dict]:
    try:
        page.wait_for_function(IMAGE_READY_JS, timeout=IMAGE_WAIT_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass
    return page.locator("img").evaluate_all(
        """
        els => els
          .map(e => ({src:e.src, alt:e.alt || '', w:e.naturalWidth, h:e.naturalHeight}))
          .filter(x => x.w >= 800 && x.h >= 1000)
          .slice(0, 1)
        """
    )


def download_image(url: str, output_path: Path) -> None:
    request = Request(url, headers=DOWNLOAD_HEADERS)
    with urlopen(request, timeout=30) as response:
        content = response.read()
    if not content:
        raise RuntimeError("starvalley_menu_image_empty")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(output_path.name + ".tmp")
    try:
        tmp_path.write_bytes(content)
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def fetch_starvalley(page) -> dict:
    now = datetime.now(SEOUL)
    navigate(page, STARVALLEY_PAGE_URL)
    first_link = page.locator("a.link_title").first
    first_link.wait_for(state="attached", timeout=SELECTOR_TIMEOUT_MS)
    first_href = first_link.get_attribute("href")
    if not first_href:
        raise RuntimeError("starvalley_first_post_not_found")

    detail_url = f"https://pf.kakao.com{first_href}"
    navigate(page, detail_url)
    image = find_menu_image(page)
    if not image:
        raise RuntimeError("starvalley_menu_image_not_found")

    output = ROOT / "menu-today" / "images" / "starvalley-food4u-post.png"
    download_image(image[0]["src"], output)
    return {
        "name": STARVALLEY_NAME,
        "page_url": STARVALLEY_PAGE_URL,
        "detail_url": detail_url,
        "image_url": image[0]["src"],
        "output": str(output.relative_to(ROOT)).replace("\\", "/"),
        "status": "updated",
        "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }


def main() -> None:
    results: list[dict] = []
    static_sources = load_collection_sources()
    output = ROOT / "menu-today" / "images" / "starvalley-food4u-post.png"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 2400})

        try:
            results.append(fetch_starvalley(page))
        except Exception as exc:
            # Keep the last valid menu image when the channel cannot be reached.
            results.append(
                {
                    "name": STARVALLEY_NAME,
                    "page_url": STARVALLEY_PAGE_URL,
                    "output": str(output.relative_to(ROOT)).replace("\\", "/"),
                    "status": "skipped",
                    "reason": str(exc),
                    "kept_existing_image": output.exists(),
                }
            )

        browser.close()

    HINTS_PATH.write_text(json.dumps({"sources": []}, ensure_ascii=False, indent=2), encoding="utf-8")
    save_collection_sources(static_sources, results)
    print(json.dumps({"results": results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
