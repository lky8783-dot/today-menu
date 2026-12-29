"""주간 식단표(요일별 표) 이미지에서 오늘 점심 메뉴만 읽습니다.

표의 세로선으로 요일 칸을, 맨 왼쪽 구분 칸의 가로선으로 조식/중식/석식 줄을 찾습니다.
PDF 식단표는 글자 위치(words)를 함께 넘기면 글자 인식 대신 원문을 그대로 씁니다.
머리글에서 읽은 날짜가 오늘과 맞지 않으면 메뉴를 만들지 않습니다.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pytesseract
from PIL import Image, ImageFilter, ImageOps

TABLE_WIDTH = 1600
MIN_DAYS = 3


@dataclass
class Grid:
    image: Image.Image
    scale: float
    columns: list[tuple[int, int]]
    top: int
    bottom: int
    label: tuple[int, int] | None
    segments: list[tuple[int, int]]


def _ridge(gray: np.ndarray, distance: int, axis: int) -> np.ndarray:
    """양옆보다 뚜렷하게 어두운 가는 선만 남깁니다."""
    before = np.roll(gray, distance, axis=axis)
    after = np.roll(gray, -distance, axis=axis)
    return np.minimum(before, after) - gray > 22


def _spread(mask: np.ndarray, size: int, axis: int) -> np.ndarray:
    """사진처럼 조금 기울어진 선도 이어지도록 넓힙니다."""
    result = mask.copy()
    for step in range(1, size + 1):
        result |= np.roll(mask, step, axis=axis) | np.roll(mask, -step, axis=axis)
    return result


def _longest_run(values: np.ndarray, max_gap: int) -> tuple[int, int]:
    points = np.flatnonzero(values)
    if not len(points):
        return 0, 0
    breaks = np.flatnonzero(np.diff(points) > max_gap)
    starts = np.r_[points[0], points[breaks + 1]]
    ends = np.r_[points[breaks], points[-1]]
    best = int(np.argmax(ends - starts))
    return int(starts[best]), int(ends[best])


def _group(points: list[int], gap: int) -> list[int]:
    groups: list[list[int]] = []
    for point in points:
        if groups and point - groups[-1][-1] <= gap:
            groups[-1].append(point)
        else:
            groups.append([point])
    return [sum(group) // len(group) for group in groups]


def _day_columns(lines: list[int]) -> list[int]:
    """간격이 거의 같은 세로선이 가장 길게 이어지는 구간이 요일 칸입니다."""
    best: list[int] = []
    for i, start in enumerate(lines):
        for second in lines[i + 1 :]:
            width = second - start
            if width < TABLE_WIDTH * 0.08:
                continue
            chain = [start, second]
            while len(chain) < 8:
                target = chain[-1] + width
                close = [x for x in lines if abs(x - target) <= width * 0.07]
                if not close:
                    break
                chain.append(min(close, key=lambda x: abs(x - target)))
            if len(chain) > len(best):
                best = chain
    return best


def find_grid(source: Image.Image) -> Grid | None:
    scale = TABLE_WIDTH / source.width
    image = source.convert("RGB").resize((TABLE_WIDTH, round(source.height * scale)), Image.LANCZOS)
    gray = np.asarray(ImageOps.grayscale(image), dtype=np.int16)
    height, width = gray.shape

    vertical = _spread(_ridge(gray, 6, 1), 3, 1)
    runs = {x: _longest_run(vertical[:, x], 9) for x in range(8, width - 8)}
    long_enough = [x for x, (a, b) in runs.items() if b - a >= height * 0.2 and vertical[a:b, x].mean() >= 0.88]
    lines = _group(long_enough, 5)
    days = _day_columns(lines)
    if len(days) - 1 < MIN_DAYS:
        return None
    # 휴무 그림에 가려 보이지 않는 오른쪽 칸은 같은 너비로 이어 붙입니다.
    day_width = (days[-1] - days[0]) // (len(days) - 1)
    while len(days) < 6 and days[-1] + day_width <= width:
        days.append(days[-1] + day_width)
    days = days[:6]  # 월~금
    inner = [runs[x] for x in days[1:-1] if x in runs and runs[x][1] - runs[x][0] >= height * 0.2]
    top = int(np.median([a for a, _ in inner]))
    bottom = int(np.median([b for _, b in inner]))

    label = None
    segments: list[tuple[int, int]] = []
    left_edges = [x for x in lines if x < days[0] - 40]
    if left_edges:
        left = left_edges[0]
        label_width = days[0] - left
        strip_end = left + int(label_width * 0.35)
        horizontal = _spread(_ridge(gray, 6, 0), 2, 0)
        coverage = horizontal[:, left + 6 : strip_end].mean(axis=1)
        ys = [y for y in range(max(top - 12, 0), min(bottom + 12, height)) if coverage[y] >= 0.9]
        cuts = _group(ys, 6)
        cuts = [y for y in cuts if y > top + 12]
        if cuts:
            cuts.append(bottom) if bottom - cuts[-1] > 12 else None
            segments = [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a > 20]
            label = (left, days[0])
    return Grid(image, scale, list(zip(days, days[1:])), top, bottom, label, segments)


def _flatten(crop: Image.Image) -> np.ndarray:
    """칸 바탕색과 가로 점선을 지우고 흰 바탕의 글자만 남깁니다."""
    gray = np.asarray(ImageOps.grayscale(crop), dtype=np.float32)
    background = np.maximum(np.percentile(gray, 80, axis=1, keepdims=True), 1)
    flat = np.clip(gray / background, 0, 1)
    # 점선은 글자가 닿지 않는 양쪽 끝까지 이어집니다.
    edge = max(flat.shape[1] // 25, 4)
    dark = flat < 0.85
    flat[(dark[:, :edge].mean(axis=1) > 0.3) & (dark[:, -edge:].mean(axis=1) > 0.3)] = 1
    return flat


def _text_rows(flat: np.ndarray) -> list[tuple[int, int]]:
    ink = (flat < 0.72).sum(axis=1) >= 2
    edges = np.flatnonzero(np.diff(np.r_[0, ink.astype(int), 0]))
    rows: list[list[int]] = []
    for start, end in zip(edges[::2], edges[1::2]):
        # 받침이 떨어져 보이는 글자는 한 줄로 합칩니다.
        if rows and start - rows[-1][1] <= 2 and end - rows[-1][0] <= 40:
            rows[-1][1] = int(end)
        else:
            rows.append([int(start), int(end)])
    return [(a, b) for a, b in rows if b - a >= 9]


def _read_line(line: Image.Image, lang: str) -> str:
    """작은 글자는 크기에 따라 결과가 달라져, 확신도가 낮으면 다른 크기로 한 번 더 읽습니다."""
    best = (-1.0, "")
    for size, blur in ((36, 0), (48, 1)):
        zoomed = line.resize((max(round(line.width * size / line.height), 1), size), Image.BICUBIC)
        if blur:
            zoomed = zoomed.filter(ImageFilter.GaussianBlur(blur))
        data = pytesseract.image_to_data(
            ImageOps.expand(zoomed, 24, 255), lang=lang, config="--psm 7", output_type=pytesseract.Output.DICT
        )
        found = [
            (float(conf), text.strip(), left, left + wide)
            for conf, text, left, wide in zip(data["conf"], data["text"], data["left"], data["width"])
            if text.strip()
        ]
        if not found:
            continue
        score = min(item[0] for item in found)
        if score > best[0]:
            # 한글은 글자마다 나뉘어 나오므로 실제 간격이 넓은 곳만 띄어 씁니다.
            text = found[0][1]
            for before, item in zip(found, found[1:]):
                text += (" " if item[2] - before[3] > size * 0.35 else "") + item[1]
            best = (score, text)
        if score >= 90:
            break
    return best[1]


def _ocr(image: Image.Image, box: tuple[int, int, int, int], lang: str = "kor") -> list[str]:
    flat = _flatten(image.crop(box))
    lines = []
    for start, end in _text_rows(flat):
        row = flat[max(start - 3, 0) : end + 3]
        columns = np.flatnonzero((row < 0.72).any(axis=0))
        row = row[:, max(columns[0] - 4, 0) : columns[-1] + 5]
        line = Image.fromarray((row * 255).astype(np.uint8))
        lines.append(_read_line(line, lang))
    return [line for line in lines if line]


def _words_in(words: list[dict], box: tuple[int, int, int, int]) -> list[str]:
    left, top, right, bottom = box
    found = [
        word
        for word in words
        if left <= (word["x0"] + word["x1"]) / 2 <= right and top <= (word["y0"] + word["y1"]) / 2 <= bottom
    ]
    rows: list[list[dict]] = []
    for word in sorted(found, key=lambda item: (item["y0"] + item["y1"]) / 2):
        middle = (word["y0"] + word["y1"]) / 2
        if rows and abs(middle - (rows[-1][0]["y0"] + rows[-1][0]["y1"]) / 2) < 7:
            rows[-1].append(word)
        else:
            rows.append([word])
    return [" ".join(w["text"].strip() for w in sorted(row, key=lambda item: item["x0"])) for row in rows]


def parse_header_date(text: str, near: date) -> date | None:
    compact = re.sub(r"\s+", "", text)
    match = re.search(r"20\d\d[-./](\d{1,2})[-./](\d{1,2})", compact) or re.search(
        r"(\d{1,2})월(\d{1,2})", compact
    )
    if not match:
        return None
    candidates = []
    for year in (near.year - 1, near.year, near.year + 1):
        try:
            candidates.append(date(year, int(match[1]), int(match[2])))
        except ValueError:
            return None
    return min(candidates, key=lambda item: abs(item - near))


def week_start_from_title(title: str, near: date) -> date | None:
    """'주간메뉴[12/28-01/01]', '주간메뉴표 (12.28 ~ 12.31)' 같은 제목의 월요일 날짜."""
    match = re.search(r"(\d{1,2})\s*[/.]\s*(\d{1,2})\s*[-~]", title)
    if not match:
        return None
    first = parse_header_date(f"{match[1]}월{match[2]}", near)
    return first - timedelta(days=first.weekday()) if first else None


def read_today(
    source: Image.Image,
    today: date,
    words: list[dict] | None = None,
    title: str = "",
) -> dict:
    """{'state': ok|no_table|date_unreadable|not_this_week|not_listed, 'lines': [...]}"""
    grid = find_grid(source)
    if grid is None:
        return {"state": "no_table", "lines": []}
    scaled = [
        {**word, **{key: word[key] * grid.scale for key in ("x0", "y0", "x1", "y1")}} for word in words or []
    ]

    def read(box: tuple[int, int, int, int], lang: str = "kor") -> list[str]:
        if scaled:
            return _words_in(scaled, box)
        return [line.replace(" ", "") for line in _ocr(grid.image, box, lang)]

    header_end = grid.segments[0][0] if grid.segments else grid.top + int((grid.bottom - grid.top) * 0.1)
    mondays: Counter[tuple[date, int]] = Counter()
    for index, (left, right) in enumerate(grid.columns):
        text = " ".join(read((left + 5, max(grid.top - 12, 0), right - 5, header_end), "kor+eng"))
        found = parse_header_date(text, today)
        if found:
            mondays[found - timedelta(days=found.weekday()), found.weekday() - index] += 1
    monday, shift = mondays.most_common(1)[0][0] if mondays else (week_start_from_title(title, today), 0)
    result = {"monday": monday.isoformat() if monday else "", "lines": []}
    if monday is None:
        return {**result, "state": "date_unreadable"}
    offset = (today - monday).days
    if not 0 <= offset <= 6:
        return {**result, "state": "not_this_week"}
    offset -= shift
    if not 0 <= offset < len(grid.columns):
        return {**result, "state": "not_listed"}

    row = (header_end, grid.bottom)
    if grid.segments and grid.label:
        labels = ["".join(read((grid.label[0] + 4, a + 3, grid.label[1] - 4, b - 3))) for a, b in grid.segments]
        lunch = [segment for segment, text in zip(grid.segments, labels) if "중" in text]
        # 구분 글자를 읽지 못하면 줄 수가 가장 많은 칸을 점심으로 봅니다.
        row = lunch[0] if lunch else max(grid.segments, key=lambda item: item[1] - item[0])
    left, right = grid.columns[offset]
    lines = read((left + 5, row[0] + 4, right - 5, row[1] - 4))
    return {**result, "state": "ok", "lines": lines}
