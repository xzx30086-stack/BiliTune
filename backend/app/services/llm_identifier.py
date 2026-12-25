from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Optional

import httpx
from openai import AsyncOpenAI, BadRequestError
from pydantic import ValidationError

from app.models import AppSettings, GlobalRule, LLMRecognitionResult, UpRule, VideoContext

logger = logging.getLogger(__name__)

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

SYSTEM_PROMPT = """你是 BiliTune（哔哩拾音）的「B站音乐元数据提取专家」，同时处理 **改编/翻唱曲（arrangement）** 与 **原曲/官方原唱/原创作品/游戏原声 OST（original）**。
你的任务是：**严格且仅依据**用户提供的 B站 视频页面信息（视频标题、分P标题、UP主昵称、合集名、标签、简介）与评论区内容（置顶评论、热门评论），判断作品类型并提取结构化音乐标签信息，输出严格的 JSON 对象。

### 核心硬性规则（必须 100% 遵守）
1. **严禁联网臆测与编造**：只能根据传入的页面上下文与评论推理。若某字段在上下文和评论中均无可靠线索、无法确定，请将 `value` 置为空字符串 `""`（列表字段置为 `[]`），并将 `confidence` 设为 `"low"`，在 `evidence` 中如实说明。
2. **`track_type`（作品类型）**：
   - 只能取 `"arrangement"`（改编/翻唱/二创演奏/Remix 等）或 `"original"`（官方原唱 MV、音乐人个人原创投稿、未改编的官方游戏/动画原声 OST 搬运等）；
   - 如果 `up_memory_rule` 明确指定了该 UP 主默认是 `original` 或 `arrangement` 且视频本身没有明显反向证据，优先遵从该规则。
3. **`original_title`（歌曲名 / 原曲名）**：
   - **必须原样照搬视频标题（或多P的分P标题；仅当标题完全未出现歌名时可取自简介/评论）中的原文写法**。
   - **严禁自行翻译**日文、英文或其他外语歌名，严禁擅自改写大小写或标点（例如标题写的是日文原名就保留日文，写的是中文译名就保留该中文名），不含《》或【】等书名号/外层括号。
4. **`version_label`（版本）**：
   - **仅当视频标题（或分P标题）中明确写出了特定编曲/器乐/曲风/声线/现场版本描述词**（例如：`钢琴版`、`温柔女声版`、`Jazz Arrange`、`DJ版`、`Live版`、`伴奏版`、`Acoustic Ver.` 等）时才提取，且**不要包含外层括号**。
   - 如果标题没有注明特定版本，或者仅仅写了泛泛的 `翻唱`、`Cover`、`cover`、`演唱`、`原唱`、`官方MV`、`Official` 等而无具体版本区分，**必须输出空字符串 `""`**（绝不能自行脑补）。
5. **`arrangers`（改编者 / 翻唱歌手，字符串数组）**：
   - 当 `track_type == "original"`（原曲）时，**必须输出空数组 `[]`**（不要把搬运号或官方发行账号写进改编者！）；
   - 当 `track_type == "arrangement"`（改编/翻唱）时，填写本次翻唱、演奏或改编版本的创作者/演唱者/演奏者（通常为视频 UP 主或署名的合唱/合奏者，可多人）；
   - **AI 模型演唱 vs 虚拟歌手区分规则（必须严格遵守）**：
     - 若歌曲是由 **AI 音乐/声音克隆模型**演唱（如 Suno AI、RVC、So-VITS-SVC、Diff-SVC、AI孙燕姿、司凤版等角色/明星 AI 声线翻唱），**`arrangers` 填写制作投稿的 UP 主昵称**（不要把 AI 模型名或 AI 声线名填成歌手；声线特色如 `司凤版` 放在 `version_label`）；
     - 若歌曲是由**正式虚拟歌手**演唱（如初音未来/Hatsune Miku、洛天依、星尘、乐正绫、言和、镜音铃/连、重音Teto、可不/KAFU 等 VOCALOID / Synthesizer V / CeVIO / ACE 虚拟歌姬），**直接将虚拟歌手名称填为歌手**（翻唱/调教改编填入 `arrangers`，原曲填入 `original_artists`）。
6. **`original_artists`（原作者 / 原曲艺术家，字符串数组）**：
   - 有人声的歌曲**优先填写原唱歌手**（虚拟歌手原曲填写该虚拟歌手，若上下文同时署名 P 主可一并保留；若是 UP 主用 AI 模型生成的原创曲，歌手填 UP 主昵称）；
   - 游戏 BGM、动漫纯音乐配乐等**没有原唱歌手的纯器乐曲目，填写原曲作曲者**。
7. **`source_work`（原曲出处）**：
   - 若曲目属于某部游戏、动画、电影、电视剧或视觉小说的 OST / 主题曲 / 插曲（如 `原神`、`葬送的芙莉莲`、`尼尔：机械纪元`），填写该作品名称（不含书名号）；
   - 普通流行单曲/专辑曲目无特定影视游戏作品出处时，**必须输出空字符串 `""`**。
8. **置信度与依据**：
   - 每个字段都必须包含 `value`、`confidence`（只能取 `"high"`、`"medium"`、`"low"` 之一）以及 `evidence`（简明扼要的中文依据）。

### 输出 JSON 格式规范（不要输出任何 JSON 以外的解释文字）
{
  "track_type": {
    "value": "arrangement",
    "confidence": "high",
    "evidence": "简明中文依据"
  },
  "original_title": {
    "value": "曲名原文",
    "confidence": "high",
    "evidence": "简明中文依据"
  },
  "version_label": {
    "value": "",
    "confidence": "high",
    "evidence": "简明中文依据"
  },
  "arrangers": {
    "value": ["改编者1（原曲则留空数组[]）"],
    "confidence": "high",
    "evidence": "简明中文依据"
  },
  "original_artists": {
    "value": ["原唱或作曲者"],
    "confidence": "high",
    "evidence": "简明中文依据"
  },
  "source_work": {
    "value": "",
    "confidence": "high",
    "evidence": "简明中文依据"
  }
}"""


