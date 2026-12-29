"""가산 메뉴판에 나중에 추가한 식당의 오늘 점심 메뉴를 카카오채널에서 직접 가져옵니다.

기존 가산 수집이 끝난 다음에 실행합니다. 오늘 날짜가 확인된 식단만 넣고, 점심이 지나
채널이 로고로 돌아가도 그날 읽어 둔 메뉴와 이미지는 지우지 않습니다.
"""

from __future__ import annotations

import io
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytesseract
import requests
from PIL import Image, ImageOps

from fetch_kakao_profile_images import HEADERS, extract_meta_image, fetch_page_html, normalize_kakao_image_url
from update_doksan_menu_from_ocr import NOT_MENU, clean_line, find_tesseract, is_menu_line
from update_menu_from_ocr import COLLECTION_LOG_PATH, DATA_PATH, ROOT, load_data, save_data

SEOUL = ZoneInfo("Asia/Seoul")
IMAGE_DIR = ROOT / "menu-today" / "images"
MIN_ITEMS = 4
OCR_WIDTH = 900
DATE = re.compile(r"(\d{1,2})(?:월|/)(\d{1,2})(?:일|\(|$)")
SKIP_WORDS = (*NOT_MENU, "오늘의", "맛있게", "행복한", "하루", "조기", "소진", "재료", "공급", "대체", "런치타임", "도집밥", "도집밤", "도짐밤", "점심", "될수있", "상기", "사정")
# 여러 식당에서 되풀이되는 글자 오인식만 바로잡습니다.
FIXES = {
    "숲불": "숯불", "풍당": "퐁당", "배주김치": "배추김치", "배추김지": "배추김치", "배주김지": "배추김치",
    "비빔밤": "비빔밥", "뻐없는": "뼈없는", "뻐해장": "뼈해장", "복음": "볶음", "크립빵": "크림빵", "케칩": "케찹",
    "못국": "뭇국", "듯나물": "톳나물", "물조무침": "물초무침", "&조장": "&초장", "/조장": "/초장", "누룸지": "누룽지",
    "누릉지": "누룽지", "까리멸치": "꽈리멸치", "야재": "야채", "딸김토스트": "딸기잼토스트", "낌치": "김치", "낌지": "김치", "오배추": "배추", "개배추": "배추", "롯나물": "톳나물", "겠잎지": "깻잎지", "과리멸치": "꽈리멸치",
    "두부고림": "두부조림", "떠없는": "뼈없는", "온합잡곡": "혼합잡곡", "짓갈": "젓갈", "잠치마요": "참치마요",
}

# source: profile = 채널 프로필 사진, posts = 채널 소식
# layout: single = 한 단, columns = 아래쪽이 두 단, days = 좌우가 서로 다른 날짜
SOURCES = [
    {"name": "밥(온) 구내식당", "channel": "_BdxcvX", "file": "babon.png", "source": "profile", "layout": "columns",
     "date_box": (0.0, 0.2, 0.6, 0.27)},
    {"name": "그래도 집밥", "channel": "_xgxlXKG", "file": "jibbap.png", "source": "posts", "layout": "days",
     "building": "이앤씨드림타워7차", "address": "서울 금천구 디지털로9길 46 이앤씨드림타워7차 지하1층"},
    {"name": "그린푸드 가산", "channel": "_MnwHxj", "file": "greenfood.png", "source": "profile", "layout": "single",
     "building": "대륭테크노타운8차", "address": "서울 금천구 가마산로 96 대륭테크노타운8차 지하1층"},
    {"name": "미가푸드빌 STX", "channel": "_DWnxlxj", "file": "miga-stx.png", "source": "profile", "layout": "single",
     "building": "STX V-TOWER", "address": "서울 금천구 가산디지털1로 128 STX V-TOWER 지하1층"},
    {"name": "바른식탁", "channel": "_bXxkxhb", "file": "bareun.png", "source": "profile", "layout": "single",
     "building": "BYC하이시티", "address": "서울 금천구 가산디지털1로 131 BYC하이시티 지하1층"},
    {"name": "쉐프의 런치타임", "channel": "_VRhxon", "file": "chef-lunchtime.png", "source": "posts", "layout": "single",
     "building": "백상스타타워1차", "address": "서울 금천구 디지털로9길 65 백상스타타워1차 지하1층"},
    {"name": "씽씽푸드", "channel": "_gdqxdn", "file": "ssingssing.png", "source": "profile", "layout": "single",
     "building": "대륭테크노타운22차", "address": "서울 금천구 가산디지털1로 146 대륭테크노타운22차 1층"},
    {"name": "얌얌 한식뷔페", "channel": "_Hbden", "file": "yamyam.png", "source": "posts", "layout": "columns",
     "building": "가산아스크타워", "address": "서울 금천구 디지털로10길 37 가산아스크타워 2층"},
    {"name": "쿠킹스토리", "channel": "_xnBzGn", "file": "cooking-story.png", "source": "posts", "layout": "single",
     "building": "대륭포스트타워5차", "address": "서울 금천구 디지털로9길 68 대륭포스트타워5차 지하1층"},
]


