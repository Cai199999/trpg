"""角色职业模板：可写入、可保留、可被角色 Agent 调用。

边界：
- 模板存数据库，不在代码里散落；
- 内置模板只在缺失时插入，不覆盖用户修改；
- 匹配按 key/label/alias 最长命中，避免“侦探”抢“私家侦探”；
- 模板只提供职业、信念、暗线、描述等默认值，不直接改角色卡。
"""

from __future__ import annotations

from typing import Any

from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

BUILTIN_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "key": "archaeologist",
        "label": "考古学家",
        "aliases": ["考古学家", "考古", "archaeologist"],
        "belief": "过去埋着的真相，比现在更值得相信。",
        "secret_line": "我隐瞒了上一次发掘中真正被带走的东西。",
        "description": "熟悉遗迹、古物与年代判断。",
    },
    {
        "key": "scholar",
        "label": "学者",
        "aliases": ["学者", "教授", "研究员", "历史学家", "scholar"],
        "belief": "知识必须被验证，而不是被信仰。",
        "secret_line": "我隐瞒了一篇不该发表的论文。",
        "description": "以文献、理论和跨学科知识推进调查。",
    },
    {
        "key": "doctor",
        "label": "医生",
        "aliases": ["医生", "护士", "外科医生", "doctor", "nurse"],
        "belief": "先救人，再追问。",
        "secret_line": "我隐瞒了一次没有记录在案的手术。",
        "description": "急救、医学与人体相关的判断。",
    },
    {
        "key": "journalist",
        "label": "记者",
        "aliases": ["记者", "journalist", "reporter"],
        "belief": "真相必须被记录下来。",
        "secret_line": "我隐瞒了自己与失踪者的私人关系。",
        "description": "采访、调查与把线索拼成故事。",
    },
    {
        "key": "detective",
        "label": "侦探",
        "aliases": ["侦探", "私家侦探", "警探", "detective"],
        "belief": "每个细节都会留下答案。",
        "secret_line": "我隐瞒了一桩没有结案的旧案。",
        "description": "观察、追踪与从细节还原经过。",
    },
    {
        "key": "diver",
        "label": "潜水员",
        "aliases": ["潜水员", "潜水", "diver"],
        "belief": "水下没有秘密，只有还没被看见的东西。",
        "secret_line": "我隐瞒了一次没有上报的沉船事故。",
        "description": "水下搜救、沉船探索与封闭水域经验。",
    },
    {
        "key": "writer",
        "label": "作家",
        "aliases": ["作家", "小说家", "writer", "author"],
        "belief": "故事必须有人写下来。",
        "secret_line": "我隐瞒了自己正在写的那本书。",
        "description": "以叙事、文献与对人性的理解推进调查。",
    },
    {
        "key": "thug",
        "label": "地下打手",
        "aliases": ["打手", "保镖", "格斗", "thug"],
        "belief": "钱要赚，命也要保住。",
        "secret_line": "我以前替人做过一件不能见光的事，这次可能被认出来。",
        "description": "以力量、恐吓与街头经验解决问题。",
    },
    {
        "key": "investigator",
        "label": "调查员",
        "aliases": ["调查员", "investigator"],
        "belief": "我想知道自己为什么会在这里。",
        "secret_line": "我隐瞒了一段与这件事有关的过去。",
        "description": "默认调查职业，适配未明确指定职业的角色。",
    },
)
# 内置模板的信念只是历史默认文案，不再自动写进新角色卡，
# 以免所有角色都得到“XX 应当被 XX”这类模板句。
BUILTIN_TEMPLATE_BELIEFS = frozenset(item["belief"] for item in BUILTIN_TEMPLATES)


class CharacterTemplateService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def list_templates(self) -> list[dict[str, Any]]:
        with db_session() as session:
            self._ensure_builtins(session)
            return [
                self._to_dict(item)
                for item in self.repo.list_character_templates(session)
            ]

    def match(self, text: str) -> dict[str, Any] | None:
        """按最长标签/别名匹配职业模板。"""
        content = str(text or "")
        if not content:
            return None
        with db_session() as session:
            self._ensure_builtins(session)
            templates = self.repo.list_character_templates(session)
            best: tuple[int, dict[str, Any]] | None = None
            for item in templates:
                data = self._to_dict(item)
                candidates = [data["key"], data["label"], *data["aliases"]]
                for candidate in candidates:
                    token = str(candidate or "").strip()
                    if token and token in content:
                        score = len(token)
                        if best is None or score > best[0]:
                            best = (score, data)
            return best[1] if best else None

    def save_template(
        self,
        *,
        key: str,
        label: str,
        aliases: list[str] | None = None,
        belief: str = "",
        secret_line: str = "",
        description: str = "",
        source: str = "custom",
    ) -> dict[str, Any]:
        key = str(key or "").strip()
        label = str(label or "").strip()
        if not key or not label:
            raise ValueError("模板 key 和 label 不能为空")
        with db_session() as session:
            template = self.repo.upsert_character_template(
                session,
                key=key,
                label=label,
                aliases=list(aliases or []),
                belief=str(belief or ""),
                secret_line=str(secret_line or ""),
                description=str(description or ""),
                source=source,
            )
            return self._to_dict(template)

    def _ensure_builtins(self, session) -> None:
        for item in BUILTIN_TEMPLATES:
            if self.repo.get_character_template(session, item["key"]) is None:
                self.repo.upsert_character_template(
                    session,
                    key=item["key"],
                    label=item["label"],
                    aliases=list(item["aliases"]),
                    belief=item["belief"],
                    secret_line=item["secret_line"],
                    description=item["description"],
                    source="builtin",
                )

    @staticmethod
    def _to_dict(template) -> dict[str, Any]:
        return {
            "key": template.key,
            "label": template.label,
            "aliases": list(template.aliases_json or []),
            "belief": template.belief,
            "secret_line": template.secret_line,
            "description": template.description,
            "source": template.source,
            "status": template.status,
        }
