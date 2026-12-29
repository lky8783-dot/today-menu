from __future__ import annotations

import io
import json
import os
import re
from datetime import datetime
from html import unescape
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MENU_DIR = ROOT / "doksan-menu"
DATA_PATH = MENU_DIR / "menu_today.json"
LOG_PATH = MENU_DIR / "collection_log.json"
SEOUL = ZoneInfo("Asia/Seoul")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/135.0.0.0 Safari/537.36"
    )
}


def load_data() -> dict:
    return json.loads(DATA_PATH.read_text(encoding="utf-8-sig"))


def extract_meta_image(page_url: str, html: str) -> str | None:
    patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.IGNORECASE)
        if match:
            return urljoin(page_url, unescape(match.group(1)))
    return None


def normalize_image_url(image_url: str) -> str:
    return re.sub(r"img_(?:m|l|xl)\.jpg$", "img.jpg", image_url)


def download_image(image_url: str, output_path: Path, fallback_url: str = "") -> None:
    response = requests.get(image_url, headers=HEADERS, timeout=30)
    if response.status_code == 404 and fallback_url:
        # 원본 크기를 주지 않는 채널은 페이지가 알려 준 크기로 받습니다.
        response = requests.get(fallback_url, headers=HEADERS, timeout=30)
    response.raise_for_status()
    image = Image.open(io.BytesIO(response.content)).convert("RGB")
    width, height = image.size
    if width == height and width <= 600:
        raise RuntimeError("channel_default_image")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(output_path.name + ".tmp")
    try:
        image.save(tmp_path, format="PNG")
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def main() -> None:
    data = load_data()
    results: list[dict] = []

    for restaurant in data.get("restaurants", []):
        page_url = restaurant.get("channel_url", "")
        output = MENU_DIR / restaurant.get("preview_image", "").removeprefix("./")
        try:
            response = requests.get(page_url, headers=HEADERS, timeout=30)
            response.raise_for_status()
            image_url = extract_meta_image(page_url, response.text)
            if not image_url:
                raise RuntimeError("menu_image_not_found")
            listed_url = image_url
            image_url = normalize_image_url(image_url)
            download_image(image_url, output, listed_url)
            results.append(
                {
                    "name": restaurant["name"],
                    "page_url": page_url,
                    "image_url": image_url,
                    "output": str(output.relative_to(ROOT)).replace("\\", "/"),
                    "status": "updated",
                    "fetched_at": datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        except Exception as exc:
            # Never delete a previously collected image when a fetch fails:
            # pf.kakao.com can time out from GitHub Actions, and removing the
            # image in that case destroys the last valid menu snapshot.
            results.append(
                {
                    "name": restaurant.get("name", ""),
                    "page_url": page_url,
                    "output": str(output.relative_to(ROOT)).replace("\\", "/"),
                    "status": "skipped",
                    "reason": str(exc),
                    "kept_existing_image": output.exists(),
                }
            )

    LOG_PATH.write_text(
        json.dumps({"sources": results}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"results": results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
