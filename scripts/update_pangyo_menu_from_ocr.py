from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytesseract
from PIL import Image

import weekly_menu_table

ROOT = Path(__file__).resolve().parents[1]
MENU_DIR = ROOT / "pangyo-menu"
DATA_PATH = MENU_DIR / "menu_today.json"
LOG_PATH = MENU_DIR / "collection_log.json"
TEXT_PATH = MENU_DIR / "weekly_text.json"
OVERRIDES_PATH = MENU_DIR / "manual_menu_overrides.json"
SEOUL = ZoneInfo("Asia/Seoul")
WEEKDAYS = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]
NOISE = {
    "메뉴", "구내식당", "오늘의 메뉴", "점심", "중식", "석식", "원산지", "공지",
    "카카오톡 채널", "친구추가", "좋아요", "공유", "댓글", "더보기",
}
REPLACEMENTS = {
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
    "숭등": "숭늉",
    "숙늄": "숭늉",
    "옥미밥": "흑미밥",
    "폭미밥": "흑미밥",
    "야재": "야채",
    "북을": "볶음",
    "전사채": "천사채",
    "떡북이": "떡볶이",
    "생션": "생선",
    "너켓": "너겟",
    "얄새우": "알새우",
    "봇국": "뭇국",
}
PATTERNS = [
    (r"(?:북|복|부|볶)[음읍]$", "볶음"),
    (r"조립$", "조림"),
    (r"(?:풀|즐)기", "줄기"),
    (r"(?:쓸|셀|쌜)러드", "샐러드"),
    (r"[각짝팍곽]두기", "깍두기"),
    (r"혀미[밤밥]", "현미밥"),
    (r"보리밤", "보리밥"),
    (r"열갈이", "얼갈이"),
    (r"케[잠참잡]$", "케찹"),
    (r"(?<=[가-힣])(?:6:|8:|8;)\s*(?=[가-힣])", "&"),
    (r"^전과류", "건과류"),
    (r"[탱랑]공채", "탕평채"),
    (r"같릭", "갈릭"),
]
CLOSED_WORDS = ("운영없음", "미운영", "단축운영", "코너운영", "CLOSE", "휴무")
HOLIDAY_WORDS = ("새해", "기원", "신정", "성탄", "명절", "추석", "설날", "연휴", "휴무")
MESSAGES = {
    "no_menu_today": "이번 주 식단표에 오늘 점심 메뉴가 없습니다. 휴무일 수 있으니 식단 이미지를 확인해 주세요.",
    "not_this_week": "이번 주 식단표가 아직 올라오지 않았습니다. 위 이미지는 다른 주의 식단표입니다.",
    "not_listed": "식단표에 오늘 날짜가 없습니다.",
    "no_table": "식단표를 읽지 못했습니다. 식단 이미지를 확인해 주세요.",
    "date_unreadable": "식단표의 날짜를 읽지 못했습니다. 식단 이미지를 확인해 주세요.",
    "image_missing": "식단표 이미지를 아직 가져오지 못했습니다.",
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
    for pattern, target in PATTERNS:
        value = re.sub(pattern, target, value)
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


def menu_lines(raw_lines: list[str], excluded_terms: list[str]) -> list[str]:
    # 쉬는 날 칸에는 메뉴 대신 인사말이나 휴무 안내가 들어갑니다.
    if len(raw_lines) < 8 and any(word in "".join(raw_lines) for word in HOLIDAY_WORDS):
        return []
    lines: list[str] = []
    for raw in raw_lines:
        line = clean_line(raw)
        if any(word in line.replace(" ", "") for word in CLOSED_WORDS):
            continue
        # 휴무 그림에서 읽힌 조각 글자를 거릅니다.
        if len(re.findall(r"[가-힣]", line)) < max(2, len(line.replace(" ", "")) * 0.5):
            continue
        if is_menu_line(line, excluded_terms) and line not in lines:
            lines.append(line)
    return lines[:30]


def main() -> None:
    pytesseract.pytesseract.tesseract_cmd = find_tesseract()
    data = read_json(DATA_PATH)
    collection = (
        {entry.get("name", ""): entry for entry in read_json(LOG_PATH).get("sources", [])}
        if LOG_PATH.exists()
        else {}
    )
    texts = read_json(TEXT_PATH) if TEXT_PATH.exists() else {}
    overrides = read_json(OVERRIDES_PATH) if OVERRIDES_PATH.exists() else {}
    now = datetime.now(SEOUL)
    logs: list[dict] = []

    data["date_label"] = f"{now.year}년 {now.month}월 {now.day}일 {WEEKDAYS[now.weekday()]}"
    for restaurant in data.get("restaurants", []):
        name = restaurant["name"]
        image_path = MENU_DIR / restaurant.get("preview_image", "").removeprefix("./")
        table = texts.get(name, {})
        result: dict = {"state": "image_missing", "lines": []}
        if image_path.exists():
            result = weekly_menu_table.read_today(
                Image.open(image_path), now.date(), table.get("words"), table.get("title", "")
            )
        lines = menu_lines(result["lines"], [name, restaurant.get("building", "")])
        manual = overrides.get(now.strftime("%Y-%m-%d"), {}).get(name)
        if manual:
            lines, result["state"] = manual.get("menu", lines), "ok"

        state = result["state"]
        if state == "ok" and len(lines) < 3:
            state = "no_menu_today"
        # 표의 날짜가 오늘과 맞을 때만 메뉴를 보여 줍니다. 지난 메뉴를 오늘 것으로 남기지 않습니다.
        restaurant["menu"] = lines if state == "ok" else []
        restaurant["message"] = "" if state == "ok" else MESSAGES[state]
        logs.append(
            {
                "name": name,
                "items": len(restaurant["menu"]),
                "updated": state == "ok",
                "state": state,
                "week_start": result.get("monday", ""),
                "source_fetched_at": collection.get(name, {}).get("fetched_at", ""),
            }
        )

    data["ocr_log"] = logs
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"restaurants": len(data.get("restaurants", [])), "logs": logs}, ensure_ascii=False))


if __name__ == "__main__":
    main()
