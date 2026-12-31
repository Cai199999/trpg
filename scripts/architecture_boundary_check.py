#!/usr/bin/env python3
"""抽象阶段收尾检查：底座纯净度、模式分支、SPI 覆盖、声明式配置、架构图谱与 E2E 入口。

只读静态检查；不连接数据库、不调用模型。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 允许出现模式名词的模块：组合根/模式配置/数据表/兼容层/适配器/评测夹具。
ALLOWED_NON_KERNEL = {
    "app/application/mode_config.py",
    "app/application/mode_agent.py",
    "app/application/mode_labels.py",
    "app/application/platform_layers.py",
    "app/application/profile_service.py",
    "app/application/agent_registry.py",
    "app/application/warehouse_service.py",
    "app/application/eval_service.py",
    "app/application/narrative_playtest_service.py",
    "app/application/narrative_regression_service.py",
    "app/application/ruleset_registry.py",
    "app/application/non_narrative_eval_platform.py",
    "app/application/diagnosis_service.py",
    "app/application/story_stage_llm_service.py",
    "app/application/story_consistency_service.py",
    "app/application/debug_snapshot.py",
    "app/application/narrative_eval_platform.py",
    "app/domain/ruleset_profiles.py",
    "app/domain/mode_labels.py",
    "app/domain/story_triggers.py",
    "app/domain/narration_spec.py",
    "app/domain/character_labels.py",
    "app/domain/tags.py",
    "app/domain/views.py",
    "app/domain/combat.py",
    "app/domain/story_flywheel.py",
    "app/domain/agent_collaboration.py",
    "app/infrastructure/db/repository.py",
    "app/infrastructure/content/loader.py",
    "app/tools/policy.py",
    "app/tools/dice.py",
    # 兼容 shim：实现已迁入 CoC 规则适配层，仅为旧 import 路径保留出口。
    "app/application/keeper_policy.py",
    "app/application/madness_service.py",
    "app/application/kp_ooc_service.py",
    "app/rulesets/character_form_adapters.py",
    # CoC 专属领域模块（由 ruleset 包与 Coc 适配器引用）
    "app/domain/coc_skills.py",
    "app/domain/coc_intents.py",
    "app/domain/coc_madness.py",
    # 兼容字段/历史评分契约（新代码使用通用字段，旧字段名保留兼容）
    "app/domain/narrative_quality_platform.py",
    "app/domain/story_generation_gate.py",
    # 历史 API/文档/Demo 数据夹具
    "app/infrastructure/db/models.py",
    "app/api/schemas.py",
    "app/application/lobby_service.py",
    "app/application/style_metrics.py",
}

LEAK_TERMS = (
    r"\bcoc\b",
    r"coc7e",
    r"coc_",
    r"\bsan\b",
    r"sanity",
    r"\bd100\b",
    r"\bdnd\b",
    r"dnd5e",
    r"\bd20\b",
    r"法术位",
    r"技能点",
    r"职业点",
    r"推骰",
    r"幸运",
)
LEAK_RE = re.compile("|".join(LEAK_TERMS), re.IGNORECASE)
BRANCH_RE = re.compile(
    r"(slot|ruleset_id|descriptor\.id)\s*(==|!=)\s*['\"](?:coc|dnd|custom|coc7e|dnd5e_srd|custom_d100)['\"]"
)

CORE_DIRS = (
    "app/application",
    "app/domain",
    "app/tools",
    "app/infrastructure",
    "app/api",
)


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def scan_leaks() -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    for directory in CORE_DIRS:
        for path in sorted((ROOT / directory).rglob("*.py")):
            rel = _rel(path)
            if rel.startswith("app/rulesets/") or rel in ALLOWED_NON_KERNEL:
                continue
            if "/plugins/" in rel or rel.startswith("app/domain/rulesets/"):
                continue
            for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                match = LEAK_RE.search(line)
                if match:
                    findings.append(
                        {"file": rel, "line": index, "term": match.group(0), "text": stripped[:160]}
                    )
    return findings


def scan_branches() -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for directory in CORE_DIRS:
        for path in sorted((ROOT / directory).rglob("*.py")):
            rel = _rel(path)
            if rel.startswith("app/rulesets/") or rel in ALLOWED_NON_KERNEL:
                continue
            for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if BRANCH_RE.search(line):
                    findings.append(
                        {"file": rel, "line": index, "text": line.strip()[:160]}
                    )
    return findings


def spi_coverage() -> dict[str, Any]:
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet
    from app.rulesets.custom_d100.declarative import DeclarativeRuleSet
    from app.rulesets.custom_d100.v1 import CustomD100V1
    from app.rulesets.dnd5e.ruleset import DnD5eRuleSet
    from app.rulesets.character_adapters import character_rules_for_slot
    from app.rulesets.character_form_adapters import character_form_for_slot

    engines = {
        "coc": CoC7eRuleSet(),
        "dnd": DnD5eRuleSet(),
        "custom": CustomD100V1(),
        "custom_v3": DeclarativeRuleSet(),
    }
    core_methods = (
        "character_schema",
        "validate_character",
        "initial_character",
        "resolve_check",
        "apply_effects",
        "build_panel",
        "tool_specs",
        "prompt_fragment",
    )
    optional = (
        "narration_validation_spec",
        "resolve_planned_check",
        "apply_failure_resource_effects",
    )
    matrix: dict[str, Any] = {}
    for name, engine in engines.items():
        matrix[name] = {
            "core": {m: callable(getattr(engine, m, None)) for m in core_methods},
            "optional": {m: callable(getattr(engine, m, None)) for m in optional},
            "character_adapter": character_rules_for_slot(name).__class__.__name__,
            "form_adapter": character_form_for_slot(name).__class__.__name__,
        }
    return matrix


def check_docs_and_e2e() -> dict[str, bool]:
    required_docs = (
        "docs/architecture-map/INDEX.md",
        "docs/architecture-map/spi.md",
        "docs/architecture-map/capabilities.md",
        "docs/architecture-map/features/coc.md",
        "docs/architecture-map/features/coc-capability-card.md",
        "docs/architecture-map/features/dnd.md",
        "docs/architecture-map/features/custom.md",
        "docs/architecture-map/e2e.md",
        "docs/architecture-map/contribution-discipline.md",
    )
    e2e_files = (
        "tests/test_golden_coc.py",
        "tests/test_golden_dnd.py",
        "tests/test_custom_declarative.py",
        "scripts/dnd_vertical_slice_acceptance.py",
    )
    declarative_cfg = ROOT / "app/content/declarative/custom_d100_v3.json"
    cfg = {}
    if declarative_cfg.exists():
        cfg = json.loads(declarative_cfg.read_text(encoding="utf-8"))
    check = cfg.get("check") if isinstance(cfg.get("check"), dict) else {}
    effects = cfg.get("effects") if isinstance(cfg.get("effects"), dict) else {}
    coc_eval_assets = (
        "app/rulesets/coc7e/capability_card.json",
        "app/rulesets/coc7e/eval_data.json",
        "app/rulesets/coc7e/eval_suite.py",
        "scripts/coc_eval_suite.py",
        "tests/test_coc_eval_suite.py",
    )
    return {
        "architecture_map_docs": all((ROOT / item).exists() for item in required_docs),
        "e2e_entries": all((ROOT / item).exists() for item in e2e_files),
        "coc_eval_assets": all((ROOT / item).exists() for item in coc_eval_assets),
        "declarative_config": bool(
            cfg.get("resources")
            and check.get("dice")
            and check.get("target_formula")
            and check.get("success_formula")
            and effects.get("delta_formula")
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-out", default="")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    leaks = scan_leaks()
    branches = scan_branches()
    coverage = spi_coverage()
    infra = check_docs_and_e2e()
    spi_ok = all(
        all(item["core"].values()) for item in coverage.values()
    ) and all(
        coverage[name]["optional"]["narration_validation_spec"]
        and coverage[name]["optional"]["resolve_planned_check"]
        and coverage[name]["optional"]["apply_failure_resource_effects"]
        for name in ("coc", "dnd", "custom")
    )
    report = {
        "schema_version": "architecture_boundary_check.v1",
        "leak_findings": leaks,
        "mode_branch_findings": branches,
        "spi_coverage": coverage,
        "spi_coverage_ok": spi_ok,
        "infra": infra,
        "allowlist_files": sorted(ALLOWED_NON_KERNEL),
        "allowlist_note": (
            "组合根/模式配置/数据表/兼容层/旧 API 字段与 CoC 专属历史评测数据模块；"
            "核心规则逻辑经 SPI/适配器或数据驱动实现。"
        ),
        "passed": bool(not leaks and not branches and spi_ok and all(infra.values())),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    print(text)
    if args.strict and not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
