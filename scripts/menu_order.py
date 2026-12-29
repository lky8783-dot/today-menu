"""메뉴가 수집된 식당을 앞에 보여 주는 순서입니다. 같은 단계 안에서는 원래 순서를 지킵니다."""

from __future__ import annotations

STALE_MESSAGES = ("이전 기준 메뉴", "오늘 식단은 아직")


def collected_first(restaurants: list[dict]) -> list[dict]:
    def rank(item: dict) -> int:
        if not (item.get("menu") or item.get("menu_sections")):
            return 2
        stale = any(text in item.get("message", "") for text in STALE_MESSAGES)
        return 1 if stale or not item.get("menu_fresh_today", True) else 0

    return sorted(restaurants, key=rank)
