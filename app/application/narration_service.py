"""对局主持 Agent 的叙事后处理服务（Stage 3 拆分）。

负责：失败/线索泄露禁用词、已知线索保护、已知短语归一、叙事收尾提示拆分、
正文长度裁剪与动作相似度判断。规则/LLM 本身仍由 GameService 编排。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from app.application.narration_guard import NarrationGuard
from app.config import settings
from app.domain.narration_pacing import cap_narration, cap_text

_HINT_OPTION_MARKERS = (
    "你可以",
    "你还可以",
    "你也可以",
    "你是要",
    "你要",
    "你打算",
    "你准备",
    "你下一步",
)
_HINT_SOFT_MARKERS = ("建议你", "不妨", "最好先", "你可以考虑")
_ACTION_FILLERS = (
    "再一次",
    "重新",
    "再次",
    "继续",
    "尝试",
    "试试",
    "一下",
    "一次",
    "然后",
    "接着",
    "还是",
    "想要",
    "我想",
    "我要",
    "我",
    "你",
    "再",
    "又",
    "去",
    "来",
    "把",
    "向",
    "对",
    "用",
)


class NarrationService:
    def __init__(self, narration_guard: NarrationGuard | None = None) -> None:
        self.narration_guard = narration_guard or NarrationGuard()

    @staticmethod
    def withheld_reveal_terms(
        run_sheet: dict,
        state: dict,
        check_state: str | None,
        actor_sheet: dict | None = None,
    ) -> list[str]:
        """失败/大失败时禁止叙事泄露本轮未获得线索的关键词或关键名字。"""
        if check_state not in {"failure", "critical_failure"}:
            return []
        node_id = str((state or {}).get("current_node_id") or "")
        known = set((state or {}).get("clues") or [])
        terms: list[str] = []
        for clue in (run_sheet or {}).get("clues") or []:
            if not isinstance(clue, dict):
                continue
            if str(clue.get("id") or "") in known:
                continue
            if node_id and str(clue.get("node_id") or "") != node_id:
                continue
            for term in clue.get("reveal_terms") or []:
                text = str(term or "").strip()
                if text:
                    terms.append(text)
        if check_state == "critical_failure":
            sheet = actor_sheet or {}
            for key in ("important_person", "precious_item", "meaningful_place"):
                value = str(sheet.get(key) or "").strip()
                if not value:
                    continue
                terms.append(value)
                if "·" in value:
                    terms.append(value.split("·", 1)[0].strip())
        return sorted({item for item in terms if item}, key=len, reverse=True)

    @classmethod
    def blocked_term_replacements(
        cls,
        run_sheet: dict,
        state: dict,
        check_state: str | None,
        actor_sheet: dict | None = None,
    ) -> dict[str, str]:
        """把禁用词映射为不破坏语法的替换文本：人名用“某人”，线索内容用省略号。"""
        terms = cls.withheld_reveal_terms(
            run_sheet, state, check_state, actor_sheet
        )
        if not terms:
            return {}
        name_terms: set[str] = set()
        for npc in (run_sheet or {}).get("npcs") or []:
            if not isinstance(npc, dict):
                continue
            name = str(npc.get("name") or "").strip()
            if name:
                name_terms.add(name)
                if "·" in name:
                    name_terms.add(name.split("·", 1)[0].strip())
        sheet = actor_sheet or {}
        for key in ("name", "important_person", "precious_item", "meaningful_place"):
            value = str(sheet.get(key) or "").strip()
            if value:
                name_terms.add(value)
                if "·" in value:
                    name_terms.add(value.split("·", 1)[0].strip())
        replacements: dict[str, str] = {}
        for term in terms:
            is_name = term in name_terms or any(
                term == name or term in name for name in name_terms if name
            )
            replacements[term] = "某人" if is_name else "一段听不清的话"
        return replacements

    @staticmethod
    def known_clue_denial_issue(
        text: str,
        run_sheet: dict,
        state: dict,
    ) -> dict[str, Any] | None:
        """失败叙事不得否定本轮已经发现的线索事实。"""
        node_id = str((state or {}).get("current_node_id") or "")
        known = set((state or {}).get("clues") or [])
        node_clues = [
            clue
            for clue in (run_sheet or {}).get("clues") or []
            if str(clue.get("id") or "") in known
            and (not node_id or str(clue.get("node_id") or "") == node_id)
        ]
        if not node_clues:
            return None
        denial_phrases = (
            "辨不清",
            "听不清",
            "看不真切",
            "看不清",
            "没听清",
            "不知道",
            "认不清",
        )
        content = str(text or "")
        if not any(phrase in content for phrase in denial_phrases):
            return None
        return {
            "code": "state.known_clue_denied",
            "severity": "warning",
            "detail": (
                "本轮检定失败只能表示没有获得新信息或付出代价，"
                "不得否定已经发现的线索或写成看不出/听不清已知内容"
            ),
        }

    @staticmethod
    def bigram_set(text: str) -> set[str]:
        chars = [ch for ch in str(text or "") if ch.isalnum()]
        return {
            "".join(chars[index : index + 2])
            for index in range(max(0, len(chars) - 1))
        }

    @classmethod
    def undiscovered_clue_leak_terms(
        cls, text: str, run_sheet: dict, state: dict
    ) -> tuple[list[str], list[str]]:
        """检测叙事是否提前写出尚未发放线索的正文或全部关键引语。"""
        content = str(text or "")
        if not content:
            return [], []
        known = set((state or {}).get("clues") or [])
        content_grams = cls.bigram_set(content)
        terms: list[str] = []
        clue_ids: list[str] = []
        for clue in (run_sheet or {}).get("clues") or []:
            if not isinstance(clue, dict):
                continue
            clue_id = str(clue.get("id") or "")
            if not clue_id or clue_id in known:
                continue
            clue_text = str(clue.get("text") or "").strip()
            if len(clue_text) < 8:
                continue
            clue_grams = cls.bigram_set(clue_text)
            recall = (
                len(clue_grams & content_grams) / len(clue_grams)
                if clue_grams
                else 0.0
            )
            reveal_terms = [
                str(item).strip()
                for item in (clue.get("reveal_terms") or [])
                if str(item).strip()
            ]
            present = [item for item in reveal_terms if item in content]
            all_terms = len(reveal_terms) >= 2 and len(present) == len(reveal_terms)
            if recall >= 0.4 or all_terms:
                clue_ids.append(clue_id)
                terms.extend(item for item in present if len(item) >= 2)
        return sorted(set(terms), key=len, reverse=True), clue_ids

    @staticmethod
    def clue_leak_issue(clue_ids: list[str]) -> dict[str, Any]:
        return {
            "code": "state.undiscovered_clue_leak",
            "severity": "warning",
            "detail": (
                "叙事出现尚未发放线索的内容（"
                + "、".join(clue_ids[:4])
                + "）；应先通过检定/来源校验发放线索，叙事不得提前兑现"
            ),
        }

    @staticmethod
    def redact_undiscovered_clue_terms(
        text: str,
        terms: list[str],
        run_sheet: dict,
        actor_sheet: dict | None = None,
    ) -> str:
        if not terms:
            return text
        name_terms: set[str] = set()
        for npc in (run_sheet or {}).get("npcs") or []:
            if not isinstance(npc, dict):
                continue
            name = str(npc.get("name") or "").strip()
            if name:
                name_terms.add(name)
                if "·" in name:
                    name_terms.add(name.split("·", 1)[0].strip())
        sheet = actor_sheet or {}
        for key in ("name", "important_person", "precious_item", "meaningful_place"):
            value = str(sheet.get(key) or "").strip()
            if value:
                name_terms.add(value)
                if "·" in value:
                    name_terms.add(value.split("·", 1)[0].strip())
        result = str(text or "")
        for term in sorted(set(terms), key=len, reverse=True):
            is_name = term in name_terms or any(
                name and (term == name or term in name) for name in name_terms
            )
            result = result.replace(term, "某人" if is_name else "某个细节")
        return result

    @staticmethod
    def normalize_known_phrases(text: str, run_sheet: dict) -> str:
        """按模组 phrase_aliases 统一已知线索的关键引语，避免同义改写漂移。"""
        result = str(text or "")
        for rule in (run_sheet or {}).get("phrase_aliases") or []:
            if not isinstance(rule, dict):
                continue
            canonical = str(rule.get("canonical") or "").strip()
            if not canonical:
                continue
            for alias in rule.get("aliases") or []:
                alias_text = str(alias or "").strip()
                if alias_text:
                    result = result.replace(alias_text, canonical)
        return result

    def postprocess_narration(
        self,
        raw_text: str,
        *,
        run_sheet: dict,
        secret_line: str,
        ending_meta: dict | None,
        scene_pressure: str | None,
        blocked_terms: list[str] | dict[str, str] | None = None,
    ) -> tuple[str, str | None, list[str]]:
        guard = self.narration_guard.inspect(
            raw_text,
            run_sheet,
            private_terms=[secret_line],
            # 结局阶段完全不做失败线索脱敏，避免任何占位符破坏结局文本。
            blocked_terms=None if ending_meta else blocked_terms,
        )
        guard_issues = list(guard.issues)
        normalized_text = self.normalize_known_phrases(guard.text, run_sheet)
        trailing_hint: str | None = None
        if ending_meta:
            text = normalized_text.strip() or "……"
            if settings.narration_pressure_cap_enabled:
                text = cap_text(text, settings.narration_ending_max_chars)
        else:
            text, trailing_hint = self.split_trailing_hint(
                normalized_text.strip() or "……"
            )
            if settings.narration_pressure_cap_enabled:
                text = cap_narration(
                    text,
                    scene_pressure,
                    caps={
                        "high": settings.narration_high_max_chars,
                        "normal": settings.narration_normal_max_chars,
                        "low": settings.narration_low_max_chars,
                    },
                )
        return text, trailing_hint, guard_issues

    @staticmethod
    def is_hint_sentence(sentence: str) -> bool:
        text = sentence.strip()
        if not text or len(text) > 180:
            return False
        if any(marker in text for marker in _HINT_SOFT_MARKERS):
            return True
        if not any(marker in text for marker in _HINT_OPTION_MARKERS):
            return False
        # 只有带选择/下一步结构的句子才算引导，避免误删普通叙述。
        return any(
            marker in text for marker in ("也可以", "或者", "还是", "建议", "最好")
        )

    @classmethod
    def split_trailing_hint(cls, text: str) -> tuple[str, str | None]:
        """把叙事末尾明显的下一步建议拆出来，正文不再包含它。"""
        cleaned = (text or "").strip()
        if not cleaned:
            return text, None
        paragraphs = cleaned.split("\n\n")
        last = paragraphs[-1].strip()
        sentences = re.findall(r"[^。！？\n]+[。！？]?", last)
        trailing: list[str] = []
        while sentences:
            sentence = sentences[-1].strip()
            if not sentence:
                sentences.pop()
                continue
            if not cls.is_hint_sentence(sentence):
                break
            trailing.insert(0, sentences.pop())
        if not trailing:
            return text, None
        hint = "".join(trailing).strip()
        remaining = "".join(sentences).strip()
        if remaining:
            paragraphs[-1] = remaining
        else:
            paragraphs = paragraphs[:-1]
        narration = "\n\n".join(paragraphs).strip()
        if not narration:
            return text, None
        return narration, hint

    @staticmethod
    def normalize_action(text: str) -> str:
        cleaned = re.sub(r"[^\w一-鿿]+", "", text.lower())
        for filler in _ACTION_FILLERS:
            cleaned = cleaned.replace(filler, "")
        return cleaned

    @classmethod
    def actions_similar(cls, first: str, second: str) -> bool:
        left = cls.normalize_action(first)
        right = cls.normalize_action(second)
        if len(left) < 2 or len(right) < 2:
            return False
        if left == right:
            return True
        if left in right or right in left:
            shorter = min(len(left), len(right))
            longer = max(len(left), len(right))
            if longer and shorter / longer >= 0.55:
                return True
        if SequenceMatcher(None, left, right).ratio() >= 0.72:
            return True
        left_grams = {left[index : index + 2] for index in range(len(left) - 1)}
        right_grams = {right[index : index + 2] for index in range(len(right) - 1)}
        if not left_grams or not right_grams:
            return False
        overlap = len(left_grams & right_grams) / len(left_grams | right_grams)
        return overlap >= 0.66