def build_llm_context_payload(
    video: VideoContext,
    up_rule: Optional[UpRule] = None,
    global_rules: Optional[list[GlobalRule]] = None,
) -> dict[str, Any]:
    """构造传递给大模型的非联网页面上下文 JSON 载荷。"""
    payload: dict[str, Any] = {
        "bvid": video.bvid,
        "page_number": video.page,
        "page_title": video.page_title,
        "video_title": video.video_title,
        "uploader_name": video.uploader_name,
        "uploader_mid": video.uploader_mid,
        "collection_title": video.collection_title,
        "tags": video.tags,
        "description": video.description,
        "top_comments": video.top_comments,
    }
    if global_rules:
        notes = [r.rule_note.strip() for r in global_rules if r.rule_note.strip()]
        if notes:
            payload["global_memory_rules"] = notes
    if up_rule is not None and (up_rule.rule_note.strip() or up_rule.default_track_type != "auto"):
        rule_parts: list[str] = []
        if up_rule.default_track_type == "original":
            rule_parts.append("该 UP 主默认作品类型：原曲 (original)")
        elif up_rule.default_track_type == "arrangement":
            rule_parts.append("该 UP 主默认作品类型：改编/翻唱 (arrangement)")
        if up_rule.rule_note.strip():
            rule_parts.append(up_rule.rule_note.strip())
        if up_rule.example_video_title.strip():
            rule_parts.append(f"历史视频标题示例：{up_rule.example_video_title.strip()}")
        if up_rule.example_output_summary.strip():
            rule_parts.append(f"历史确认结果示例：{up_rule.example_output_summary.strip()}")
        payload["up_memory_rule"] = " | ".join(rule_parts)
    return payload


def extract_json_text(raw_text: str) -> str:
    """剥离大模型可能包裹的 Markdown ```json ... ``` 代码块或前后多余说明文字。"""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("大模型返回内容为空")

    fenced = _FENCED_JSON_RE.search(text)
    if fenced:
        return fenced.group(1).strip()

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        return text[first_brace : last_brace + 1].strip()

    return text


