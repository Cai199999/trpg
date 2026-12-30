#!/usr/bin/env python3
"""平台层次治理 CLI。

用法：
    python scripts/layers.py check      # 静态自检：模块归属/层完整性/简图同步
    python scripts/layers.py render     # 重新生成简图与 layers.json
    python scripts/layers.py find 引导  # 新功能检索：有对应层吗？
    python scripts/layers.py changed    # 当前改动落在哪些层
    python scripts/layers.py status     # 量化状态（--write 写入状态页）

改代码后至少执行：check + render + status --write。
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.platform_layers import (  # noqa: E402
    FLOW_EDGES,
    LAYERS,
    export_json,
    find_layers,
    iter_app_modules,
    layers_for_path,
    render_markdown,
    validate_registry,
)

DOC_DIR = ROOT / "docs" / "architecture"
MAP_FILE = DOC_DIR / "PLATFORM_LAYERS.md"
JSON_FILE = DOC_DIR / "layers.json"
STATUS_FILE = DOC_DIR / "LAYERS_STATUS.md"

EVENT_SIGNALS = {
    "event:check.resolved": "check.resolved",
    "event:node.resolved": "node.resolved",
    "event:ending.reached": "ending.reached",
    "event:hint.offered": "hint.offered",
    "event:guide.exhausted": "guide.exhausted",
    "event:replan.applied": "replan.applied",
    "event:recovery.node.created": "recovery.node.created",
    "event:keeper.failure_forward": "keeper.failure_forward",
    "event:npc.talk": "npc.talk",
    "event:llm.fallback": "llm.fallback",
    "event:story.finalized": "story.finalized",
}
SCRIPT_LAYERS = {
    "scripts/agent_worker.py": "L5",
    "scripts/e2e_modes.py": "L8",
    "scripts/eval_e2e.py": "L8",
    "scripts/build_coc_golden.py": "L8",
    "scripts/compare_coc_style.py": "L8",
    "scripts/story_eval.py": "L8",
    "scripts/rag_logs.py": "L8",
    "scripts/rag_tune.py": "L8",
    "scripts/export_story_golden.py": "L8",
    "scripts/world_response_probe.py": "L8",
    "scripts/story_judge.py": "L8",
    "scripts/judge_calibration.py": "L8",
    "scripts/judge_review_page.py": "L8",
    "scripts/judge_review_server.py": "L8",
    "scripts/tension_probe.py": "L8",
    "scripts/narrative_regression_longrun.py": "L8",
    "scripts/mysql_migrate.py": "L9",
    "scripts/mysql_backup.py": "L9",
    "scripts/layers.py": "L11",
    "scripts/dev_up.py": "L9",
    "scripts/run_house.py": "L9",
    "scripts/run_portal.py": "L9",
}


def _layers_for_changed(path: str) -> list[str]:
    if path.startswith("app/static/"):
        return ["L10"]
    if path.startswith("app/content/"):
        return ["L4"]
    if path.startswith("app/") and path.endswith(".py"):
        return layers_for_path(path)
    if path.startswith("tests/"):
        return ["L11"]
    if path.startswith(("docs/architecture/", "docs/memory/")):
        return ["L11"]
    if path in SCRIPT_LAYERS:
        return [SCRIPT_LAYERS[path]]
    if path.startswith("scripts/"):
        return ["L9"]
    if path.startswith("migrations/"):
        return ["L9"]
    return []


class _MysqlConn:
    """把 SQLAlchemy MySQL 连接适配成脚本原有的位置参数写法。"""

    def __init__(self, connection: Any, engine: Any) -> None:
        self._conn = connection
        self._engine = engine

    def execute(self, sql: str, params: list[Any] | tuple[Any, ...] | None = None) -> Any:
        from sqlalchemy import text

        values = list(params or [])
        if values:
            for index in range(len(values)):
                sql = sql.replace("?", f":p{index}", 1)
            return self._conn.execute(
                text(sql), {f"p{index}": value for index, value in enumerate(values)}
            )
        return self._conn.execute(text(sql))

    def has_table(self, table: str) -> bool:
        from sqlalchemy import inspect

        return inspect(self._conn).has_table(table)

    def table_names(self) -> set[str]:
        from sqlalchemy import inspect

        return set(inspect(self._conn).get_table_names())

    def db_size_mb(self) -> float:
        from sqlalchemy import text

        row = self._conn.execute(
            text(
                "select coalesce(sum(data_length + index_length), 0) "
                "from information_schema.tables where table_schema = database()"
            )
        ).fetchone()
        return round(float((row or [0])[0] or 0) / (1024 * 1024), 3)

    def close(self) -> None:
        self._conn.close()
        self._engine.dispose()


def _database_targets() -> list[tuple[str, str]]:
    """返回需要统计的 MySQL 业务库连接串（四库由 TRPG_MYSQL_BASE 派生）。"""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    from app.config import settings

    base = (settings.trpg_mysql_base or "").strip()
    if base:
        parts = urlsplit(base)
        query = dict(parse_qsl(parts.query))
        query.setdefault("charset", settings.trpg_mysql_charset)
        targets: list[tuple[str, str]] = []
        for mode in ("portal", "coc", "dnd", "custom"):
            url = urlunsplit(
                (
                    parts.scheme,
                    parts.netloc,
                    f"/{settings.trpg_mysql_db_prefix}{mode}",
                    urlencode(query),
                    parts.fragment,
                )
            )
            targets.append((f"{settings.trpg_mysql_db_prefix}{mode}", url))
        return targets
    url = (settings.database_url or settings.mysql_test_url or "").strip()
    if url.startswith("mysql"):
        return [("database", url)]
    return []


def _connect(url: str) -> _MysqlConn | None:
    from sqlalchemy import create_engine
    from sqlalchemy.exc import SQLAlchemyError

    if not str(url).startswith("mysql"):
        return None
    engine = create_engine(url, future=True)
    try:
        return _MysqlConn(engine.connect(), engine)
    except SQLAlchemyError:
        engine.dispose()
        return None


def _table_exists(conn: _MysqlConn, table: str) -> bool:
    return conn.has_table(table)


def _count(conn: _MysqlConn, table: str, where: str = "") -> int:
    if not _table_exists(conn, table):
        return 0
    sql = f"select count(*) from `{table}`"
    if where:
        sql += f" where {where}"
    return int(conn.execute(sql).fetchone()[0])


def _distinct(conn: _MysqlConn, table: str, column: str) -> int:
    if not _table_exists(conn, table):
        return 0
    return int(
        conn.execute(
            f"select count(distinct {column}) from `{table}` "
            f"where {column} is not null and {column} != ''"
        ).fetchone()[0]
    )


def _event_count(
    conn: _MysqlConn, event_type: str, where_extra: str = ""
) -> int:
    if not _table_exists(conn, "event"):
        return 0
    sql = "select count(*) from event where type=?"
    params: list[Any] = [event_type]
    if where_extra:
        sql += f" and {where_extra}"
    return int(conn.execute(sql, params).fetchone()[0])


def _json_loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _snapshot_stats(conn: _MysqlConn) -> tuple[int, int, int, int, int, int]:
    """返回 (快照数, intent=other 数, 有语义检查数, 存在阻塞结局数,
    CoC 失败回合数, 其中结算了代价的回合数)。"""
    if not _table_exists(conn, "turn_snapshot"):
        return 0, 0, 0, 0, 0, 0
    total = other = semantic = blocked = keeper_failures = keeper_costs = 0
    for row in conn.execute("select payload_json from turn_snapshot"):
        payload = _json_loads(row[0])
        total += 1
        if payload.get("intent_label") == "other":
            other += 1
        graph = payload.get("ending_reachability_check") or {}
        if "semantic_blocked_ending_ids" in graph:
            semantic += 1
            if graph.get("semantic_blocked_ending_ids"):
                blocked += 1
        keeper = payload.get("keeper") or {}
        if not isinstance(keeper, dict) or not keeper.get("contract"):
            continue
        check_state = str(
            payload.get("check_state")
            or (payload.get("extra") or {}).get("check_state")
            or ""
        )
        routing = payload.get("routing_decision") or {}
        advanced = bool(payload.get("key_node_advanced")) or bool(
            (routing.get("next") if isinstance(routing, dict) else None)
            or (routing.get("ending_id") if isinstance(routing, dict) else None)
        )
        if check_state in {"failure", "critical_failure"} and advanced:
            keeper_failures += 1
            if keeper.get("failure_consequence"):
                keeper_costs += 1
    return total, other, semantic, blocked, keeper_failures, keeper_costs


def _prompt_sections_count(conn: _MysqlConn) -> int:
    """统计带 prompt_sections 的快照数（P0 预算观测样本）。"""
    if not _table_exists(conn, "turn_snapshot"):
        return 0
    count = 0
    for row in conn.execute("select payload_json from turn_snapshot"):
        payload = _json_loads(row[0])
        extra = payload.get("extra") or {}
        if isinstance(extra, dict) and extra.get("prompt_sections"):
            count += 1
    return count


def _mode_health(root: Path) -> int:
    pid_file = root / "data" / "runtime" / "pids.json"
    if not pid_file.exists():
        return 0
    try:
        data = json.loads(pid_file.read_text(encoding="utf-8"))
        urls = list((data.get("service_urls") or {}).values())
    except (ValueError, OSError):
        return 0
    healthy = 0
    for url in urls:
        parsed = urlparse(str(url))
        if not parsed.hostname or not parsed.port:
            continue
        try:
            with socket.create_connection((parsed.hostname, parsed.port), timeout=0.3):
                healthy += 1
        except OSError:
            continue
    return healthy


def _static_metrics(root: Path) -> dict[str, Any]:
    modules = iter_app_modules(root)
    mapped = [path for path in modules if layers_for_path(path)]
    test_files = list((root / "tests").glob("test_*.py"))
    static_files = [
        path for path in (root / "app" / "static").rglob("*") if path.is_file()
    ]
    migrations = list((root / "migrations" / "versions").glob("*.py"))
    pack_manifests = list((root / "app" / "content" / "packs").glob("*/manifest.json"))
    golden_sources = list((root / "data" / "golden" / "coc" / "stats").glob("*.json"))
    return {
        "static:app_modules": len(modules),
        "static:mapped_ratio": (len(mapped) / len(modules)) if modules else None,
        "static:layers_with_signals": sum(
            1 for layer in LAYERS if layer.get("signals")
        ),
        "static:test_files": len(test_files),
        "static:static_files": len(static_files),
        "static:migrations": len(migrations),
        "static:content_packs": len(pack_manifests),
        "static:golden_sources": len(golden_sources),
    }


def collect_metrics(root: Path, *, with_tests: bool = False) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    metrics.update(_static_metrics(root))

    tables_seen: set[str] = set()
    total_snapshots = other_intents = semantic_snapshots = blocked_snapshots = 0
    keeper_failures = keeper_costs = prompt_sections_samples = 0
    db_size_mb = 0.0
    for name, url in _database_targets():
        conn = _connect(url)
        if conn is None:
            continue
        try:
            tables_seen.update(conn.table_names())
            db_size_mb += conn.db_size_mb()
            _add = lambda key, value: metrics.__setitem__(  # noqa: E731
                key, int(metrics.get(key, 0)) + int(value)
            )
            _add("db:user.count", _count(conn, "user"))
            _add("db:profile.count", _count(conn, "profile"))
            _add("db:room.count", _count(conn, "room"))
            _add("db:room.status:playing", _count(conn, "room", "status='playing'"))
            _add("db:room_member.count", _count(conn, "room_member"))
            _add("db:character.count", _count(conn, "character"))
            _add("db:interaction_event.count", _count(conn, "interaction_event"))
            _add("db:feedback.count", _count(conn, "feedback"))
            _add(
                "db:interaction_event.action.count",
                _count(
                    conn,
                    "interaction_event",
                    "input_type in ('free_text','option','quick_action')",
                ),
            )
            _add(
                "db:interaction_event.client_ms.count",
                _count(conn, "interaction_event", "client_decision_ms is not null"),
            )
            ruleset_count = _distinct(conn, "room", "ruleset_id")
            metrics["db:room.ruleset_count"] = max(
                int(metrics.get("db:room.ruleset_count", 0)), ruleset_count
            )
            for signal, event_type in EVENT_SIGNALS.items():
                _add(signal, _event_count(conn, event_type))
            failed_tools = 0
            if _table_exists(conn, "event"):
                for row in conn.execute(
                    "select payload_json from event where type='agent.tool_call'"
                ):
                    payload = _json_loads(row[0])
                    if payload.get("ok") is False:
                        failed_tools += 1
            _add("event:agent.tool_call.failed", failed_tools)
            stats = _snapshot_stats(conn)
            total_snapshots += stats[0]
            other_intents += stats[1]
            semantic_snapshots += stats[2]
            blocked_snapshots += stats[3]
            keeper_failures += stats[4]
            keeper_costs += stats[5]
            prompt_sections_samples += _prompt_sections_count(conn)
        finally:
            conn.close()

    metrics["db:turn_snapshot.count"] = total_snapshots
    metrics["snapshot:intent_other_ratio"] = (
        other_intents / total_snapshots if total_snapshots else None
    )
    metrics["snapshot:blocked_ending_ratio"] = (
        blocked_snapshots / semantic_snapshots if semantic_snapshots else None
    )
    metrics["snapshot:failure_cost_ratio"] = (
        keeper_costs / keeper_failures if keeper_failures else None
    )
    metrics["snapshot:prompt_sections_samples"] = prompt_sections_samples
    metrics["static:db_size_mb"] = round(db_size_mb, 3)
    metrics["static:tables"] = len(tables_seen)
    metrics["runtime:mode_health"] = _mode_health(root)

    if with_tests:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"(\d+) passed", output)
        passed = int(match.group(1)) if match else None
        metrics["pytest:passed"] = passed if result.returncode == 0 else None
        metrics["pytest:exit"] = result.returncode
    else:
        metrics["pytest:passed"] = None
        metrics["pytest:exit"] = None
    return metrics


def _format_value(signal: dict[str, Any], value: Any) -> str:
    if value is None:
        return "n/a"
    if signal.get("unit") == "%":
        return f"{float(value) * 100:.1f}%"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


def _eval_signal(signal: dict[str, Any], value: Any) -> str:
    expect = signal.get("expect") or {}
    if value is None:
        return "n/a"
    if not expect:
        return "观察"
    op = expect.get("op")
    target = float(expect.get("value"))
    current = float(value)
    passed = {
        ">=": current >= target,
        "<=": current <= target,
        "==": abs(current - target) < 1e-9,
        ">": current > target,
        "<": current < target,
    }.get(op)
    if passed is None:
        return "观察"
    return "通过" if passed else "警告"


def _status_rows(metrics: dict[str, Any]) -> list[tuple[str, str, str, str, str]]:
    rows = []
    for layer in LAYERS:
        for signal in layer.get("signals") or []:
            value = metrics.get(signal["source"])
            expect = signal.get("expect") or {}
            target = (
                f'{expect.get("op", "")} {expect.get("value", "")}'.strip()
                if expect
                else "观察"
            )
            rows.append(
                (
                    layer["id"],
                    signal["name"],
                    _format_value(signal, value),
                    target,
                    _eval_signal(signal, value),
                )
            )
    return rows


def _write_status(root: Path, metrics: dict[str, Any]) -> str:
    issues = validate_registry(root)
    modules = iter_app_modules(root)
    mapped = [path for path in modules if layers_for_path(path)]
    rows = _status_rows(metrics)
    warnings = [row for row in rows if row[-1] == "警告"]
    na = [row for row in rows if row[-1] == "n/a"]
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# 层状态与可检测性",
        "",
        f"> 生成时间：{stamp}；由 `python scripts/layers.py status --write` 生成。",
        "",
        "## 自检",
        "",
        f"- 注册表校验：{'PASS' if not issues else 'FAIL'}（{len(issues)} 个问题）",
        f"- 模块归属：{len(mapped)}/{len(modules)}（"
        f"{(len(mapped) / len(modules) * 100 if modules else 0):.1f}%）",
        f"- 层数：{len(LAYERS)}；主链路边：{len(FLOW_EDGES)}",
        f"- 简图同步：{'PASS' if not issues or all('简图未同步' not in i for i in issues) else 'FAIL'}",
        "",
        "## 已知缺口",
        "",
        "| 层 | 缺口 |",
        "| --- | --- |",
    ]
    gaps = [(layer["id"], gap) for layer in LAYERS for gap in layer.get("gaps") or []]
    lines.extend(f"| {layer_id} | {gap} |" for layer_id, gap in gaps)
    lines.extend(
        [
            "",
            "## 量化指标",
            "",
            "| 层 | 信号 | 当前值 | 目标 | 状态 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    lines.extend(["", "## 发现", ""])
    if issues:
        lines.extend(f"- ❌ {issue}" for issue in issues)
    if warnings:
        lines.extend(
            f"- ⚠️ {row[0]} / {row[1]}：{row[2]}（目标 {row[3]}）" for row in warnings
        )
    if na:
        names = "、".join(f"{row[0]}/{row[1]}" for row in na[:8])
        lines.append(f"- ℹ️ {len(na)} 个信号当前无数据：{names}。")
    if not issues and not warnings:
        lines.append("- ✅ 没有阻塞项。")
    lines.append("")
    content = "\n".join(lines)
    STATUS_FILE.write_text(content, encoding="utf-8")
    return content


def cmd_check(_: argparse.Namespace) -> int:
    issues = validate_registry(ROOT)
    modules = iter_app_modules(ROOT)
    mapped = [path for path in modules if layers_for_path(path)]
    unmapped = [path for path in modules if not layers_for_path(path)]
    print(
        f"[layers] 层={len(LAYERS)} app模块={len(modules)} "
        f"已归属={len(mapped)} 未归属={len(unmapped)}"
    )
    if issues:
        print("[layers] FAIL")
        for issue in issues:
            print(f"  - {issue}")
        return 1
    print("[layers] PASS：模块归属、层完整性、简图同步均通过")
    return 0


def cmd_render(_: argparse.Namespace) -> int:
    DOC_DIR.mkdir(parents=True, exist_ok=True)
    MAP_FILE.write_text(render_markdown(), encoding="utf-8")
    JSON_FILE.write_text(export_json(), encoding="utf-8")
    print(f"[layers] 已生成 {MAP_FILE.relative_to(ROOT)}")
    print(f"[layers] 已生成 {JSON_FILE.relative_to(ROOT)}")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    matches = find_layers(args.keyword)
    if not matches:
        print(
            f"[layers] 未找到与「{args.keyword}」对应的层。\n"
            "→ 在依赖位置新建一层，并补 module_patterns、signals、tests/verification。"
        )
        return 0
    print(f"[layers] 「{args.keyword}」命中 {len(matches)} 层：")
    for item in matches:
        print(
            f"  {item['layer']} {item['name']}  score={item['score']}  "
            f"匹配={', '.join(item['matched'])}"
        )
    print("→ 优先并入最高分层；若职责确实不同，再新建层。")
    return 0


def cmd_changed(_: argparse.Namespace) -> int:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "-uall"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    paths: list[str] = []
    for line in result.stdout.splitlines():
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1]
        if raw:
            paths.append(raw)
    if not paths:
        print("[layers] 工作区没有改动")
        return 0

    by_layer: dict[str, list[str]] = {}
    unmapped: list[str] = []
    for path in paths:
        if not path.startswith(("app/", "tests/", "scripts/", "migrations/", "docs/")):
            continue
        layer_ids = _layers_for_changed(path)
        if layer_ids:
            for layer_id in layer_ids:
                by_layer.setdefault(layer_id, []).append(path)
        elif path.startswith("app/"):
            unmapped.append(path)

    print("[layers] 当前改动 → 层：")
    for layer_id in sorted(by_layer):
        layer = next(item for item in LAYERS if item["id"] == layer_id)
        print(f"  {layer_id} {layer['name']}:")
        for path in by_layer[layer_id]:
            print(f"    - {path}")
    if unmapped:
        print("[layers] 未归属模块（必须补 module_patterns）：")
        for path in unmapped:
            print(f"  - {path}")
        return 1
    print("[layers] 提醒：改动后执行 check + render + status --write")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    metrics = collect_metrics(ROOT, with_tests=args.tests)
    content = _write_status(ROOT, metrics) if args.write else ""
    rows = _status_rows(metrics)
    warnings = [row for row in rows if row[-1] == "警告"]
    na = [row for row in rows if row[-1] == "n/a"]
    print(
        f"[layers] 指标 {len(rows)} 项：通过="
        f"{len([row for row in rows if row[-1] == '通过'])} "
        f"警告={len(warnings)} n/a={len(na)}"
    )
    for row in warnings:
        print(f"  ⚠️ {row[0]} / {row[1]}：{row[2]}（目标 {row[3]}）")
    if args.write:
        print(f"[layers] 已写入 {STATUS_FILE.relative_to(ROOT)}")
    else:
        print("[layers] 加 --write 可写入 docs/architecture/LAYERS_STATUS.md")
    return 1 if warnings else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="平台层次治理")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="静态自检")
    sub.add_parser("render", help="生成简图与 layers.json")
    find_parser = sub.add_parser("find", help="按关键词检索层")
    find_parser.add_argument("keyword")
    sub.add_parser("changed", help="当前改动落在哪些层")
    status_parser = sub.add_parser("status", help="量化状态")
    status_parser.add_argument("--write", action="store_true")
    status_parser.add_argument("--tests", action="store_true")

    args = parser.parse_args()
    handlers = {
        "check": cmd_check,
        "render": cmd_render,
        "find": cmd_find,
        "changed": cmd_changed,
        "status": cmd_status,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
