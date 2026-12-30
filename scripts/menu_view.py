"""네 지역 메뉴판이 함께 쓰는 화면 기능입니다: OCR 메뉴 접기와 한 줄에 보일 식당 수 선택."""

from __future__ import annotations

VIEW_CSS = """
    .view-bar{display:flex;align-items:center;justify-content:flex-end;gap:10px;margin:0 0 16px;color:var(--muted);font-size:14px;font-weight:700}
    .view-options{display:inline-flex;gap:4px;padding:4px;border:1px solid var(--line);border-radius:13px;background:var(--surface)}
    .view-options button{min-width:46px;height:38px;padding:0 10px;border:0;border-radius:9px;background:transparent;color:var(--muted);font:inherit;cursor:pointer}
    .view-options button:hover{color:var(--accent)}
    .view-options button[aria-pressed="true"]{background:var(--accent);color:#fff}
    .view-options button:focus-visible,.ocr summary:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
    html[data-cols="1"] .grid{grid-template-columns:minmax(0,1fr)}
    html[data-cols="2"] .grid{grid-template-columns:repeat(2,minmax(0,1fr))}
    html[data-cols="3"] .grid{grid-template-columns:repeat(3,minmax(0,1fr))}
    html[data-cols="4"] .grid{grid-template-columns:repeat(4,minmax(0,1fr))}
    html[data-cols="3"] .restaurant-card,html[data-cols="4"] .restaurant-card{padding:16px;border-radius:20px}
    html[data-cols="3"] .restaurant-card h2{font-size:20px}
    html[data-cols="4"] .restaurant-card h2{font-size:17px}
    .grid:has(.ocr[open]){align-items:start}
    .grid .restaurant-card{min-height:0}
    .restaurant-card h2{word-break:keep-all;overflow-wrap:anywhere}
    .ocr summary{display:block;padding:10px 12px;border:1px solid var(--line);border-radius:12px;color:var(--accent);font-size:14px;font-weight:800;text-align:center;cursor:pointer;list-style:none}
    .ocr summary::-webkit-details-marker{display:none}
    .ocr summary:hover{border-color:var(--accent)}
    .ocr summary::after{content:"OCR 보기"}
    .ocr[open] summary::after{content:"OCR 접기"}
    .ocr[open] summary{margin-bottom:12px}
    @media(max-width:699px){
      .view-options button[data-cols="4"]{display:none}
      html:not([data-cols="1"]) .grid{gap:10px}
      html:not([data-cols="1"]) .restaurant-card{padding:11px;border-radius:16px}
      html[data-cols="2"] .restaurant-card h2{font-size:16px}
      html[data-cols="3"] .restaurant-card h2{font-size:13px}
      html:not([data-cols="1"]) .restaurant-card .address{display:none}
      html:not([data-cols="1"]) .restaurant-card :is(.building,.sub,.info-note,.message){font-size:12px}
      html:not([data-cols="1"]) .restaurant-card ul{padding-left:15px;font-size:13px;line-height:1.6}
      html:not([data-cols="1"]) .ocr summary{padding:9px 4px;font-size:13px}
      html[data-cols="3"] .restaurant-card{padding:7px}
      html[data-cols="3"] .direction-icon{display:none}
    }
    @media(max-width:339px){
      .view-options button[data-cols="3"]{display:none}
      .view-bar{justify-content:center}
    }
"""

VIEW_BAR = """
  <div class="view-bar" role="group" aria-label="한 줄에 보일 식당 수">
    <span>한 줄에</span>
    <div class="view-options">
      <button type="button" data-cols="1">1개</button><button type="button" data-cols="2">2개</button><button type="button" data-cols="3">3개</button><button type="button" data-cols="4">4개</button>
    </div>
  </div>
  <script>
    (() => {
      const buttons = [...document.querySelectorAll('.view-options button')];
      const key = 'menu-columns';
      let chosen = 0;
      try { chosen = Number(localStorage.getItem(key)) || 0; } catch (error) { /* 저장을 막은 브라우저 */ }
      const apply = () => {
        const width = window.innerWidth;
        const fallback = width >= 1000 ? 3 : width >= 340 ? 2 : 1;
        const cols = Math.min(chosen || fallback, width < 340 ? 2 : width < 700 ? 3 : 4);
        document.documentElement.dataset.cols = cols;
        buttons.forEach((button) => button.setAttribute('aria-pressed', String(Number(button.dataset.cols) === cols)));
      };
      buttons.forEach((button) => button.addEventListener('click', () => {
        chosen = Number(button.dataset.cols);
        try { localStorage.setItem(key, chosen); } catch (error) { /* 이번 화면에만 적용 */ }
        apply();
      }));
      window.addEventListener('resize', apply);
      apply();
    })();
  </script>
"""

# 주간 식단표는 여러 개씩 놓으면 읽기 어려워 한 줄에 1개, 큰 이미지가 기본입니다.
# 다른 지역에서 고른 배열이 넘어오지 않도록 저장 이름도 따로 씁니다.
WEEKLY_VIEW_BAR = VIEW_BAR.replace("'menu-columns'", "'menu-columns-weekly'").replace("width >= 1000 ? 3 : width >= 340 ? 2 : 1", "1")
WEEKLY_VIEW_CSS = VIEW_CSS + """
    html[data-cols="1"] .menu-image{max-height:none}
"""

# 접혀 있는 메뉴에서 검색어가 나오면 그 식당만 펼치고, 검색을 지우면 다시 접습니다.
SEARCH_JS = """
    const openMatchedMenu = (card, keyword) => {
      const ocr = card.querySelector('.ocr');
      if (!ocr) return;
      const matched = keyword !== '' && [...ocr.querySelectorAll('li')].some((li) => li.textContent.toLowerCase().includes(keyword));
      if (matched && !ocr.open) { ocr.open = true; ocr.dataset.auto = '1'; }
      if (!matched && ocr.dataset.auto) { ocr.open = false; delete ocr.dataset.auto; }
    };
"""


def ocr_block(menu_html: str, has_image: bool) -> str:
    """메뉴 글자를 접어 둡니다. 식단 이미지가 없으면 볼 것이 글자뿐이라 펼쳐 둡니다."""
    if not menu_html:
        return ""
    return f'<details class="ocr"{"" if has_image else " open"}><summary></summary>{menu_html}</details>'