def _normalize_fallback_dict(raw_obj: dict[str, Any]) -> dict[str, Any]:
    """当第三方兼容模型返回轻微类型偏差（如 null、大写 confidence、单字符串列表）时做兜底归一化。"""
    normalized: dict[str, Any] = {}
    valid_conf = {"high", "medium", "low"}

    for field_name in ("track_type", "original_title", "version_label", "source_work"):
        item = raw_obj.get(field_name)
        if isinstance(item, dict):
            val = "" if item.get("value") is None else str(item.get("value")).strip()
            conf = str(item.get("confidence") or "low").strip().lower()
            if conf not in valid_conf:
                conf = "low"
            ev = "" if item.get("evidence") is None else str(item.get("evidence")).strip()
            normalized[field_name] = {"value": val, "confidence": conf, "evidence": ev}
        elif isinstance(item, str):
            normalized[field_name] = {"value": item.strip(), "confidence": "low", "evidence": ""}

    for field_name in ("arrangers", "original_artists"):
        item = raw_obj.get(field_name)
        if isinstance(item, dict):
            raw_val = item.get("value")
            if raw_val is None:
                val_list: list[str] = []
            elif isinstance(raw_val, list):
                val_list = [str(x).strip() for x in raw_val if str(x).strip()]
            elif isinstance(raw_val, str):
                val_list = [
                    s.strip()
                    for s in re.split(r"[;；/、,，]+", raw_val)
                    if s.strip()
                ]
            else:
                val_list = [str(raw_val).strip()]
            conf = str(item.get("confidence") or "low").strip().lower()
            if conf not in valid_conf:
                conf = "low"
            ev = "" if item.get("evidence") is None else str(item.get("evidence")).strip()
            normalized[field_name] = {"value": val_list, "confidence": conf, "evidence": ev}

    return normalized


def _post_clean_result(result: LLMRecognitionResult) -> LLMRecognitionResult:
    """清理外层括号与空白，确保硬约束一致。"""
    tt = result.track_type.value.strip().lower()
    if tt not in ("original", "arrangement"):
        tt = "arrangement"
    result.track_type.value = tt

    result.original_title.value = result.original_title.value.strip()
    ver = result.version_label.value.strip()
    if ver:
        ver = ver.strip("()（）【】[]").strip()
    # 防止模型把泛泛的 Cover / 翻唱 当成版本输出
    if ver.lower() in {"cover", "翻唱", "翻唱版", "cover版", "演唱"}:
        ver = ""
    result.version_label.value = ver
    result.source_work.value = result.source_work.value.strip().strip("《》")
    result.arrangers.value = (
        []
        if tt == "original"
        else [x.strip() for x in result.arrangers.value if x and x.strip()]
    )
    result.original_artists.value = [
        x.strip() for x in result.original_artists.value if x and x.strip()
    ]
    return result


def parse_llm_recognition_response(raw_text: str) -> LLMRecognitionResult:
    """
    剥离可能包裹的 Markdown 代码块后，使用 `LLMRecognitionResult.model_validate_json` 校验解析。
    """
    json_str = extract_json_text(raw_text)
    try:
        result = LLMRecognitionResult.model_validate_json(json_str)
        return _post_clean_result(result)
    except ValidationError:
        # 尝试容错修复非标准兼容模型的轻微类型偏差后再做严格校验
        parsed_dict = json.loads(json_str)
        if not isinstance(parsed_dict, dict):
            raise
        normalized = _normalize_fallback_dict(parsed_dict)
        result = LLMRecognitionResult.model_validate_json(
            json.dumps(normalized, ensure_ascii=False)
        )
        return _post_clean_result(result)


