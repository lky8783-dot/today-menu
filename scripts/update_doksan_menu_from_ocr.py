from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytesseract
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
MENU_DIR = ROOT / "doksan-menu"
DATA_PATH = MENU_DIR / "menu_today.json"
LOG_PATH = MENU_DIR / "collection_log.json"
OVERRIDES_PATH = MENU_DIR / "manual_menu_overrides.json"
SEOUL = ZoneInfo("Asia/Seoul")
WEEKDAYS = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]
OCR_WIDTH = 800
DATE = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")
NOT_MENU = ("상황", "변경", "변검", "수급", "양해", "식자재", "오늘도", "후식:")
NOISE = {
    "메뉴", "구내식당", "오늘의 메뉴", "점심", "중식", "석식", "원산지", "공지",
    "카카오톡 채널", "친구추가", "좋아요", "공유", "댓글", "더보기",
}
REPLACEMENTS = {
    "숫로제": "숏로제",
    "새쌈박": "새싹함박",
    "슷로제": "숏로제",
    "새쌍함박": "새싹함박",
    "짱&면": "짬뽕&면",
    "마늘쯤": "마늘쫑",
    "샐러트": "샐러드",
    "김밀이": "김말이",
    "공나물": "콩나물",
    "무밀랭이": "무말랭이",
    "무짐": "무침",
    "숭능": "숭늉",
    "북은지": "묵은지",
    "떡괄비": "떡갈비",
    "틀기름": "들기름",
    "고주장": "고추장",
    "관장고주지": "간장고추지",
    "탄산올료": "탄산음료",
    "미슷가루": "미숫가루",
}


