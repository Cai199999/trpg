#!/usr/bin/env python3
"""平台功能图谱生成与更新。

用法：
    # 用最新一份 E2E 报告更新功能图谱（Markdown + 独立 HTML + state JSON）
    .venv/bin/python scripts/platform_feature_map.py update

    # 指定报告
    .venv/bin/python scripts/platform_feature_map.py update \
        --report data/golden/eval/platform_feature_map_e2e_20261222.json

    # 只根据 registry + 已保存 state 重新渲染
    .venv/bin/python scripts/platform_feature_map.py render

功能节点定义在 docs/architecture/feature_map.json；节点通过 `steps` 关联
E2E 报告的步骤键。新增功能时先补数据/验证，再在 registry 增加节点或更新
steps，重跑 E2E 与 update 即可刷新状态与证据。
"""

from __future__ import annotations

import argparse
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs" / "architecture" / "feature_map.json"
STATE = ROOT / "docs" / "architecture" / "feature_map_state.json"
MD_OUT = ROOT / "docs" / "architecture" / "FEATURE_MAP.md"
HTML_OUT = ROOT / "docs" / "architecture" / "feature_map.html"
REPORT_DIR = ROOT / "data" / "golden" / "eval"

STATUS_LABELS = {
    "verified": "已验证",
    "partial": "部分通过",
    "failed": "未通过",
    "not_covered": "待补 E2E",
    "missing_step": "缺少步骤",
}
STATUS_ICONS = {
    "verified": "✅",
    "partial": "⚠️",
    "failed": "❌",
    "not_covered": "⚪",
    "missing_step": "❓",
}
_EVIDENCE_SKIP = {"passed", "duration_ms", "error"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _latest_report() -> Path:
    candidates = sorted(
        REPORT_DIR.glob("platform_feature_map_e2e_*.json"),
        key=lambda path: path.stat().st_mtime,
    )
    if not candidates:
        raise SystemExit("没有找到 platform_feature_map_e2e_*.json 报告")
    return candidates[-1]


def _trim(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return value if len(value) <= 240 else value[:237] + "…"
    if isinstance(value, dict):
        if depth > 3:
            return "{…}"
        return {str(k): _trim(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        if depth > 3:
            return "[…]"
        return [_trim(item, depth + 1) for item in value[:20]]
    return value


def build_state(registry: dict[str, Any], report: dict[str, Any], report_path: Path) -> dict[str, Any]:
    raw_steps = report.get("steps") if isinstance(report.get("steps"), dict) else {}
    steps: dict[str, Any] = {}
    for key, value in raw_steps.items():
        if not isinstance(value, dict):
            continue
        steps[key] = {
            "passed": bool(value.get("passed")),
            "duration_ms": value.get("duration_ms"),
            "error": value.get("error"),
            "evidence": {
                k: _trim(v) for k, v in value.items() if k not in _EVIDENCE_SKIP
            },
        }

    features: list[dict[str, Any]] = []
    for feature in registry.get("features", []):
        step_keys = list(feature.get("steps") or [])
        step_results = []
        missing_keys = []
        for key in step_keys:
            if key not in steps:
                missing_keys.append(key)
                step_results.append({"key": key, "passed": False, "missing": True})
            else:
                step_results.append(
                    {
                        "key": key,
                        "passed": steps[key]["passed"],
                        "missing": False,
                    }
                )
        if feature.get("manual_verified") and not step_keys:
            status = "verified"
        elif not step_keys:
            status = "not_covered"
        elif missing_keys:
            status = "missing_step"
        elif all(item["passed"] for item in step_results):
            status = "verified"
        elif any(item["passed"] for item in step_results):
            status = "partial"
        else:
            status = "failed"
        features.append(
            {
                "id": feature["id"],
                "group": feature.get("group", ""),
                "title": feature["title"],
                "entry": feature.get("entry", ""),
                "steps": step_keys,
                "step_results": step_results,
                "depends_on": list(feature.get("depends_on") or []),
                "note": feature.get("note", ""),
                "status": status,
                "status_label": STATUS_LABELS[status],
            }
        )
    return {
        "schema_version": 1,
        "title": registry.get("title", "平台功能图谱"),
        "description": registry.get("description", ""),
        "updated_at": _now(),
        "report_path": str(report_path.relative_to(ROOT))
        if report_path.is_absolute()
        else str(report_path),
        "run": {
            "generated_at": report.get("generated_at"),
            "legacy_base_url": report.get("legacy_base_url"),
            "react_base_url": report.get("react_base_url"),
            "models": report.get("models") or {},
            "passed": bool(report.get("passed")),
            "errors": list(report.get("errors") or []),
            "steps": steps,
        },
        "groups": registry.get("groups") or [],
        "features": features,
    }


def _mermaid_text(value: Any) -> str:
    text = str(value or "").replace('"', "'").replace("\n", " ")
    return text[:80]


def render_markdown(state: dict[str, Any]) -> str:
    features = state["features"]
    groups = state["groups"]
    run = state["run"]
    by_id = {item["id"]: item for item in features}
    lines: list[str] = []
    lines.append(f"# {state['title']}")
    lines.append("")
    lines.append(
        "> 本文件由 `scripts/platform_feature_map.py update` 根据真实 E2E 报告自动生成，请勿手改；"
        "功能定义维护在 `docs/architecture/feature_map.json`。"
    )
    lines.append("")
    if state.get("description"):
        lines.append(state["description"])
        lines.append("")
    models = run.get("models") or {}
    lines.append("## 最近一次真实 E2E 运行")
    lines.append("")
    lines.append(f"- 运行时间：`{run.get('generated_at') or '-'}`（图谱更新：`{state['updated_at']}`）")
    lines.append(f"- 旧版前端：`{run.get('legacy_base_url') or '-'}` · React：`{run.get('react_base_url') or '-'}`")
    lines.append(
        f"- 模型：`{models.get('story_draft_model') or '-'}` / "
        f"`{models.get('character_agent_model') or '-'}`（provider `{models.get('llm_provider') or '-'}`）"
    )
    lines.append(f"- 报告：`{state['report_path']}` · 总结果：{'PASS' if run.get('passed') else 'FAIL'}")
    lines.append("")

    lines.append("## 图谱")
    lines.append("")
    lines.append("```mermaid")
    lines.append("flowchart LR")
    for group in groups:
        lines.append(f'  subgraph {group["id"]}["{_mermaid_text(group["title"])}"]')
        for feature in [f for f in features if f["group"] == group["id"]]:
            icon = STATUS_ICONS.get(feature["status"], "⚪")
            label = f'{icon} {feature["title"]}'
            lines.append(f'    {feature["id"]}["{_mermaid_text(label)}"]')
        lines.append("  end")
    for feature in features:
        for dep in feature.get("depends_on") or []:
            if dep in by_id:
                lines.append(f"  {dep} --> {feature['id']}")
    for status in STATUS_LABELS:
        if status == "verified":
            lines.append(f"  classDef {status} fill:#12351f,stroke:#67e0a3,color:#d9ffe7")
        elif status in ("failed", "missing_step"):
            lines.append(f"  classDef {status} fill:#3a1717,stroke:#ff7b72,color:#ffe1de")
        elif status == "partial":
            lines.append(f"  classDef {status} fill:#3a2f12,stroke:#f5b942,color:#fff0cc")
        else:
            lines.append(f"  classDef {status} fill:#1b2028,stroke:#4a5568,color:#aab3c0")
    for status in STATUS_LABELS:
        ids = [f["id"] for f in features if f["status"] == status]
        if ids:
            lines.append(f"  class {','.join(ids)} {status}")
    lines.append("```")
    lines.append("")

    lines.append("## 功能明细")
    lines.append("")
    for group in groups:
        group_features = [f for f in features if f["group"] == group["id"]]
        if not group_features:
            continue
        lines.append(f"### {group['title']}")
        if group.get("summary"):
            lines.append(f"_{group['summary']}_")
        lines.append("")
        lines.append("| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for feature in group_features:
            steps_text = (
                "、".join(f"`{key}`" for key in feature["steps"])
                if feature["steps"]
                else "—"
            )
            note = feature.get("note") or ""
            if feature["status"] in ("failed", "partial", "missing_step"):
                failed_steps = [
                    item["key"]
                    for item in feature["step_results"]
                    if not item["passed"]
                ]
                if failed_steps:
                    note = (note + " " if note else "") + "失败/缺失步骤：" + "、".join(
                        failed_steps
                    )
            lines.append(
                f"| **{feature['title']}** | {STATUS_ICONS[feature['status']]} "
                f"{feature['status_label']} | {feature['entry']} | {steps_text} | {note} |"
            )
        lines.append("")

    lines.append("## E2E 步骤结果")
    lines.append("")
    lines.append("| 步骤 | 结果 | 耗时 | 关键证据 |")
    lines.append("| --- | --- | --- | --- |")
    for key, step in run.get("steps", {}).items():
        evidence = step.get("evidence") or {}
        highlights = []
        for field in (
            "room_meta",
            "narration_count",
            "candidate_source",
            "story_chat_sources",
            "registered_email",
            "lobby_label",
            "play_modes",
            "horizontal_layout",
            "kp_injection_after_set_none",
        ):
            if field in evidence:
                value = evidence[field]
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False)
                highlights.append(f"{field}={str(value)[:90]}")
        if not highlights:
            highlights = [
                f"{k}={str(v)[:60]}"
                for k, v in list(evidence.items())[:2]
            ]
        lines.append(
            f"| `{key}` | {'✅ PASS' if step['passed'] else '❌ FAIL'} | "
            f"{step.get('duration_ms') or '-'} ms | {'；'.join(highlights)[:220]} |"
        )
    lines.append("")
    lines.append("## 如何更新")
    lines.append("")
    lines.append("```bash")
    lines.append("# 1) 运行真实 E2E（写入新的报告 JSON）")
    lines.append("NODE_PATH=$(npm root -g) node scripts/platform_feature_map_e2e.cjs \\")
    lines.append("  http://127.0.0.1:8904 http://127.0.0.1:5192")
    lines.append("")
    lines.append("# 2) 用最新报告刷新图谱（MD + HTML + state）")
    lines.append(".venv/bin/python scripts/platform_feature_map.py update")
    lines.append("```")
    lines.append("")
    lines.append(
        "新增功能时：在 `docs/architecture/feature_map.json` 增加/更新节点，"
        "复用或补充 E2E 步骤键，再执行上面两步。"
    )
    lines.append("")
    return "\n".join(lines)


def render_html(state: dict[str, Any]) -> str:
    features = state["features"]
    groups = state["groups"]
    run = state["run"]
    by_id = {item["id"]: item for item in features}
    esc = html.escape

    cards_by_group: list[str] = []
    for group in groups:
        group_features = [f for f in features if f["group"] == group["id"]]
        if not group_features:
            continue
        cards = []
        for feature in group_features:
            icon = STATUS_ICONS.get(feature["status"], "⚪")
            steps = "".join(
                f'<span class="step {("ok" if item["passed"] else "fail")}">'
                f'{esc(item["key"])}</span>'
                for item in feature["step_results"]
            )
            deps = " ".join(
                f'<a class="dep" href="#f-{esc(dep)}">{esc(by_id[dep]["title"])}</a>'
                for dep in feature.get("depends_on") or []
                if dep in by_id
            )
            note = f'<p class="note">{esc(feature["note"])}</p>' if feature.get("note") else ""
            cards.append(
                f'<article class="card status-{esc(feature["status"])}" id="f-{esc(feature["id"])}" '
                f'data-status="{esc(feature["status"])}" data-search="{esc((feature["title"] + " " + feature["entry"] + " " + feature["note"]).lower())}">'
                f'<header><span class="icon">{icon}</span><h3>{esc(feature["title"])}</h3>'
                f'<span class="badge">{esc(feature["status_label"])}</span></header>'
                f'<p class="entry">{esc(feature["entry"])}</p>'
                f'<div class="steps">{steps or "<span class=muted>暂无 E2E 步骤</span>"}</div>'
                f'{note}'
                f'{("<div class=deps>依赖：" + deps + "</div>") if deps else ""}'
                f'</article>'
            )
        cards_by_group.append(
            f'<section class="group">'
            f'<div class="group-head"><h2>{esc(group["title"])}</h2>'
            f'<p>{esc(group.get("summary", ""))}</p></div>'
            f'<div class="cards">{"".join(cards)}</div></section>'
        )

    counts = {
        key: sum(1 for f in features if f["status"] == key)
        for key in STATUS_LABELS
    }
    models = run.get("models") or {}
    legend = "".join(
        f'<button type="button" class="filter" data-status="{key}">'
        f'{STATUS_ICONS[key]} {label}（{counts[key]}）</button>'
        for key, label in STATUS_LABELS.items()
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{esc(state['title'])}</title>
<style>
:root {{ color-scheme: dark; --bg:#0b0f15; --panel:#121821; --panel2:#0f141c; --line:#243040; --text:#e8edf5; --muted:#93a0b4; --ok:#67e0a3; --warn:#f5b942; --bad:#ff7b72; --idle:#8b97a8; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:radial-gradient(1000px 500px at 20% -10%, #162132, transparent), var(--bg); color:var(--text); font-family: "Noto Sans SC", system-ui, -apple-system, "Segoe UI", sans-serif; }}
header.top {{ padding:28px 32px 18px; border-bottom:1px solid var(--line); display:grid; gap:10px; }}
header.top h1 {{ margin:0; font-family: Georgia, "Noto Serif SC", serif; font-size:30px; }}
header.top p {{ margin:0; color:var(--muted); max-width:980px; line-height:1.7; font-size:14px; }}
.meta {{ display:flex; gap:14px; flex-wrap:wrap; color:var(--muted); font-size:12.5px; }}
.meta code {{ color:#cfe0ff; background:#0c121b; padding:2px 6px; border-radius:6px; }}
.toolbar {{ position:sticky; top:0; z-index:5; backdrop-filter:blur(10px); background:rgba(11,15,21,.88); border-bottom:1px solid var(--line); padding:12px 32px; display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
.toolbar input {{ flex:1; min-width:220px; background:var(--panel); border:1px solid var(--line); color:var(--text); border-radius:10px; padding:9px 12px; }}
.filter {{ background:var(--panel); border:1px solid var(--line); color:var(--text); border-radius:999px; padding:7px 12px; cursor:pointer; font-size:12.5px; }}
.filter.active {{ border-color:#cfe0ff; color:#cfe0ff; background:#162132; }}
main {{ padding:24px 32px 70px; display:grid; gap:26px; }}
.group-head h2 {{ margin:0 0 6px; font-size:18px; }}
.group-head p {{ margin:0 0 14px; color:var(--muted); font-size:13px; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(310px, 1fr)); gap:14px; }}
.card {{ background:linear-gradient(180deg, var(--panel), var(--panel2)); border:1px solid var(--line); border-radius:14px; padding:14px 14px 12px; display:grid; gap:8px; align-content:start; }}
.card.status-verified {{ border-color:rgba(103,224,163,.38); }}
.card.status-partial {{ border-color:rgba(245,185,66,.45); }}
.card.status-failed, .card.status-missing_step {{ border-color:rgba(255,123,114,.5); }}
.card header {{ display:flex; gap:8px; align-items:center; }}
.card h3 {{ margin:0; font-size:14.5px; flex:1; line-height:1.45; }}
.badge {{ font-size:11px; color:var(--muted); border:1px solid var(--line); padding:3px 8px; border-radius:999px; white-space:nowrap; }}
.entry {{ margin:0; color:var(--muted); font-size:12.5px; line-height:1.65; }}
.steps {{ display:flex; gap:6px; flex-wrap:wrap; }}
.step {{ font-size:11px; padding:3px 7px; border-radius:6px; background:#0b1119; border:1px solid var(--line); color:var(--muted); }}
.step.ok {{ color:var(--ok); border-color:rgba(103,224,163,.3); }}
.step.fail {{ color:var(--bad); border-color:rgba(255,123,114,.35); }}
.note {{ margin:0; font-size:12px; color:#d7c692; line-height:1.6; }}
.deps {{ font-size:11.5px; color:var(--muted); display:flex; gap:6px; flex-wrap:wrap; }}
.dep {{ color:#9fc4ff; text-decoration:none; }}
.muted {{ color:var(--muted); font-size:12px; }}
.hidden {{ display:none !important; }}
footer {{ padding:18px 32px 40px; color:var(--muted); font-size:12px; border-top:1px solid var(--line); }}
</style>
</head>
<body>
<header class="top">
  <h1>{esc(state['title'])}</h1>
  <p>{esc(state.get('description', ''))}</p>
  <div class="meta">
    <span>真实 E2E：<code>{esc(str(run.get('generated_at') or '-'))}</code></span>
    <span>图谱更新：<code>{esc(str(state['updated_at']))}</code></span>
    <span>模型：<code>{esc(str(models.get('story_draft_model') or '-'))}</code> / <code>{esc(str(models.get('character_agent_model') or '-'))}</code></span>
    <span>报告：<code>{esc(state['report_path'])}</code></span>
    <span>总结果：<strong>{'PASS' if run.get('passed') else 'FAIL'}</strong></span>
  </div>
</header>
<div class="toolbar">
  <input id="search" placeholder="搜索功能、入口或说明…" />
  <button type="button" class="filter active" data-status="all">全部（{len(features)}）</button>
  {legend}
</div>
<main>
{''.join(cards_by_group)}
</main>
<footer>
  图谱来源：docs/architecture/feature_map.json · state：docs/architecture/feature_map_state.json ·
  更新命令：.venv/bin/python scripts/platform_feature_map.py update
</footer>
<script>
const search = document.getElementById('search');
const buttons = Array.from(document.querySelectorAll('.filter'));
let activeStatus = 'all';
function applyFilter() {{
  const q = (search.value || '').trim().toLowerCase();
  document.querySelectorAll('.card').forEach((card) => {{
    const matchStatus = activeStatus === 'all' || card.dataset.status === activeStatus;
    const matchText = !q || (card.dataset.search || '').includes(q);
    card.classList.toggle('hidden', !(matchStatus && matchText));
  }});
  document.querySelectorAll('.group').forEach((group) => {{
    const visible = group.querySelectorAll('.card:not(.hidden)').length;
    group.classList.toggle('hidden', visible === 0);
  }});
}}
search.addEventListener('input', applyFilter);
buttons.forEach((btn) => btn.addEventListener('click', () => {{
  activeStatus = btn.dataset.status;
  buttons.forEach((b) => b.classList.toggle('active', b === btn));
  applyFilter();
}}));
</script>
</body>
</html>
"""


def write_outputs(state: dict[str, Any]) -> None:
    STATE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    MD_OUT.write_text(render_markdown(state), encoding="utf-8")
    HTML_OUT.write_text(render_html(state), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="平台功能图谱生成/更新")
    parser.add_argument("command", choices=["update", "render"])
    parser.add_argument("--report", default="", help="E2E 报告 JSON（默认取最新）")
    args = parser.parse_args()

    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if args.command == "update":
        report_path = Path(args.report) if args.report else _latest_report()
        if not report_path.is_absolute():
            report_path = ROOT / report_path
        report = json.loads(report_path.read_text(encoding="utf-8"))
        state = build_state(registry, report, report_path)
        write_outputs(state)
        print(
            f"[feature_map] updated from {state['report_path']}: "
            f"{sum(1 for f in state['features'] if f['status'] == 'verified')}/"
            f"{len(state['features'])} verified"
        )
        print(f"[feature_map] wrote {MD_OUT.relative_to(ROOT)}, {HTML_OUT.relative_to(ROOT)}, {STATE.relative_to(ROOT)}")
        return 0
    if not STATE.exists():
        raise SystemExit("尚未生成 feature_map_state.json，请先运行 update")
    state = json.loads(STATE.read_text(encoding="utf-8"))
    # 用最新 registry 重新计算依赖/分组，同时沿用已保存的步骤结果。
    report_like = {
        "generated_at": state["run"].get("generated_at"),
        "legacy_base_url": state["run"].get("legacy_base_url"),
        "react_base_url": state["run"].get("react_base_url"),
        "models": state["run"].get("models") or {},
        "passed": state["run"].get("passed"),
        "errors": state["run"].get("errors") or [],
        "steps": {
            key: {
                "passed": value.get("passed"),
                "duration_ms": value.get("duration_ms"),
                "error": value.get("error"),
                **(value.get("evidence") or {}),
            }
            for key, value in (state["run"].get("steps") or {}).items()
        },
    }
    state = build_state(registry, report_like, ROOT / state["report_path"])
    write_outputs(state)
    print(f"[feature_map] rendered {MD_OUT.relative_to(ROOT)}, {HTML_OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
