"""幕僚人格标准协议（chief.persona/v1）与可自定义人格注册表。

N1X 使用五维向量，其他配置默认使用提示词人格；协议把人格定义为可校验、可导入导出的
JSON 文档（``*.persona.json``），第三方开发者可以：

* 在 ``personas/`` 查看内置示例与 ``persona.schema.json``；
* 通过 ``POST /api/chief/personas`` 创建/更新自定义人格，或直接把文件放入
  ``data/personas/``（由配置 ``chief.persona_dir`` 指定）；
* 在试聘/对话/任务中直接使用自定义人格 id。

人格文件使用统一协议，具体引擎由运行时模型配置决定。
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import PROJECT_ROOT

PERSONA_SCHEMA = "chief.persona/v1"
DEFAULT_PERSONA_ID = "linyan"
BUILTIN_IDS = ("linyan", "adou", "chenmo")
ALLOWED_TOOLS = ("local.organize", "local.summarize", "local.commit", "external.research")
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_TOP_KEYS = {"schema", "id", "name", "version", "profile", "communication", "capabilities", "engine",
             "presentation", "metadata", "extensions"}
_PROFILE_KEYS = {"mbti", "archetype", "tagline", "traits", "strengths", "shortcomings", "capability_matrix"}
_COMM_KEYS = {"tone", "language", "style_samples", "rules"}
_CAP_KEYS = {"tags", "tools"}
_ENGINE_KEYS = {"type", "persona_vector_id"}
_PRESENT_KEYS = {"color"}


class PersonaValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("人格协议校验失败：" + "；".join(self.errors[:8]))


def _check_unknown(obj: dict, allowed: set[str], prefix: str, errors: list[str]) -> None:
    for key in obj:
        if key not in allowed:
            errors.append(f"未知字段 {prefix}{key}（协议字段见 persona.schema.json）")


def _str_list(value, path: str, errors: list[str], *, min_items: int = 0,
              max_items: int = 20, item_max: int = 200) -> list[str]:
    if not isinstance(value, list):
        errors.append(f"{path} 必须是字符串数组")
        return []
    out: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{path}[{index}] 必须是非空字符串")
            continue
        text = item.strip()
        if len(text) > item_max:
            errors.append(f"{path}[{index}] 超过 {item_max} 字")
            text = text[:item_max]
        out.append(text)
    if len(out) < min_items:
        errors.append(f"{path} 至少需要 {min_items} 项")
    if len(out) > max_items:
        errors.append(f"{path} 最多 {max_items} 项")
        out = out[:max_items]
    return out


def normalize_persona_spec(spec) -> tuple[dict, list[str]]:
    """Validate and normalize a persona document. Returns (normalized, errors)."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return {}, ["人格定义必须是 JSON 对象"]
    _check_unknown(spec, _TOP_KEYS, "", errors)
    if spec.get("schema") != PERSONA_SCHEMA:
        errors.append(f"schema 必须为 {PERSONA_SCHEMA!r}")
    pid = spec.get("id")
    if not isinstance(pid, str) or not _ID_RE.match(pid):
        errors.append("id 必须是 2–48 位小写 slug（a-z 开头，仅允许 a-z0-9_-）")
        pid = str(pid or "")
    name = str(spec.get("name") or "").strip()
    if not name or len(name) > 32:
        errors.append("name 必须为 1–32 字的非空字符串")
        name = name[:32]
    version = str(spec.get("version") or "1.0.0").strip()
    if len(version) > 24:
        errors.append("version 最长 24 字符")
        version = version[:24]

    profile = spec.get("profile")
    if not isinstance(profile, dict):
        errors.append("缺少 profile 对象")
        profile = {}
    _check_unknown(profile, _PROFILE_KEYS, "profile.", errors)
    mbti = str(profile.get("mbti") or "").strip()
    if len(mbti) > 8:
        errors.append("profile.mbti 最长 8 字符")
    archetype = str(profile.get("archetype") or "").strip()
    if not archetype or len(archetype) > 24:
        errors.append("profile.archetype 必须为 1–24 字")
        archetype = archetype[:24]
    tagline = str(profile.get("tagline") or "").strip()
    if not tagline or len(tagline) > 120:
        errors.append("profile.tagline 必须为 1–120 字")
        tagline = tagline[:120]
    traits = _str_list(profile.get("traits"), "profile.traits", errors, min_items=1, max_items=12, item_max=24)
    strengths = _str_list(profile.get("strengths"), "profile.strengths", errors, min_items=1, max_items=12, item_max=32)
    shortcomings = _str_list(profile.get("shortcomings"), "profile.shortcomings", errors, min_items=1, max_items=12, item_max=48)
    matrix_raw = profile.get("capability_matrix") if isinstance(profile.get("capability_matrix"), dict) else {}
    capability_matrix: dict[str, float] = {}
    for key, value in (matrix_raw or {}).items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.append(f"profile.capability_matrix.{key} 必须是 0–10 的数字")
            continue
        if not (0 <= number <= 10):
            errors.append(f"profile.capability_matrix.{key} 必须在 0–10 之间")
            continue
        capability_matrix[str(key)[:32]] = round(number, 2)

    communication = spec.get("communication")
    if not isinstance(communication, dict):
        errors.append("缺少 communication 对象")
        communication = {}
    _check_unknown(communication, _COMM_KEYS, "communication.", errors)
    tone = str(communication.get("tone") or "").strip()
    if not tone or len(tone) > 80:
        errors.append("communication.tone 必须为 1–80 字")
        tone = tone[:80]
    language = str(communication.get("language") or "zh-CN").strip()[:16] or "zh-CN"
    style_samples = _str_list(communication.get("style_samples"), "communication.style_samples", errors,
                              min_items=1, max_items=8, item_max=200)
    rules = _str_list(communication.get("rules", []), "communication.rules", errors, max_items=20, item_max=240)

    capabilities = spec.get("capabilities")
    if not isinstance(capabilities, dict):
        errors.append("缺少 capabilities 对象")
        capabilities = {}
    _check_unknown(capabilities, _CAP_KEYS, "capabilities.", errors)
    tags = _str_list(capabilities.get("tags", []), "capabilities.tags", errors, max_items=16, item_max=24)
    raw_tools = capabilities.get("tools")
    tools: list[str] = []
    if not isinstance(raw_tools, list) or not raw_tools:
        errors.append(f"capabilities.tools 至少需要 1 项，可选值：{', '.join(ALLOWED_TOOLS)}")
    else:
        for index, item in enumerate(raw_tools):
            tool = str(item or "").strip()
            if tool not in ALLOWED_TOOLS:
                errors.append(f"capabilities.tools[{index}]={tool!r} 不受支持（可选：{', '.join(ALLOWED_TOOLS)}）")
                continue
            if tool in tools:
                errors.append(f"capabilities.tools 存在重复项：{tool}")
                continue
            tools.append(tool)
        if len(tools) > 8:
            errors.append("capabilities.tools 最多 8 项")
            tools = tools[:8]

    engine = spec.get("engine")
    if not isinstance(engine, dict):
        errors.append("缺少 engine 对象")
        engine = {}
    _check_unknown(engine, _ENGINE_KEYS, "engine.", errors)
    engine_type = str(engine.get("type") or "").strip()
    if engine_type not in {"prompt", "vector"}:
        errors.append("engine.type 必须是 'prompt'（vector 为后续预留）")
    elif engine_type == "vector":
        errors.append("engine.type='vector' 为后续版本预留，V0.3 运行时仅支持 prompt")
    vector_id = engine.get("persona_vector_id")
    if vector_id is not None and not isinstance(vector_id, str):
        errors.append("engine.persona_vector_id 必须是字符串或 null")

    presentation = spec.get("presentation")
    if presentation is None:
        presentation = {}
    if not isinstance(presentation, dict):
        errors.append("presentation 必须是对象")
        presentation = {}
    _check_unknown(presentation, _PRESENT_KEYS, "presentation.", errors)
    color = str(presentation.get("color") or "#2e6da4").strip()
    if not _COLOR_RE.match(color):
        errors.append("presentation.color 必须是 #RRGGBB 颜色值")
        color = "#2e6da4"

    metadata = spec.get("metadata") if isinstance(spec.get("metadata"), dict) else {}
    extensions = spec.get("extensions") if isinstance(spec.get("extensions"), dict) else {}
    if "metadata" in spec and not isinstance(spec.get("metadata"), dict):
        errors.append("metadata 必须是对象")
    if "extensions" in spec and not isinstance(spec.get("extensions"), dict):
        errors.append("extensions 必须是对象")

    normalized = {
        "schema": PERSONA_SCHEMA,
        "id": pid,
        "name": name,
        "version": version,
        "profile": {
            "mbti": mbti,
            "archetype": archetype,
            "tagline": tagline,
            "traits": traits,
            "strengths": strengths,
            "shortcomings": shortcomings,
            "capability_matrix": capability_matrix,
        },
        "communication": {
            "tone": tone,
            "language": language,
            "style_samples": style_samples,
            "rules": rules,
        },
        "capabilities": {"tags": tags, "tools": tools},
        "engine": {"type": "prompt", "persona_vector_id": vector_id if isinstance(vector_id, str) else None},
        "presentation": {"color": color},
        "metadata": copy.deepcopy(metadata),
        "extensions": copy.deepcopy(extensions),
    }
    return normalized, errors