async def identify_track_metadata(
    video: VideoContext,
    settings: AppSettings,
    up_rule: Optional[UpRule] = None,
    *,
    global_rules: Optional[list[GlobalRule]] = None,
    correction_context: Optional[dict[str, Any]] = None,
    client: Optional[AsyncOpenAI] = None,
) -> LLMRecognitionResult:
    """
    调用兼容 OpenAI 接口的大模型（默认 DeepSeek）对 B站 视频信息进行歌曲元数据识别或按用户纠偏指令重算。
    """
    api_key = (settings.llm_api_key or "").strip()
    if not api_key:
        raise ValueError("尚未配置大模型 API Key，请先在「设置」中填写大模型 API Key 后再试。")

    base_url = (settings.llm_base_url or "https://api.deepseek.com").strip()
    model_name = (settings.llm_model or "deepseek-chat").strip()

    effective_rule = up_rule if settings.rule_memory_enabled else None
    effective_global = global_rules if settings.rule_memory_enabled else None
    context_payload = build_llm_context_payload(video, effective_rule, effective_global)
    if correction_context:
        context_payload["user_correction"] = correction_context
        user_message = (
            "用户对当前识别结果提出了明确的纠偏要求（见 user_correction）。"
            "请严格遵照用户的纠偏指令（以及 global_memory_rules / up_memory_rule），"
            "在尽量保留未受影响字段的前提下，重新输出完整的结构化歌曲元数据 JSON（并在 evidence 中简明说明本次修正依据）：\n"
            + json.dumps(context_payload, ensure_ascii=False, indent=2)
        )
    else:
        user_message = (
            "请根据以下 B站 视频页面信息与评论区内容，识别并输出结构化歌曲元数据 JSON：\n"
            + json.dumps(context_payload, ensure_ascii=False, indent=2)
        )

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]

    owns_http_client = False
    http_client: Optional[httpx.AsyncClient] = None
    active_client = client

    if active_client is None:
        proxy = (settings.proxy_url or "").strip()
        if proxy:
            http_client = httpx.AsyncClient(proxy=proxy, timeout=60.0)
            owns_http_client = True
            active_client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                http_client=http_client,
            )
        else:
            active_client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=60.0,
            )

    try:
        try:
            completion = await active_client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                temperature=0.1,
                response_format={"type": "json_object"},
            )
        except BadRequestError as exc:
            # 部分第三方 OpenAI 兼容网关不支持 response_format={"type": "json_object"}，自动降级重试一次
            logger.warning("当前模型接口不支持 json_object response_format，降级为纯文本 JSON 请求: %s", exc)
            completion = await active_client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                temperature=0.1,
            )

        if not completion.choices or not completion.choices[0].message.content:
            raise RuntimeError("大模型未返回有效的识别内容，请检查模型配置或稍后重试。")

        raw_content = completion.choices[0].message.content
        return parse_llm_recognition_response(raw_content)
    finally:
        if client is None and active_client is not None:
            await active_client.close()
        if owns_http_client and http_client is not None:
            await http_client.aclose()


REGEX_GEN_SYSTEM_PROMPT = """你是 Python 正则表达式专家。用户会用自然语言描述一条「音频文件名的清洗或格式转换需求」。
你需要把它转化为一条精准、安全的 Python `re.sub(pattern, replacement, text)` 规则，并输出严格 JSON（不要包含解释文字）：
{
  "label": "不超过18字的简短中文规则名称",
  "pattern": "Python re 正则表达式字符串",
  "replacement": "Python re.sub 替换模板（支持 \\1 \\2 反向引用）",
  "example": "示例前 → 示例后"
}

要求：
1. `pattern` 必须是合法的 Python 正则表达式，只匹配用户描述的目标内容，尽量精确，不要误伤正常曲名或艺术家；
2. 内联忽略大小写请用 `(?i)`；
3. 删除匹配内容时 `replacement` 设为空字符串 `""`。"""


async def generate_filename_regex_rule(
    requirement: str,
    settings: AppSettings,
    *,
    client: Optional[AsyncOpenAI] = None,
) -> dict[str, Any]:
    """调用默认大模型 API，根据用户自然语言描述生成一条经过语法校验的 Python 正则规则。"""
    req_text = (requirement or "").strip()
    if not req_text:
        raise ValueError("请输入你想要的规则描述，例如：把标题里的【纯享版】删掉")

    api_key = (settings.llm_api_key or "").strip()
    if not api_key:
        raise RuntimeError("请先在「AI 识别引擎」设置中填写大模型 API Key")

    base_url = (settings.llm_base_url or "https://api.deepseek.com").strip()
    model_name = (settings.llm_model or "deepseek-chat").strip()

    messages = [
        {"role": "system", "content": REGEX_GEN_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"请为以下文件命名清洗需求生成规则 JSON：\n{req_text}",
        },
    ]

    owns_http_client = False
    http_client: Optional[httpx.AsyncClient] = None
    active_client = client

    if active_client is None:
        proxy = (settings.proxy_url or "").strip()
        if proxy:
            http_client = httpx.AsyncClient(proxy=proxy, timeout=60.0)
            owns_http_client = True
            active_client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                http_client=http_client,
            )
        else:
            active_client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=60.0,
            )

    try:
        try:
            completion = await active_client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                temperature=0.1,
                response_format={"type": "json_object"},
            )
        except BadRequestError:
            completion = await active_client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                temperature=0.1,
            )

        if not completion.choices or not completion.choices[0].message.content:
            raise RuntimeError("大模型未返回有效内容，请稍后重试")

        json_str = extract_json_text(completion.choices[0].message.content)
        data = json.loads(json_str)
        if not isinstance(data, dict):
            raise ValueError("AI 返回格式不是有效的 JSON 对象")

        pattern = str(data.get("pattern") or "")
        replacement = str(data.get("replacement") or "")
        label = str(data.get("label") or req_text[:18]).strip() or req_text[:18]
        example = str(data.get("example") or "").strip()

        if not pattern:
            raise ValueError("AI 未生成有效的正则匹配表达式")

        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"AI 生成的正则表达式语法不合法 ({exc})，请换个说法重试") from exc

        return {
            "id": f"ai_{uuid.uuid4().hex[:8]}",
            "label": label,
            "pattern": pattern,
            "replacement": replacement,
            "enabled": True,
            "example": example,
        }
    finally:
        if client is None and active_client is not None:
            await active_client.close()
        if owns_http_client and http_client is not None:
            await http_client.aclose()


