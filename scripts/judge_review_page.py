"""为盲评 session 生成一个可离线打开的小网页。

用法：
    python scripts/judge_review_page.py --session data/golden/judge/session-01
    python scripts/judge_review_page.py --session ... --rater rater1

页面：
- 每对故事并排显示；
- A/B 各一个“好”按钮，点一个另一个自动禁用；
- 每对有一个建议栏；
- 导出 ratings CSV（pair_id,rater,winner,suggestion）。
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成盲评网页")
    parser.add_argument("--session", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--rater", default="")
    return parser.parse_args()


def _story_html(text: str) -> str:
    escaped = html.escape(text)
    return escaped.replace("\n", "<br />")


def build_html(pairs: list[dict], *, session_name: str, rater: str) -> str:
    data = json.dumps(pairs, ensure_ascii=False).replace("</", "<\\/")
    rater_js = json.dumps(rater, ensure_ascii=False)
    session_js = json.dumps(session_name, ensure_ascii=False)
    cards = []
    for pair in pairs:
        pair_id = html.escape(str(pair.get("pair_id") or ""))
        context = html.escape(str(pair.get("context") or ""))
        cards.append(
            f"""
      <section class="pair" data-pair-id="{pair_id}">
        <header class="pair-head">
          <div>
            <span class="eyebrow">{pair_id}</span>
            <h2>{context or "故事对比"}</h2>
          </div>
          <span class="choice-state" data-state>未选择</span>
        </header>
        <div class="columns">
          <article class="story" data-side="A">
            <h3>故事 A</h3>
            <div class="story-text">{_story_html(str(pair.get("story_a") or ""))}</div>
            <button class="good" type="button" data-side="A">好</button>
          </article>
          <article class="story" data-side="B">
            <h3>故事 B</h3>
            <div class="story-text">{_story_html(str(pair.get("story_b") or ""))}</div>
            <button class="good" type="button" data-side="B">好</button>
          </article>
        </div>
        <label class="suggestion">
          <span>建议 / 理由</span>
          <textarea rows="3" placeholder="为什么选它？哪里更好或更差？"></textarea>
        </label>
      </section>"""
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>故事盲评 · {html.escape(session_name)}</title>
<style>
  :root {{
    color-scheme: dark;
    --bg: #0d1117; --panel: #161b22; --panel2: #1c2430;
    --line: #2d3a4a; --text: #e6edf3; --muted: #8b98a5;
    --accent: #58a6ff; --gold: #e8c46e; --green: #3fb950;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font: 14px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI",
      "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", sans-serif;
  }}
  .wrap {{ max-width: 1180px; margin: 0 auto; padding: 28px 20px 60px; }}
  .top {{
    display: flex; align-items: flex-end; justify-content: space-between;
    gap: 16px; flex-wrap: wrap; margin-bottom: 20px;
  }}
  .top h1 {{ margin: 0 0 4px; font-size: 22px; }}
  .muted {{ color: var(--muted); }}
  .rater {{
    display: flex; align-items: center; gap: 8px; font-size: 13px;
  }}
  .rater input {{
    background: var(--panel2); color: var(--text); border: 1px solid var(--line);
    border-radius: 8px; padding: 7px 10px; width: 160px;
  }}
  .pair {{
    background: var(--panel); border: 1px solid var(--line);
    border-radius: 14px; padding: 18px; margin: 18px 0;
  }}
  .pair-head {{
    display: flex; justify-content: space-between; gap: 12px;
    align-items: flex-start; margin-bottom: 12px;
  }}
  .eyebrow {{
    color: var(--gold); font-size: 10px; letter-spacing: .16em;
    text-transform: uppercase;
  }}
  .pair-head h2 {{ margin: 2px 0 0; font-size: 16px; }}
  .choice-state {{
    color: var(--muted); font-size: 12px; white-space: nowrap;
    border: 1px solid var(--line); border-radius: 99px; padding: 3px 10px;
  }}
  .choice-state.selected {{ color: var(--green); border-color: #2f6b42; }}
  .columns {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
  .story {{
    background: var(--panel2); border: 1px solid var(--line);
    border-radius: 10px; padding: 12px; min-width: 0;
    display: flex; flex-direction: column;
  }}
  .story.winner {{ border-color: var(--gold); box-shadow: 0 0 0 1px var(--gold) inset; }}
  .story h3 {{ margin: 0 0 8px; font-size: 13px; color: var(--muted); }}
  .story-text {{
    flex: 1; max-height: 360px; overflow: auto; white-space: normal;
    font-size: 13px; line-height: 1.7; padding-right: 4px;
  }}
  .good {{
    margin-top: 12px; padding: 9px 14px; border-radius: 9px; cursor: pointer;
    border: 1px solid #3b4a5c; background: #1f2d40; color: var(--text);
    font-weight: 600;
  }}
  .good:hover {{ border-color: var(--accent); }}
  .good.selected {{
    background: #1f4d2c; border-color: var(--green); color: #b7f0c4;
  }}
  .good:disabled {{ opacity: .35; cursor: not-allowed; }}
  .suggestion {{
    display: flex; flex-direction: column; gap: 6px; margin-top: 14px;
    font-size: 12px; color: var(--muted);
  }}
  .suggestion textarea {{
    width: 100%; resize: vertical; background: var(--panel2);
    color: var(--text); border: 1px solid var(--line); border-radius: 9px;
    padding: 10px 12px; font: inherit;
  }}
  .footer {{
    position: sticky; bottom: 0; margin-top: 20px; padding: 14px 0;
    background: linear-gradient(transparent, var(--bg) 30%);
    display: flex; gap: 10px; align-items: center; flex-wrap: wrap;
  }}
  .export {{
    padding: 10px 16px; border-radius: 9px; border: 1px solid #1f6feb;
    background: #1f6feb; color: #fff; cursor: pointer; font-weight: 600;
  }}
  .status {{ color: var(--muted); font-size: 12px; }}
  .link {{ color: var(--accent); font-size: 12px; text-decoration: none; }}
  .link:hover {{ text-decoration: underline; }}
  @media (max-width: 900px) {{
    .columns {{ grid-template-columns: 1fr; }}
    .story-text {{ max-height: 280px; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h1>故事盲评</h1>
      <div class="muted">先读 A / B，再点“好”。点一个后另一个会自动禁用。建议栏可写理由。</div>
    </div>
    <label class="rater">评审人
      <input id="rater" placeholder="填名字" />
    </label>
  </div>
  <div id="pairs">{''.join(cards)}</div>
  <div class="footer">
    <button id="export" class="export" type="button">导出评分 CSV</button>
    <a class="link" href="/summary.html" target="_blank">查看统计</a>
    <span id="status" class="status"></span>
  </div>
</div>
<script>
const PAIRS = {data};
const SESSION = {session_js};
const DEFAULT_RATER = {rater_js};
const STORE_KEY = "trpg.judge." + SESSION;
const state = JSON.parse(localStorage.getItem(STORE_KEY) || "{{}}");
const raterInput = document.getElementById("rater");
raterInput.value = localStorage.getItem(STORE_KEY + ".rater") || DEFAULT_RATER || "";
raterInput.addEventListener("input", () => {{
  localStorage.setItem(STORE_KEY + ".rater", raterInput.value);
}});

function pairState(id) {{
  if (!state[id]) state[id] = {{ winner: "", suggestion: "" }};
  return state[id];
}}
function persist() {{
  localStorage.setItem(STORE_KEY, JSON.stringify(state));
}}
function setStatus(text) {{
  const node = document.getElementById("status");
  if (node) node.textContent = text || "";
}}
async function saveRating(pairId, section) {{
  const current = pairState(pairId);
  const rater = raterInput.value.trim();
  if (!rater) {{
    setStatus("请先填写评审人名字");
    raterInput.focus();
    return;
  }}
  if (!current.winner) return;
  try {{
    const response = await fetch("/api/rating", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        pair_id: pairId,
        rater,
        winner: current.winner,
        suggestion: current.suggestion || "",
      }}),
    }});
    if (!response.ok) throw new Error("HTTP " + response.status);
    setStatus("已保存：" + rater + " / " + pairId + " / " + current.winner);
  }} catch (error) {{
    setStatus("保存失败：请通过 8910 端口页面打开");
  }}
}}
function refreshCard(section) {{
  const id = section.dataset.pairId;
  const current = pairState(id);
  section.querySelectorAll(".story").forEach((story) => {{
    const side = story.dataset.side;
    const button = story.querySelector(".good");
    const selected = current.winner === side;
    story.classList.toggle("winner", selected);
    button.classList.toggle("selected", selected);
    button.textContent = selected ? "已选：好" : "好";
    const other = section.querySelector(`.story[data-side="${{side === "A" ? "B" : "A"}}"] .good`);
    other.disabled = selected;
  }});
  const badge = section.querySelector("[data-state]");
  if (current.winner) {{
    badge.textContent = "已选 " + current.winner;
    badge.classList.add("selected");
  }} else {{
    badge.textContent = "未选择";
    badge.classList.remove("selected");
  }}
  const textarea = section.querySelector("textarea");
  if (textarea.value !== current.suggestion) textarea.value = current.suggestion || "";
}}
document.querySelectorAll(".pair").forEach((section) => {{
  const id = section.dataset.pairId;
  const current = pairState(id);
  section.querySelectorAll(".good").forEach((button) => {{
    button.addEventListener("click", () => {{
      const side = button.dataset.side;
      current.winner = side;
      persist();
      section.querySelectorAll(".story").forEach((story) => {{
        const otherButton = story.querySelector(".good");
        otherButton.disabled = story.dataset.side !== side;
      }});
      refreshCard(section);
      saveRating(id, section);
      const textarea = section.querySelector("textarea");
      if (textarea) textarea.focus();
    }});
  }});
  const textarea = section.querySelector("textarea");
  let saveTimer = null;
  textarea.addEventListener("input", () => {{
    current.suggestion = textarea.value;
    persist();
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = setTimeout(() => saveRating(id, section), 800);
  }});
  refreshCard(section);
}});

function csvEscape(value) {{
  const text = String(value ?? "");
  return '"' + text.replaceAll('"', '""') + '"';
}}
document.getElementById("export").addEventListener("click", () => {{
  const rater = raterInput.value.trim() || "rater";
  const rows = [["pair_id", "rater", "winner", "suggestion"]];
  for (const pair of PAIRS) {{
    const current = pairState(pair.pair_id);
    rows.push([pair.pair_id, rater, current.winner, current.suggestion || ""]);
  }}
  const csv = rows.map((row) => row.map(csvEscape).join(",")).join("\\n") + "\\n";
  const blob = new Blob([csv], {{ type: "text/csv;charset=utf-8" }});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "ratings_" + rater + ".csv";
  link.click();
  URL.revokeObjectURL(url);
  const missing = PAIRS.filter((pair) => !pairState(pair.pair_id).winner).length;
  document.getElementById("status").textContent = missing
    ? `已导出；还有 ${{missing}} 对未选择`
    : "已导出，请把 CSV 发给评估者";
}});
</script>
</body>
</html>
"""


def main() -> int:
    args = parse_args()
    session = Path(args.session)
    pairs_path = session / "blind_pairs.json"
    if not pairs_path.exists():
        raise SystemExit(f"缺少 {pairs_path}")
    data = json.loads(pairs_path.read_text(encoding="utf-8"))
    pairs = list(data.get("pairs") or [])
    out = Path(args.out) if args.out else session / "review.html"
    out.write_text(
        build_html(pairs, session_name=session.name, rater=args.rater),
        encoding="utf-8",
    )
    print(f"[review] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