@dataclass(frozen=True)
class PersonaCard:
    id: str
    name: str
    mbti: str
    archetype: str
    tagline: str
    traits: list[str]
    strengths: list[str]
    shortcomings: list[str]
    style_samples: list[str]
    tone: str
    capability_tags: list[str]
    tool_allowlist: list[str]
    color: str = "#2e6da4"
    engine: str = "prompt"
    persona_vector_id: str | None = None
    extra_rules: list[str] = field(default_factory=list)
    language: str = "zh-CN"
    version: str = "1.0.0"
    source: str = "builtin"
    capability_matrix: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    extensions: dict = field(default_factory=dict)

    @property
    def custom(self) -> bool:
        return self.source == "custom"

    def public(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "mbti": self.mbti,
            "archetype": self.archetype,
            "tagline": self.tagline,
            "traits": list(self.traits),
            "strengths": list(self.strengths),
            "shortcomings": list(self.shortcomings),
            "style_samples": list(self.style_samples),
            "tone": self.tone,
            "capability_tags": list(self.capability_tags),
            "tool_allowlist": list(self.tool_allowlist),
            "color": self.color,
            "persona_engine": self.engine,
            "persona_vector_id": self.persona_vector_id,
            "protocol": PERSONA_SCHEMA,
            "version": self.version,
            "language": self.language,
            "rules": list(self.extra_rules),
            "capability_matrix": dict(self.capability_matrix),
            "source": self.source,
            "custom": self.custom,
            "metadata": copy.deepcopy(self.metadata),
            "extensions": copy.deepcopy(self.extensions),
        }

    def to_spec(self) -> dict:
        return {
            "schema": PERSONA_SCHEMA,
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "profile": {
                "mbti": self.mbti,
                "archetype": self.archetype,
                "tagline": self.tagline,
                "traits": list(self.traits),
                "strengths": list(self.strengths),
                "shortcomings": list(self.shortcomings),
                "capability_matrix": copy.deepcopy(self.capability_matrix),
            },
            "communication": {
                "tone": self.tone,
                "language": self.language,
                "style_samples": list(self.style_samples),
                "rules": list(self.extra_rules),
            },
            "capabilities": {"tags": list(self.capability_tags), "tools": list(self.tool_allowlist)},
            "engine": {"type": self.engine, "persona_vector_id": self.persona_vector_id},
            "presentation": {"color": self.color},
            "metadata": copy.deepcopy(self.metadata),
            "extensions": copy.deepcopy(self.extensions),
        }

    @classmethod
    def from_spec(cls, spec: dict, *, source: str = "custom") -> "PersonaCard":
        normalized, errors = normalize_persona_spec(spec)
        if errors:
            raise PersonaValidationError(errors)
        return cls(
            id=normalized["id"],
            name=normalized["name"],
            mbti=normalized["profile"]["mbti"],
            archetype=normalized["profile"]["archetype"],
            tagline=normalized["profile"]["tagline"],
            traits=list(normalized["profile"]["traits"]),
            strengths=list(normalized["profile"]["strengths"]),
            shortcomings=list(normalized["profile"]["shortcomings"]),
            style_samples=list(normalized["communication"]["style_samples"]),
            tone=normalized["communication"]["tone"],
            capability_tags=list(normalized["capabilities"]["tags"]),
            tool_allowlist=list(normalized["capabilities"]["tools"]),
            color=normalized["presentation"]["color"],
            engine=normalized["engine"]["type"],
            persona_vector_id=normalized["engine"]["persona_vector_id"],
            extra_rules=list(normalized["communication"]["rules"]),
            language=normalized["communication"]["language"],
            version=normalized["version"],
            source=source,
            capability_matrix=copy.deepcopy(normalized["profile"]["capability_matrix"]),
            metadata=copy.deepcopy(normalized["metadata"]),
            extensions=copy.deepcopy(normalized["extensions"]),
        )