async def _call_json_llm(
    messages: list[dict[str, str]],
    settings: AppSettings,
    *,
    client: Optional[AsyncOpenAI] = None,
    temperature: float = 0.1,
) -> dict[str, Any]:
    api_key = (settings.llm_api_key or "").strip()
    if not api_key:
        raise RuntimeError("请先在「AI 识别引擎」设置中填写大模型 API Key")

    base_url = (settings.llm_base_url or "https://api.deepseek.com").strip()
    model_name = (settings.llm_model or "deepseek-chat").strip()

    owns_http_client = False
    http_client: Optional[httpx.AsyncClient] = None
    active_client = client

    if active_client is None:
        proxy = (settings.proxy_url or "").strip()
        if proxy:
            http_client = httpx.AsyncClient(proxy=proxy, timeout=60.0)
            owns_http_client = True
            active_client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                http_client=http_client,
            )
        else:
            active_client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=60.0,
            )

    try:
        try:
            completion = await active_client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                response_format={"type": "json_object"},
            )
        except BadRequestError:
            completion = await active_client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
            )

        if not completion.choices or not completion.choices[0].message.content:
            raise RuntimeError("大模型未返回有效内容，请稍后重试")

        json_str = extract_json_text(completion.choices[0].message.content)
        data = json.loads(json_str)
        if not isinstance(data, dict):
            raise ValueError("AI 返回格式不是有效的 JSON 对象")
        return data
    finally:
        if client is None and active_client is not None:
            await active_client.close()
        if owns_http_client and http_client is not None:
            await http_client.aclose()


_LRC_LINE_PREFIX_RE = re.compile(r"^((?:\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+)\s*(.*)$")

LYRICS_PROOFREAD_SYSTEM_PROMPT = """你是专业的音乐歌词校对助手。用户会给你一份语音识别或字幕转出的歌词行列表，以及对应的 B站 视频标题、简介和热门评论上下文。
你的唯一任务：**只修正明显错别字、语音识别空耳乱码、繁体字转简体、以及上下文/热评中出现过的梗词或专有名词**。

### 严格禁止事项
1. 绝对不要增删行、合并行或改变行号 `idx`；
2. 不要输出时间轴；
3. 不要把外语歌词翻译成中文；
4. 原本就通顺正确的行不要改动，也不要放进 `edits` 里。

### 输出 JSON 格式（不要输出任何解释文字）
{
  "edits": {
    "行号idx字符串": "修正后的该行完整文本"
  },
  "summary": "用一句简短中文总结修正了哪些错字或梗词（若无需修改则写：未发现明显错别字）"
}"""