def dates_in(text: str) -> set[tuple[int, int]]:
    return {(int(m), int(d)) for m, d in DATE.findall(re.sub(r"\s+", "", text)) if 1 <= int(m) <= 12 and 1 <= int(d) <= 31}


def ocr_rows(image: Image.Image, margin: float, psm: int) -> list[tuple[float, int, str]]:
    left = int(image.width * margin)
    image = image.crop((left, 0, image.width - left, image.height))
    scale = OCR_WIDTH / image.width
    resized = image.resize((OCR_WIDTH, round(image.height * scale)), Image.LANCZOS)
    gray = ImageOps.autocontrast(ImageOps.grayscale(resized))
    data = pytesseract.image_to_data(gray, lang="kor", config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
    rows: dict[tuple, list[tuple[float, float, str]]] = {}
    for i, text in enumerate(data["text"]):
        if text.strip():
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            rows.setdefault(key, []).append((float(data["conf"][i]), data["top"][i] + data["height"][i] / 2, text.strip()))
    return [
        (sum(c for c, _, _ in row) / len(row), round(sum(y for _, y, _ in row) / len(row) / scale), "".join(t for _, _, t in row))
        for row in rows.values()
    ]


def read_rows(image: Image.Image) -> list[tuple[float, int, str]]:
    """세 번 읽고 같은 높이의 줄은 가장 확실한 것만 남겨 (확신도, 세로 위치, 글자)로 돌려줍니다."""
    kept: list[tuple[float, int, str]] = []
    passes = [row for margin, psm in ((0, 6), (0.08, 4), (0.16, 6)) for row in ocr_rows(image, margin, psm)]
    for row in sorted(passes, key=lambda row: (row[0] < 60, -(row[0] + 2 * len(re.findall("[가-힣]", row[2]))))):
        if all(abs(row[1] - other[1]) > image.height * 0.022 for other in kept):
            kept.append(row)
    return sorted(kept, key=lambda row: row[1])


def menu_lines(rows: list[tuple[float, int, str]], excluded: list[str]) -> list[str]:
    lines: list[str] = []
    for confidence, _, compact in rows:
        if confidence < 60 or len(compact) > 24 or any(word in compact for word in SKIP_WORDS):
            continue
        line = clean_line(re.sub(r"^[^가-힣(]+|[^가-힣)]+$", "", compact))
        if "(" not in line:
            line = re.sub(r"[^가-힣]+$", "", line)
        for wrong, right in FIXES.items():
            line = line.replace(wrong, right)
        if len(line) >= 2 and is_menu_line(line, excluded) and line not in lines:
            lines.append(line)
    return lines[:18]


def split_at_gap(image: Image.Image, top: int) -> list[Image.Image]:
    """두 단 사이에서 글자가 가장 적은 세로줄을 찾아 좌우로 나눕니다."""
    width, height = image.size
    ink = ImageOps.autocontrast(ImageOps.grayscale(image.crop((0, max(top, 0), width, height)))).point(lambda v: 255 if v < 110 else 0)
    profile = ink.resize((width, 1), Image.BOX).tobytes()
    band = max(width // 60, 1)
    cut = min(range(int(width * 0.42), int(width * 0.62)), key=lambda x: sum(profile[x - band : x + band + 1]))
    return [image.crop((0, 0, cut, height)), image.crop((cut, 0, width, height))]


def styled_date(image: Image.Image, box: tuple) -> set[tuple[int, int]]:
    """장식 글씨로 적힌 날짜를 읽습니다. '월'이 '의'나 '원'으로, 0이 @로 읽히는 글씨체입니다."""
    width, height = image.size
    crop = image.crop((int(width * box[0]), int(height * box[1]), int(width * box[2]), int(height * box[3])))
    found = set()
    for scale in (1, 2):
        gray = ImageOps.autocontrast(ImageOps.grayscale(crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)))
        text = re.sub(r"\s+", "", pytesseract.image_to_string(gray, lang="kor", config="--psm 6")).replace("@", "0")
        found |= {(int(m), int(d)) for m, d in re.findall(r"(\d{1,2})[월의원](\d{1,2})[일잃잎잊의]", text)}
    return found


def read_menu(image: Image.Image, source: dict, today: tuple[int, int], dated: bool, excluded: list[str]) -> list[str]:
    """오늘 식단이면 메뉴를, 아니면 빈 목록을 돌려줍니다."""
    width, height = image.size
    if source["layout"] == "days":
        for box in ((0, 0, width // 2, height), (width // 2, 0, width, height)):
            rows = read_rows(image.crop(box))
            if dates_in(" ".join(text for _, _, text in rows)) == {today}:
                return menu_lines(rows, excluded)
        return []

    rows = read_rows(image)
    found = dates_in(" ".join(text for _, _, text in rows))
    if source.get("date_box"):
        found |= styled_date(image, source["date_box"])
    if (found and today not in found) or (not found and not dated):
        return []
    top = max([y for _, y, text in rows if (dates_in(text) or "메뉴" in text) and y < height * 0.4], default=-1)
    if source.get("date_box"):
        top = int(height * source["date_box"][3])
    if source["layout"] == "columns":
        return menu_lines([row for half in split_at_gap(image, top) for row in read_rows(half) if row[1] > top], excluded)
    return menu_lines([row for row in rows if row[1] > top], excluded)


def download(url: str) -> Image.Image:
    response = requests.get(normalize_kakao_image_url(url), headers=HEADERS, timeout=30)
    if response.status_code == 404:
        response = requests.get(url, headers=HEADERS, timeout=30)
    response.raise_for_status()
    return Image.open(io.BytesIO(response.content)).convert("RGB")


def candidates(source: dict, now: datetime) -> list[tuple[str, bool]]:
    """(이미지 주소, 제목에서 오늘 날짜를 확인했는지) 목록을 돌려줍니다."""
    page_url = f"https://pf.kakao.com/{source['channel']}"
    if source["source"] == "profile":
        url = extract_meta_image(page_url, fetch_page_html(page_url))
        return [(url, False)] if url else []
    response = requests.get(
        f"https://pf.kakao.com/rocket-web/web/profiles/{source['channel']}/posts", headers=HEADERS, timeout=30
    )
    response.raise_for_status()
    found: list[tuple[str, bool]] = []
    for post in response.json().get("items", [])[:6]:
        title = post.get("title") or ""
        if "저녁" in title or "석식" in title:
            continue
        dated = (now.month, now.day) in dates_in(title)
        published = datetime.fromtimestamp((post.get("published_at") or 0) / 1000, SEOUL)
        if not dated and now - published > timedelta(days=4):
            continue
        for media in post.get("media", [])[:2]:
            url = media.get("xlarge_url") or media.get("url")
            if url:
                found.append((url, dated))
    return found


def ensure_restaurant(data: dict, source: dict) -> dict:
    restaurant = next((r for r in data["restaurants"] if r.get("name") == source["name"]), None)
    if restaurant is None:
        restaurant = {"name": source["name"], "menu": []}
        data["restaurants"].append(restaurant)
    if source.get("building"):
        restaurant["building"] = source["building"]
        restaurant["address"] = source["address"]
        restaurant["map_query"] = f"{source['name']} {source['building']}"
        restaurant.pop("map_url", None)
    restaurant["status"] = "ready"
    restaurant["preview_image"] = f"./images/{source['file']}"
    return restaurant


def main() -> None:
    pytesseract.pytesseract.tesseract_cmd = find_tesseract()
    now = datetime.now(SEOUL)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    data = load_data()
    collection = json.loads(COLLECTION_LOG_PATH.read_text(encoding="utf-8-sig")) if COLLECTION_LOG_PATH.exists() else {"sources": []}
    names = {source["name"] for source in SOURCES}
    logs = [entry for entry in data.get("ocr_log", []) if entry.get("name") not in names]
    collected = [entry for entry in collection.get("sources", []) if entry.get("name") not in names]

    for source in SOURCES:
        restaurant = ensure_restaurant(data, source)
        output = IMAGE_DIR / source["file"]
        entry = {
            "name": source["name"],
            "page_url": f"https://pf.kakao.com/{source['channel']}",
            "output": str(output.relative_to(ROOT)).replace("\\", "/"),
            "status": "updated",
            "fetched_at": stamp,
        }
        recorded_today = str(restaurant.get("menu_recorded_at", "")).startswith(now.strftime("%Y-%m-%d"))
        menu: list[str] = []
        fallback: Image.Image | None = None
        try:
            for url, dated in candidates(source, now):
                image = download(url)
                fallback = fallback or image
                excluded = [source["name"], restaurant.get("building", "")]
                menu = read_menu(image, source, (now.month, now.day), dated, excluded)
                if len(menu) >= MIN_ITEMS:
                    entry["image_url"] = url
                    image.save(output, format="PNG")
                    break
                menu = []
        except Exception as exc:  # 한 식당의 문제로 나머지 식당까지 멈추지 않게 합니다.
            entry.update(status="skipped", reason=str(exc), kept_existing_image=output.exists())

        if menu:
            restaurant.update(menu=menu, message="", menu_recorded_at=stamp, menu_recorded_source_fetched_at=stamp)
            reason = ""
        elif recorded_today and restaurant.get("menu"):
            reason = "already_recorded"
        else:
            restaurant.update(menu=[], message="오늘 메뉴 미수집 상태입니다.")
            reason = "today_menu_not_found"
            if fallback is not None:
                fallback.save(output, format="PNG")
        restaurant.pop("menu_sections", None)
        logs.append({
            "name": source["name"], "items": len(restaurant["menu"]), "updated": bool(restaurant["menu"]),
            "used_existing_fallback": reason == "already_recorded", "reason": reason, "source_fetched_at": stamp,
        })
        collected.append(entry)
        print(source["name"], len(restaurant["menu"]), reason or "ok", restaurant["menu"])

    data["ocr_log"] = logs
    save_data(data)
    COLLECTION_LOG_PATH.write_text(json.dumps({"sources": collected}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