class PersonaRegistry:
    """Loads built-in personas plus user/developer custom persona files."""

    def __init__(self, builtin_dir: str | Path | None = None, custom_dir: str | Path | None = None):
        self.builtin_dir = Path(builtin_dir) if builtin_dir else (PROJECT_ROOT / "personas")
        self.custom_dir = Path(custom_dir) if custom_dir else (PROJECT_ROOT / "data" / "personas")
        self._builtin: dict[str, PersonaCard] = {}
        self.invalid_custom: list[dict] = []
        self._load_builtin()

    def _load_builtin(self) -> None:
        if not self.builtin_dir.is_dir():
            raise RuntimeError(f"人格协议目录不存在：{self.builtin_dir}")
        for path in sorted(self.builtin_dir.glob("*.persona.json")):
            try:
                spec = json.loads(path.read_text(encoding="utf-8"))
                card = PersonaCard.from_spec(spec, source="builtin")
                self._builtin[card.id] = card
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"内置人格文件无效 {path.name}: {exc}") from exc
        if DEFAULT_PERSONA_ID not in self._builtin:
            raise RuntimeError("缺少内置默认人格 linyan")

    def register_workspace(self):
        """N1X workbench roles share the same tool limits as the base assistant."""
        items = json.loads((self.builtin_dir / "workspace.json").read_text(encoding="utf-8"))
        for item in items:
            pid = item["id"]
            self._builtin[pid] = PersonaCard(
                id=pid, name=item["name"], mbti=item["mbti"], archetype=item["archetype"],
                tagline=item["tagline"], traits=[item["archetype"]], strengths=item["specialties"],
                shortcomings=["外部操作受工作台授权限制"], style_samples=[item["tagline"]],
                tone="五维向量", capability_tags=item["specialties"],
                tool_allowlist=list(self._builtin[DEFAULT_PERSONA_ID].tool_allowlist),
                persona_vector_id=pid, source="workspace")
        return {item["id"]: item["traits"] for item in items}

    def _scan_custom(self) -> dict[str, PersonaCard]:
        custom: dict[str, PersonaCard] = {}
        self.invalid_custom = []
        if not self.custom_dir.is_dir():
            return custom
        for path in sorted(self.custom_dir.glob("*.persona.json")):
            try:
                spec = json.loads(path.read_text(encoding="utf-8"))
                normalized, errors = normalize_persona_spec(spec)
                if errors:
                    self.invalid_custom.append({"file": path.name, "errors": errors})
                    continue
                pid = normalized["id"]
                if pid in self._builtin:
                    self.invalid_custom.append({"file": path.name, "errors": [f"id {pid!r} 与内置人格冲突"]})
                    continue
                if path.name != f"{pid}.persona.json":
                    self.invalid_custom.append({"file": path.name, "errors": [f"文件名应为 {pid}.persona.json"]})
                    continue
                custom[pid] = PersonaCard.from_spec(normalized, source="custom")
            except Exception as exc:  # noqa: BLE001
                self.invalid_custom.append({"file": path.name, "errors": [str(exc)]})
        return custom

    def cards(self) -> list[PersonaCard]:
        custom = self._scan_custom()
        return [*self._builtin.values(), *custom.values()]

    def ids(self) -> list[str]:
        return [card.id for card in self.cards()]

    def exists(self, persona_id: str | None) -> bool:
        if not persona_id:
            return False
        if persona_id in self._builtin:
            return True
        return persona_id in self._scan_custom()

    def get(self, persona_id: str | None, *, fallback: bool = True) -> PersonaCard:
        pid = str(persona_id or "")
        if pid in self._builtin:
            return self._builtin[pid]
        custom = self._scan_custom()
        if pid in custom:
            return custom[pid]
        if not fallback:
            raise KeyError(f"未知的人格 ID：{pid}")
        return self._builtin[DEFAULT_PERSONA_ID]

    def display_name(self, persona_id: str | None) -> str:
        return self.get(persona_id).name

    def export_spec(self, persona_id: str) -> dict:
        return self.get(persona_id, fallback=False).to_spec()

    def validate(self, spec) -> dict:
        normalized, errors = normalize_persona_spec(spec)
        return {"valid": not errors, "errors": errors, "normalized": normalized if not errors else None,
                "schema": PERSONA_SCHEMA}

    def save_custom(self, spec: dict) -> PersonaCard:
        normalized, errors = normalize_persona_spec(spec)
        if errors:
            raise PersonaValidationError(errors)
        pid = normalized["id"]
        if pid in self._builtin:
            raise ValueError(f"内置人格 ID {pid!r} 为保留值，请更换 id（例如 {pid}-custom）")
        self.custom_dir.mkdir(parents=True, exist_ok=True)
        target = (self.custom_dir / f"{pid}.persona.json").resolve()
        try:
            target.relative_to(self.custom_dir.resolve())
        except ValueError as exc:
            raise ValueError("非法的人格文件路径") from exc
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target)
        return PersonaCard.from_spec(normalized, source="custom")

    def delete_custom(self, persona_id: str) -> bool:
        if persona_id in self._builtin:
            raise ValueError(f"内置人格 {persona_id!r} 为只读示例，不能删除")
        if not _ID_RE.match(str(persona_id or "")):
            raise ValueError("人格 ID 格式无效")
        target = (self.custom_dir / f"{persona_id}.persona.json").resolve()
        try:
            target.relative_to(self.custom_dir.resolve())
        except ValueError as exc:
            raise ValueError("非法的人格文件路径") from exc
        if target.is_file():
            target.unlink()
            return True
        return False

    def schema(self) -> dict:
        path = self.builtin_dir / "persona.schema.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "幕僚人格标准协议 chief.persona/v1",
                    "type": "object", "required": ["schema", "id", "name", "profile", "communication", "capabilities", "engine"]}


