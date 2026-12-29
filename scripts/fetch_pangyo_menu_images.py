"""판교 구내식당의 주간 식단표를 공개 채널 글과 게시판에서 받습니다.

모든 식당이 요일별 주간표를 올리므로 표 이미지를 그대로 저장하고, PDF 는 이미지로 바꾸면서
글자 위치를 weekly_text.json 에 함께 남깁니다. 오늘 메뉴를 고르는 일은
update_pangyo_menu_from_ocr.py 가 합니다. 받지 못한 날에도 기존 표는 지우지 않습니다.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.parse import quote, urljoin
from zoneinfo import ZoneInfo

import pypdfium2
import requests
from PIL import Image

import weekly_menu_table

ROOT = Path(__file__).resolve().parents[1]
MENU_DIR = ROOT / "pangyo-menu"
DATA_PATH = MENU_DIR / "menu_today.json"
LOG_PATH = MENU_DIR / "collection_log.json"
TEXT_PATH = MENU_DIR / "weekly_text.json"
SEOUL = ZoneInfo("Asia/Seoul")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/135.0.0.0 Safari/537.36"
    )
}
PDF_WIDTH = 1600
SMILECOOK_RSS = "https://slashpage.com/smilecook/d7916x82rzgv24kpyg3j.rss"
# 판교테크노밸리 게시글 한 건에 세 건물의 식단표가 첨부됩니다. 파일 이름으로 구분합니다.
TECHNOVALLEY_FILES = {
    "글로벌R&D센터 구내식당": r"글로벌",
    "경기창조경제혁신센터 구내식당": r"창조경제",
    "스타트업캠퍼스 구내식당": r"스타트업",
}

session = requests.Session()
session.headers.update(HEADERS)


def get(url: str, **kwargs) -> requests.Response:
    """일시적인 시간 초과는 한 번 더 시도합니다."""
    for attempt in range(2):
        try:
            response = session.get(url, timeout=30, **kwargs)
            response.raise_for_status()
            return response
        except (requests.ConnectionError, requests.Timeout):
            if attempt:
                raise
            time.sleep(3)
    raise RuntimeError("unreachable")


def open_table(content: bytes) -> tuple[Image.Image, list[dict]]:
    if not content.startswith(b"%PDF"):
        return Image.open(io.BytesIO(content)).convert("RGB"), []
    page = pypdfium2.PdfDocument(content)[0]
    width, height = page.get_size()
    scale = PDF_WIDTH / width
    text_page = page.get_textpage()
    words = []
    for index in range(text_page.count_rects()):
        left, bottom, right, top = text_page.get_rect(index)
        text = " ".join(text_page.get_text_bounded(left, bottom, right, top).split())
        if text:
            words.append(
                {
                    "text": text,
                    "x0": round(left * scale),
                    "y0": round((height - top) * scale),
                    "x1": round(right * scale),
                    "y1": round((height - bottom) * scale),
                }
            )
    return page.render(scale=scale).to_pil().convert("RGB"), words


def kakao_weekly(restaurant: dict) -> list[dict]:
    channel = restaurant["channel_url"].rstrip("/").rsplit("/", 1)[-1]
    posts = get(f"https://pf.kakao.com/rocket-web/web/profiles/{channel}/posts?includePinnedPost=true").json()
    found = [
        {
            "title": post["title"],
            "url": media.get("xlarge_url") or media["url"],
            "published": datetime.fromtimestamp(post["published_at"] / 1000, SEOUL),
        }
        for post in posts.get("items", [])
        if "주간메뉴" in (post.get("title") or "").replace(" ", "")
        for media in post.get("media", [])[:1]
        if media.get("type") == "image"
    ]
    for item in found:
        item["url"] = re.sub(r"img_(?:m|l|xl)\.jpg$", "img.jpg", item["url"])
    return sorted(found, key=lambda item: item["published"], reverse=True)


def smilecook(_: dict) -> list[dict]:
    feed = get(SMILECOOK_RSS).text
    found = []
    for item in re.findall(r"<item>(.*?)</item>", feed, flags=re.DOTALL):
        image = re.search(r'<img src="([^"?]+)', item)
        published = re.search(r"<pubDate>(.*?)</pubDate>", item)
        if image and published:
            found.append(
                {
                    "title": "",
                    "url": image[1] + "?q=90&s=2000x2000&t=inside&f=jpeg",
                    "published": parsedate_to_datetime(published[1]).astimezone(SEOUL),
                }
            )
    return found


def seven_venture(restaurant: dict) -> list[dict]:
    page_url = restaurant["channel_url"]
    response = get(page_url)
    html = response.content.decode("cp949", "replace")
    found = []
    for href in re.findall(r"href='(download\.php\?[^']*bbs_menu01[^']*)'", html):
        base, _, filename = unescape(href).partition("filename=")
        if filename.lower().endswith((".pdf", ".png", ".jpg", ".jpeg")):
            url = urljoin(page_url, base) + "filename=" + quote(filename.encode("cp949"))
            found.append({"title": filename, "url": url, "published": None})
    return found


def technovalley(restaurant: dict) -> list[dict]:
    html = get(restaurant["channel_url"]).text
    pattern = TECHNOVALLEY_FILES[restaurant["name"]]
    found = []
    for href, title in re.findall(r'<a href="([^"]*board/read[^"]*)"[^>]*title="([^"]*)"', html):
        if "주간메뉴" not in title.replace(" ", ""):
            continue
        read_url = unescape(href)
        # 첨부 파일은 게시글을 먼저 연 접속에서만 받을 수 있습니다.
        page = get(read_url).text
        for link, name in re.findall(r'<a href="([^"]*BASIC_ATTACH[^"]*)"[^>]*title="([^"]*)"', page):
            if re.search(pattern, name):
                found.append({"title": name, "url": unescape(link), "referer": read_url, "published": None})
        break
    return found


COLLECTORS = {
    "pf.kakao.com": kakao_weekly,
    "slashpage.com": smilecook,
    "pvv.co.kr": seven_venture,
    "pangyotechnovalley.org": technovalley,
}


def collector_for(url: str):
    for host, collector in COLLECTORS.items():
        if host in url:
            return collector
    raise RuntimeError("unknown_source")


def fetch_table(restaurant: dict, output: Path) -> tuple[dict, list[dict]]:
    candidates = collector_for(restaurant["channel_url"])(restaurant)
    if not candidates:
        raise RuntimeError("weekly_menu_post_not_found")
    # 식단표가 아닌 공지 사진이 섞일 수 있어 표가 보이는 첫 번째 글을 씁니다.
    for item in candidates[:3]:
        headers = {"Referer": item["referer"]} if item.get("referer") else {}
        image, words = open_table(get(item["url"], headers=headers).content)
        grid = weekly_menu_table.find_grid(image)
        if grid is None:
            continue
        if image.height > image.width:
            # 종이를 찍은 사진은 표 둘레만 남깁니다.
            margin = (grid.bottom - grid.top) // 8
            image = image.crop(
                (
                    0,
                    max(round((grid.top - margin) / grid.scale), 0),
                    image.width,
                    min(round((grid.bottom + margin) / grid.scale), image.height),
                )
            )
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output.with_name(output.name + ".tmp")
        try:
            image.save(tmp_path, format="PNG", optimize=True)
            os.replace(tmp_path, output)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()
        return item, words
    raise RuntimeError("weekly_table_not_found")


def main() -> None:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8-sig"))
    texts = json.loads(TEXT_PATH.read_text(encoding="utf-8")) if TEXT_PATH.exists() else {}
    results: list[dict] = []

    for restaurant in data.get("restaurants", []):
        name = restaurant["name"]
        output = MENU_DIR / restaurant["preview_image"].removeprefix("./")
        entry = {
            "name": name,
            "page_url": restaurant.get("channel_url", ""),
            "source_type": restaurant.get("source_type", "kakao_channel"),
            "output": str(output.relative_to(ROOT)).replace("\\", "/"),
        }
        try:
            item, words = fetch_table(restaurant, output)
            texts[name] = {"title": item["title"], "words": words}
            entry |= {
                "image_url": item["url"],
                "status": "updated",
                "fetched_at": datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S"),
            }
        except Exception as exc:
            # 받지 못해도 기존 표를 남깁니다. 같은 주라면 그 표로 오늘 메뉴를 보여 줄 수 있습니다.
            entry |= {"status": "skipped", "reason": str(exc), "kept_existing_image": output.exists()}
        results.append(entry)

    TEXT_PATH.write_text(json.dumps(texts, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    LOG_PATH.write_text(
        json.dumps({"sources": results}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"results": results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
