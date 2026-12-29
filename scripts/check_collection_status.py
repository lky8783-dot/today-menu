from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLLECTION_LOGS = [
    ("가산 (menu-today)", ROOT / "menu-today" / "collection_log.json"),
    ("구로 (guro-menu)", ROOT / "guro-menu" / "collection_log.json"),
    ("독산 (doksan-menu)", ROOT / "doksan-menu" / "collection_log.json"),
    ("판교 (pangyo-menu)", ROOT / "pangyo-menu" / "collection_log.json"),
]
OPTIONAL_AREAS = {"독산 (doksan-menu)", "판교 (pangyo-menu)"}
MAX_REASON_LENGTH = 140


def load_sources(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return data.get("sources", [])


def clean_reason(value: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > MAX_REASON_LENGTH:
        text = text[: MAX_REASON_LENGTH - 1].rstrip() + "…"
    return text.replace("|", "\\|")


def escape_annotation(value: str) -> str:
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main() -> int:
    total = 0
    updated = 0
    core_updated = 0  # 새 지역이 성공해도 가산·구로가 모두 실패하면 알립니다.
    failed = 0
    area_lines: list[str] = []
    rows: list[str] = []

    for area, path in COLLECTION_LOGS:
        # doksan-menu / pangyo-menu are newly added areas: skip them until the first
        # collection run writes a log, instead of reporting them as a failure.
        if area in OPTIONAL_AREAS and not path.exists():
            continue
        sources = load_sources(path)
        area_total = len(sources)
        area_updated = sum(1 for entry in sources if entry.get("status") == "updated")
        area_failed = area_total - area_updated
        total += area_total
        updated += area_updated
        core_updated += 0 if area in OPTIONAL_AREAS else area_updated
        failed += area_failed
        area_lines.append(f"- {area}: 성공 {area_updated} / 실패 {area_failed} (전체 {area_total})")
        if not sources:
            rows.append(f"| {area} | 수집 로그 없음 | failed | {path.name} 파일이 없습니다 |")
            failed += 1
            total += 1
            continue
        for entry in sources:
            status = str(entry.get("status", "unknown"))
            status_label = "성공" if status == "updated" else "실패"
            rows.append(
                f"| {area} | {entry.get('name', '')} | {status_label} ({status}) | {clean_reason(entry.get('reason', ''))} |"
            )

    lines = [
        "## 메뉴 수집 상태 요약",
        "",
        f"- 전체 {total}곳 중 성공 {updated}곳 · 실패 {failed}곳",
        *area_lines,
        "",
        "| 구분 | 식당 | 상태 | 사유 |",
        "| --- | --- | --- | --- |",
        *rows,
        "",
    ]
    summary = "\n".join(lines)
    print(summary)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary + "\n")

    if failed:
        message = (
            f"메뉴 수집 실패 {failed}/{total}곳 (성공 {updated}곳). "
            "collection_log.json의 사유를 확인하세요."
        )
        print(f"::warning title=메뉴 수집 실패 {failed}건::{escape_annotation(message)}")

    if total == 0 or core_updated == 0:
        message = (
            f"가산·구로 채널 전체에서 오늘 메뉴를 가져오지 못했습니다. "
            "pf.kakao.com 연결 상태와 실행 러너의 네트워크를 확인하세요."
        )
        print(f"::error title=메뉴 수집 전체 실패::{escape_annotation(message)}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