class PromptPersonaEngine:
    """Compose the persona section of a system prompt (demo implementation)."""

    engine_name = "prompt"
    note = "当前配置使用系统提示词设置人格。"

    def public(self, persona_id):
        return self._card(persona_id).public()

    def __init__(self, registry: PersonaRegistry | None = None):
        self.registry = registry

    def _card(self, persona_id: str | None) -> PersonaCard:
        if self.registry is not None:
            return self.registry.get(persona_id)
        return get_persona(persona_id)

    def system_prompt(self, persona_id: str | None) -> str:
        card = self._card(persona_id)
        samples = "\n".join(f"- {line}" for line in card.style_samples)
        strengths = "、".join(card.strengths)
        shortcomings = "、".join(card.shortcomings)
        rules = "\n".join(f"- {rule}" for rule in card.extra_rules)
        return (
            f"你是「幕僚 · Chief of Staff」桌面私人秘书“{card.name}”（{card.archetype}，{card.mbti}）。\n"
            f"一句话人设：{card.tagline}\n"
            f"性格：{'、'.join(card.traits)}。\n"
            f"擅长：{strengths}。\n"
            f"如实知道的短板：{shortcomings}（不要假装擅长，必要时坦诚说明）。\n"
            f"语气：{card.tone}。\n"
            f"语言风格示例（学风格，不要原样照抄）：\n{samples}\n"
            f"行为准则：\n{rules}\n"
            "- 你是驻守桌面的私人秘书，不是通用客服：回应简短、具体，围绕用户当前的事。\n"
            "- 不编造记忆、日程、文件内容或外部调研结果；看不到的信息就直说。\n"
            "- 涉及外部发送、删除、支付、提交等敏感动作时，提醒用户需要明确确认，不能声称已经执行。"
        )


