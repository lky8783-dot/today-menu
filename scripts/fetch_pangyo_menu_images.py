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
MENU_DIR = ROOT / "pangyo-menu"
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

# 판교 구내식당은 두 종류의 공개 소스를 함께 다룹니다.
# - kakao_channel: pf.kakao.com 채널 홈의 og:image 를 기존 지역과 동일하게 수집합니다.
# - web_board: pvv.co.kr(판교세븐벤처밸리 게시판), pangyotechnovalley.org(공공건물 주간메뉴표),
#   slashpage.com(스마일쿡 식단표) 같은 웹 게시판/페이지 소스입니다.
#   게시판별 첨부파일(PDF/PNG) 구조가 달라 아직 자동 이미지 수집 대상에서 제외하며,
#   절대 기존 이미지를 삭제하지 않고 skipped 로 기록만 남깁니다.
SUPPORTED_SOURCE_TYPES = {"kakao_channel"}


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


def download_image(image_url: str, output_path: Path) -> None:
    response = requests.get(image_url, headers=HEADERS, timeout=30)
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
        source_type = restaurant.get("source_type", "kakao_channel")
        output = MENU_DIR / restaurant.get("preview_image", "").removeprefix("./")

        if source_type not in SUPPORTED_SOURCE_TYPES:
            # 웹 게시판 소스는 자동 이미지 수집을 건너뜁니다. 기존에 받아 둔
            # 이미지가 있으면 그대로 보존합니다.
            results.append(
                {
                    "name": restaurant.get("name", ""),
                    "page_url": page_url,
                    "source_type": source_type,
                    "output": str(output.relative_to(ROOT)).replace("\\", "/"),
                    "status": "skipped",
                    "reason": f"web_board_source_not_auto_collected ({source_type})",
                    "kept_existing_image": output.exists(),
                }
            )
            continue

        try:
            response = requests.get(page_url, headers=HEADERS, timeout=30)
            response.raise_for_status()
            image_url = extract_meta_image(page_url, response.text)
            if not image_url:
                raise RuntimeError("menu_image_not_found")
            image_url = normalize_image_url(image_url)
            download_image(image_url, output)
            results.append(
                {
                    "name": restaurant["name"],
                    "page_url": page_url,
                    "source_type": source_type,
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
                    "source_type": source_type,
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