def find_tesseract() -> str:
    for candidate in [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path("/usr/bin/tesseract"),
    ]:
        if candidate.exists():
            return str(candidate)
    return "tesseract"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def clean_line(value: str) -> str:
    value = re.sub(r"[|•·●■◆▶▷※]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" -_:;,./")
    value = value.strip(" {}[]\\")
    value = re.sub(r"\s+[A-Z]{2,4}$", "", value)
    for source, target in REPLACEMENTS.items():
        value = value.replace(source, target)
    value = re.sub(r"^릉지", "누룽지", value)
    value = re.sub(r"한강라$", "한강라면", value)
    return value


def is_menu_line(value: str, excluded_terms: list[str]) -> bool:
    if not value or len(value) < 2 or len(value) > 38:
        return False
    if value in NOISE:
        return False
    if any(term and term.replace(" ", "") in value.replace(" ", "") for term in excluded_terms):
        return False
    if re.search(r"\d{1,2}\s*월\s*\d{1,2}\s*일|\d{1,2}\s*/\s*\d{1,2}|[월화수목금토일]요일", value):
        return False
    if re.fullmatch(r"[\d\s:./~-]+", value):
        return False
    if any(token in value for token in ["http", "카카오", "채널", "문의", "영업시간", "전화", "식권", "식단은", "변경될 수"]):
        return False
    return bool(re.search(r"[가-힣]", value))


def read_lines(image_path: Path) -> list[tuple[float, str]]:
    """양옆 장식을 뺀 가운데를 읽어 (확신도, 줄) 목록으로 돌려줍니다."""
    image = Image.open(image_path).convert("RGB")
    width, height = image.size
    margin = int(width * 0.12)
    image = image.crop((margin, 0, width - margin, height))
    image = image.resize((OCR_WIDTH, round(height * OCR_WIDTH / image.width)), Image.LANCZOS)
    gray = ImageOps.autocontrast(ImageOps.grayscale(image))
    data = pytesseract.image_to_data(gray, lang="kor", config="--psm 6", output_type=pytesseract.Output.DICT)
    rows: dict[tuple[int, int, int], list[tuple[float, str]]] = {}
    for index, text in enumerate(data["text"]):
        if text.strip():
            key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
            rows.setdefault(key, []).append((float(data["conf"][index]), text.strip()))
    return [(sum(c for c, _ in row) / len(row), " ".join(t for _, t in row)) for row in rows.values()]


def ocr_lines(image_path: Path, excluded_terms: list[str]) -> tuple[list[str], str]:
    rows = read_lines(image_path)
    # 식당 이름과 날짜가 적힌 머리글 다음부터가 메뉴입니다.
    header = 0
    for index, (_, text) in enumerate(rows[: len(rows) // 2]):
        if re.search(r"\d월\d+일|메뉴$", text.replace(" ", "")) or DATE.search(text):
            header = index + 1
    lines: list[str] = []
    for confidence, raw in rows[header:]:
        compact = raw.replace(" ", "")
        # 확신도가 낮은 줄은 무늬, 띄어쓰기가 많은 긴 줄은 메뉴 설명입니다.
        if confidence < 70 or (len(compact) > 15 and not re.search(r"[/·ㆍ&]", compact)):
            continue
        if any(word in compact for word in NOT_MENU) or compact.endswith("후식"):
            continue
        line = clean_line(re.sub(r"^[^가-힣(]+|[^가-힣)\d]+$", "", compact))
        if len(line) >= 3 and is_menu_line(line, excluded_terms) and line not in lines:
            lines.append(line)
    return lines[:18], "\n".join(text for _, text in rows)


def other_day(text: str, now: datetime) -> str:
    """이미지에 오늘이 아닌 날짜가 적혀 있으면 'N월 N일'을 돌려줍니다."""
    match = DATE.search(text)
    if not match or (int(match[1]), int(match[2])) == (now.month, now.day):
        return ""
    return f"{int(match[1])}월 {int(match[2])}일"


def has_today_marker(text: str, now: datetime) -> bool:
    compact = re.sub(r"\s+", "", text)
    markers = [
        f"{now.month}월{now.day}일",
        f"{now.month}/{now.day}",
        WEEKDAYS[now.weekday()],
    ]
    return any(marker.replace(" ", "") in compact for marker in markers)


def main() -> None:
    pytesseract.pytesseract.tesseract_cmd = find_tesseract()
    data = read_json(DATA_PATH)
    collection = {
        entry.get("name", ""): entry
        for entry in read_json(LOG_PATH).get("sources", [])
    }
    overrides = read_json(OVERRIDES_PATH) if OVERRIDES_PATH.exists() else {}
    now = datetime.now(SEOUL)
    logs: list[dict] = []

    data["date_label"] = f"{now.year}년 {now.month}월 {now.day}일 {WEEKDAYS[now.weekday()]}"
    for restaurant in data.get("restaurants", []):
        name = restaurant["name"]
        image_path = MENU_DIR / restaurant.get("preview_image", "").removeprefix("./")
        source = collection.get(name, {})
        existing_menu = list(restaurant.get("menu", []))
        image_missing = not image_path.exists()
        collection_failed = source.get("status") != "updated"
        if image_missing or collection_failed:
            if existing_menu:
                # Keep the last valid menu when the image fetch failed; clearing
                # it would erase the best available snapshot.
                reason = "collection_failed_preserved_existing" if collection_failed else "image_missing_preserved_existing"
                restaurant["message"] = "오늘 메뉴를 새로 가져오지 못해 이전 기준 메뉴를 표시합니다."
                logs.append(
                    {
                        "name": name,
                        "items": len(existing_menu),
                        "updated": False,
                        "used_existing_fallback": True,
                        "reason": reason,
                        "source_fetched_at": source.get("fetched_at", ""),
                    }
                )
            else:
                restaurant["menu"] = []
                restaurant["message"] = "오늘 메뉴 이미지를 가져오지 못했습니다."
                logs.append(
                    {
                        "name": name,
                        "updated": False,
                        "reason": "image_missing" if image_missing else "collection_failed",
                    }
                )
            continue

        lines, raw_text = ocr_lines(
            image_path,
            [name, restaurant.get("building", "")],
        )
        today_marker = has_today_marker(raw_text, now)
        manual = overrides.get(now.strftime("%Y-%m-%d"), {}).get(name)
        if manual:
            lines = manual.get("menu", lines)
            today_marker = True

        listed_day = "" if manual else other_day(raw_text, now)
        if len(lines) >= 4:
            restaurant["menu"] = lines
            if listed_day:
                restaurant["message"] = f"{listed_day} 식단입니다. 오늘 식단은 아직 올라오지 않았습니다."
            else:
                restaurant["message"] = "" if today_marker else "최신 공개 식단 이미지의 텍스트입니다. 날짜는 원본 이미지를 확인해 주세요."
        else:
            restaurant["menu"] = []
            restaurant["message"] = "지금은 채널에 식단 이미지가 없습니다. 점심 무렵에 올라오면 자동으로 표시됩니다."
        logs.append(
            {
                "name": name,
                "items": len(lines) if len(lines) >= 4 else 0,
                "updated": len(lines) >= 4,
                "today_marker": today_marker,
                "source_fetched_at": source.get("fetched_at", ""),
            }
        )

    data["ocr_log"] = logs
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"restaurants": len(data.get("restaurants", [])), "logs": logs}, ensure_ascii=False))


if __name__ == "__main__":
    main()