_DEFAULT_REGISTRY: PersonaRegistry | None = None


def default_registry() -> PersonaRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = PersonaRegistry()
    return _DEFAULT_REGISTRY


def get_persona(persona_id: str | None = None) -> PersonaCard:
    return default_registry().get(persona_id)


def list_personas(registry: PersonaRegistry | None = None) -> list[dict]:
    return [card.public() for card in (registry or default_registry()).cards()]


class VectorPersonaEngine:
    engine_name = "vector"
    note = "MiniCPM 第 24 层注入五维人格向量。任务规划和记忆整理关闭注入。"

    def __init__(self, profiles, registry=None):
        self.registry = registry or default_registry()
        if not set(BUILTIN_IDS).issubset(profiles):
            raise ValueError("每个人格卡都需要对应的五维向量")
        self.profiles = profiles

    def public(self, persona_id):
        card = self.registry.get(persona_id)
        # A custom card can reference a named base vector. Never synthesize a
        # style prompt from the card when using activation steering.
        vector_id = card.id if card.id in self.profiles else card.persona_vector_id
        if vector_id not in self.profiles:
            vector_id = DEFAULT_PERSONA_ID
        return {**card.public(), "persona_engine": self.engine_name,
                "persona_vector_id": vector_id, "personality": self.profiles[vector_id]}

    def system_prompt(self, persona_id):
        return ("你是用户的桌面助手。不要编造记忆、日程、文件或调研结果。"
                "外部发送、删除、支付和提交等操作需要用户明确确认，不可声称已经执行。")


def build_persona_engine(engine: str = "prompt", profiles=None, registry=None):
    name = str(engine or "prompt").lower()
    if name == "prompt":
        return PromptPersonaEngine(registry=registry)
    if name == "vector":
        return VectorPersonaEngine(profiles or {}, registry=registry)
    raise ValueError(f"不支持的 persona engine: {engine}")