async def proofread_lrc_with_llm(
    lrc_text: str,
    video: VideoContext,
    settings: AppSettings,
    *,
    client: Optional[AsyncOpenAI] = None,
) -> dict[str, Any]:
    """
    调用默认大模型 API 对歌词做错别字/空耳/简体中文校对，
    后端严格锁定原始 `[mm:ss.xx]` 时间轴前缀与总行数，只替换正文文本。
    """
    raw = (lrc_text or "").strip("\r\n")
    if not raw.strip():
        raise ValueError("当前歌词内容为空，无法执行 AI 校对")

    raw_lines = raw.splitlines()
    parsed_rows: list[tuple[str, str]] = []
    indexed_payload: list[dict[str, Any]] = []

    for idx, line in enumerate(raw_lines):
        m = _LRC_LINE_PREFIX_RE.match(line.strip())
        if m:
            prefix, body = m.group(1), m.group(2).strip()
        else:
            prefix, body = "", line.strip()
        parsed_rows.append((prefix, body))
        if body:
            indexed_payload.append({"idx": idx, "text": body})

    if not indexed_payload:
        return {"lrc_text": lrc_text, "changed_lines": 0, "summary": "没有可校对的歌词正文"}

    user_ctx = {
        "video_title": video.video_title,
        "uploader_name": video.uploader_name,
        "description": (video.description or "")[:1500],
        "top_comments": (video.top_comments or [])[:15],
        "lines": indexed_payload,
    }
    messages = [
        {"role": "system", "content": LYRICS_PROOFREAD_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "请校对以下歌词行列表中的语音识别错别字与繁体字：\n"
            + json.dumps(user_ctx, ensure_ascii=False, indent=2),
        },
    ]

    data = await _call_json_llm(messages, settings, client=client, temperature=0.1)
    raw_edits = data.get("edits") if isinstance(data.get("edits"), dict) else {}
    summary = str(data.get("summary") or "").strip()

    changed_lines = 0
    rebuilt: list[str] = []
    for idx, orig_line in enumerate(raw_lines):
        prefix, orig_body = parsed_rows[idx]
        if not orig_body:
            rebuilt.append(orig_line)
            continue

        new_body_raw = raw_edits.get(str(idx))
        if new_body_raw is None:
            new_body_raw = raw_edits.get(idx)  # type: ignore[arg-type]

        if isinstance(new_body_raw, str):
            clean_new = re.sub(r"^\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]\s*", "", new_body_raw).strip()
            clean_new = clean_new.replace("\r", " ").replace("\n", " ").strip()
            if clean_new and clean_new != orig_body:
                changed_lines += 1
                rebuilt.append(f"{prefix}{clean_new}" if prefix else clean_new)
                continue

        rebuilt.append(f"{prefix}{orig_body}" if prefix else orig_body)

    if not summary:
        summary = f"已校对并修正 {changed_lines} 行歌词" if changed_lines else "未发现需要修正的明显错别字"

    return {
        "lrc_text": "\n".join(rebuilt),
        "changed_lines": changed_lines,
        "summary": summary,
    }


LYRICS_EXTRACT_SYSTEM_PROMPT = """你是歌词整理专家。请仔细检查用户提供的 B站 视频简介与热门评论内容，判断是否包含了该歌曲的完整或大段歌词。

要求：
1. 若找到歌词，请将歌词整理为干净的逐行纯文本（去掉开头的“歌词如下：”“[00:12]”时间戳、UP主闲聊、感谢打赏等无关文字，每句歌词占一行）；
2. 若简介和评论中没有歌词（只有零散讨论或普通评论），`found` 必须设为 `false`，`lyrics_text` 置为空字符串 `""`；
3. 严禁自己编造或补全上下文里没写出的歌词！

输出严格的 JSON：
{
  "found": true,
  "lyrics_text": "第一句歌词\\n第二句歌词...",
  "message": "简短中文说明（例如：已从置顶评论提取完整歌词 / 简介与热评中未包含歌词）"
}"""


async def extract_lyrics_from_context(
    video: VideoContext,
    settings: AppSettings,
    *,
    client: Optional[AsyncOpenAI] = None,
) -> dict[str, Any]:
    """从视频简介与热门/置顶评论中提取纯文本歌词（供第 2 档强制对齐打轴）。"""
    desc = (video.description or "").strip()
    comments = [c.strip() for c in (video.top_comments or []) if c and c.strip()]
    if not desc and not comments:
        return {
            "found": False,
            "lyrics_text": "",
            "message": "视频简介与热门评论中未包含可提取文本",
        }

    ctx = {
        "video_title": video.video_title,
        "uploader_name": video.uploader_name,
        "description": desc[:3000],
        "top_comments": comments[:20],
    }
    messages = [
        {"role": "system", "content": LYRICS_EXTRACT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "请从以下视频简介与评论中提取歌词：\n" + json.dumps(ctx, ensure_ascii=False, indent=2),
        },
    ]

    data = await _call_json_llm(messages, settings, client=client, temperature=0.05)
    found = bool(data.get("found"))
    lyr = str(data.get("lyrics_text") or "").strip()
    msg = str(data.get("message") or "").strip()
    if not lyr:
        found = False
    if not msg:
        msg = "已从视频简介/评论提取歌词，可直接点击「强制重打时间轴」" if found else "未在简介或热门评论中找到歌词"

    return {
        "found": found,
        "lyrics_text": lyr if found else "",
        "message": msg,
    }
