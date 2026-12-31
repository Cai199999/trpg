"""内容包加载器：扫描目录、校验 manifest、缓存只读对象。

安全约束：
- 所有路径必须位于包根目录内，拒绝绝对路径、`..` 与符号链接逃逸；
- 单文件大小与模组数量设上限；
- 内容包只读 JSON，不执行任何代码。
"""

from __future__ import annotations

from app.domain.ruleset_profiles import profile_for_ruleset

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from app.config import settings
from app.domain.content import ContentPack, ModuleData, PregenData
from app.domain.errors import GameError

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_MODULES = 50
_SCHEMA_PATH = Path(__file__).with_name("manifest.schema.json")


def _invalid(message: str) -> GameError:
    return GameError("CONTENT_PACK_INVALID", message, 422)


class ContentPackLoader:
    """从 app/content/packs 加载内容包。"""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir or (settings.content_dir / "packs"))
        self._cache: dict[tuple[str, str], ContentPack] = {}
        with _SCHEMA_PATH.open("r", encoding="utf-8") as handle:
            self._validator = Draft202012Validator(json.load(handle))

    def refresh(self) -> None:
        self._cache.clear()

    def load_all(self, *, force: bool = False) -> list[ContentPack]:
        if self._cache and not force:
            return list(self._cache.values())
        packs: dict[tuple[str, str], ContentPack] = {}
        if self.base_dir.exists():
            for root in sorted(self.base_dir.iterdir()):
                if not root.is_dir() or not (root / "manifest.json").exists():
                    continue
                pack = self._load_pack(root)
                packs[(pack.id, pack.version)] = pack
        self._cache = packs
        return list(packs.values())

    def get(self, pack_id: str, version: str | None = None) -> ContentPack:
        self.load_all()
        if version is not None:
            pack = self._cache.get((pack_id, version))
            if pack is not None:
                return pack
        else:
            candidates = [
                pack for (pid, _), pack in self._cache.items() if pid == pack_id
            ]
            if candidates:
                # 未指定版本时取版本号最大的一个。
                return sorted(candidates, key=lambda item: item.version)[-1]
        raise GameError(
            "CONTENT_PACK_NOT_FOUND",
            f"内容包不存在：{pack_id}@{version or '*'}",
            404,
        )

    def _load_pack(self, root: Path) -> ContentPack:
        manifest_path = root / "manifest.json"
        manifest = self._read_json(manifest_path)
        errors = sorted(self._validator.iter_errors(manifest), key=lambda e: e.path)
        if errors:
            error = errors[0]
            location = ".".join(str(part) for part in error.path) or "manifest"
            raise _invalid(f"{root.name} manifest 非法（{location}）：{error.message}")

        if manifest["id"] != root.name:
            raise _invalid(f"目录名 {root.name} 与 manifest.id {manifest['id']} 不一致")

        ruleset = manifest["ruleset"]
        ruleset_id = ruleset["id"]
        supported = tuple(ruleset["supported_versions"])
        schemas = dict(ruleset["character_schemas"])
        if set(schemas) != set(supported):
            raise _invalid(
                "ruleset.character_schemas 必须覆盖且只覆盖 supported_versions"
            )

        license_info = manifest["license"]
        self._check_license(root, ruleset_id, license_info)

        modules: dict[str, ModuleData] = {}
        for item in manifest["modules"][:MAX_MODULES]:
            if item["id"] in modules:
                raise _invalid(f"模组 id 重复：{item['id']}")
            module_path = self._safe_path(root, item["path"])
            data = self._read_json(module_path)
            module_ruleset = data.get("ruleset", {})
            if module_ruleset.get("id") and module_ruleset["id"] != ruleset_id:
                raise _invalid(
                    f"模组 {item['id']} 的 ruleset.id={module_ruleset['id']} "
                    f"与包 ruleset.id={ruleset_id} 不一致"
                )
            mock_script = None
            if item.get("mock_script"):
                mock_script = self._load_mock(
                    root, item["mock_script"], set(manifest["tools"]["allow"])
                )
            modules[item["id"]] = ModuleData(
                id=item["id"],
                title=item.get("title") or data.get("title", ""),
                schema_version=item["schema_version"],
                path=str(module_path),
                duration_min=int(
                    item.get("duration_min")
                    or data.get("duration", {}).get("target_min", 0)
                ),
                players=dict(item.get("players") or data.get("players", {})),
                content_rating=item.get("content_rating")
                or data.get("content_rating", ""),
                data=data,
                mock_script=mock_script,
                summary=self._module_summary(item, data),
                preset_tier=self._preset_tier(item, data),
            )

        if not modules:
            raise _invalid("内容包至少需要一个模组")

        pregens: dict[str, PregenData] = {}
        for item in manifest.get("pregens", []):
            pregen_path = self._safe_path(root, item["path"])
            raw = self._read_json(pregen_path)
            sheet = raw.get("sheet", raw)
            module_ids = tuple(item.get("module_ids", []))
            unknown = set(module_ids) - set(modules)
            if unknown:
                raise _invalid(
                    f"预制卡 {item['id']} 引用了不存在的模组：{sorted(unknown)}"
                )
            pregens[item["id"]] = PregenData(
                id=item["id"],
                name=raw.get("name") or sheet.get("name", item["id"]),
                sheet=sheet,
                module_ids=module_ids,
            )

        character_schema = self._read_json(
            self._safe_path(root, manifest["character_schema"]["path"])
        )
        run_sheet_schema = self._read_json(
            self._safe_path(root, manifest["run_sheet_schema"]["path"])
        )
        mechanics: dict[str, Any] = {}
        if manifest.get("mechanics", {}).get("path"):
            mechanics = self._read_json(
                self._safe_path(root, manifest["mechanics"]["path"])
            )

        return ContentPack(
            id=manifest["id"],
            version=manifest["version"],
            kind=manifest["kind"],
            title=manifest.get("title", manifest["id"]),
            description=manifest.get("description", ""),
            root=root.resolve(),
            ruleset_id=ruleset_id,
            supported_versions=supported,
            character_schemas=schemas,
            license=license_info,
            character_schema=character_schema,
            run_sheet_schema=run_sheet_schema,
            mechanics=mechanics,
            allowed_tools=tuple(manifest["tools"]["allow"]),
            modules=modules,
            pregens=pregens,
            manifest=manifest,
            item_policy=(
                manifest.get("item_policy")
                if isinstance(manifest.get("item_policy"), dict)
                else {}
            ),
        )

    def _check_license(
        self, root: Path, ruleset_id: str, license_info: dict[str, Any]
    ) -> None:
        attribution = license_info.get("attribution", "").strip()
        if not attribution:
            raise _invalid("license.attribution 不能为空")

        notice_file = license_info.get("notice_file")
        if notice_file:
            notice_path = self._safe_path(root, notice_file)
            if not notice_path.is_file():
                raise _invalid(f"license.notice_file 不存在：{notice_file}")

        license_requirements = profile_for_ruleset(
            ruleset_id
        ).content_license_requirements
        if "cc-by-4.0" in license_requirements:
            if license_info.get("spdx") != "CC-BY-4.0":
                raise _invalid("DnD SRD 内容包必须使用 CC-BY-4.0")
            if "notice" in license_requirements and not notice_file:
                raise _invalid("DnD SRD 内容包必须提供 NOTICE 文件")
            if "url" in license_requirements and not license_info.get("url"):
                raise _invalid("DnD SRD 内容包必须提供许可 URL")

        if (
            "compatibility_notice" in license_requirements
            and not license_info.get("compatibility_notice", "").strip()
        ):
            raise _invalid("CoC 内容包必须提供非官方兼容声明")

    def _load_mock(
        self, root: Path, relative: str, allowed_tools: set[str]
    ) -> dict[str, Any]:
        script = self._read_json(self._safe_path(root, relative))
        stages = script.get("stages", [])
        if not isinstance(stages, list):
            raise _invalid("mock 脚本 stages 必须是数组")
        for index, stage in enumerate(stages):
            for call in stage.get("tool_calls", []):
                tool = str(call.get("tool", ""))
                if tool not in allowed_tools:
                    raise _invalid(
                        f"mock 第 {index} 幕调用未授权工具：{tool or '(空)'}"
                    )
        return script

    @staticmethod
    def _preset_tier(item: dict[str, Any], data: dict[str, Any]) -> str:
        tier = str(data.get("preset_tier") or item.get("preset_tier") or "semi")
        if tier not in {"full", "semi"}:
            raise _invalid(f"模组 {item['id']} 的 preset_tier 非法：{tier}")
        return tier

    def _module_summary(
        self, item: dict[str, Any], data: dict[str, Any]
    ) -> dict[str, Any]:
        """玩家安全摘要：不含秘密、节点、线索与结局。"""
        return {
            "id": item["id"],
            "title": item.get("title") or data.get("title", ""),
            "premise": data.get("premise", ""),
            "duration_min": int(
                item.get("duration_min")
                or data.get("duration", {}).get("target_min", 0)
            ),
            "players": dict(item.get("players") or data.get("players", {})),
            "content_rating": item.get("content_rating")
            or data.get("content_rating", ""),
            "preset_tier": self._preset_tier(item, data),
            "genre": data.get("genre", ""),
            "tone": data.get("tone", ""),
            "difficulty": data.get("difficulty", ""),
        }

    def _safe_path(self, root: Path, relative: str) -> Path:
        if not relative:
            raise _invalid("内容包路径不能为空")
        candidate = Path(relative)
        if candidate.is_absolute():
            raise _invalid(f"内容包路径不能是绝对路径：{relative}")
        if ".." in candidate.parts:
            raise _invalid(f"内容包路径不能包含 ..：{relative}")
        resolved_root = root.resolve()
        resolved = (resolved_root / candidate).resolve()
        try:
            resolved.relative_to(resolved_root)
        except ValueError as exc:
            raise _invalid(f"内容包路径越界：{relative}") from exc
        return resolved

    def _read_json(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            raise _invalid(f"文件不存在：{path}")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise _invalid(f"文件超过大小上限：{path}")
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except json.JSONDecodeError as exc:
            raise _invalid(f"JSON 解析失败：{path}（{exc}）") from exc
        if not isinstance(data, dict):
            raise _invalid(f"JSON 顶层必须是对象：{path}")
        return data
