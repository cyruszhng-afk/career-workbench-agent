"""Read-only, workspace-scoped tools for Agentic retrieval and deterministic self-checks."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from io import BytesIO

from pydantic import ValidationError
from pypdf import PdfReader

from app.agent.evaluator import (
    CLICHES,
    FACT_ID,
    LOW_VALUE_PHRASES,
    extract_jd_keywords,
    keyword_present,
    mixed_admin_and_technical,
    quantitative_tokens,
    resume_metrics,
    resume_structure,
    sanitize_markdown_formatting,
    verify_tailoring_guardrails,
)
from app.agent.schemas import ResumeTailoringOutput, SingleExperienceRewriteOutput
from app.errors import UserError
from app.layout import LAYOUT_PRESETS, normalize_density
from app.pdf_export import resume_pdf

ASCII_TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.+#-]*")
CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")


def tokenize_for_search(text: str) -> list[str]:
    """Extract lowercase technical tokens and Chinese character n-grams using stdlib only."""
    tokens = [m.group().casefold() for m in ASCII_TOKEN.finditer(text)]
    for run in CJK_RUN.finditer(text):
        segment = run.group()
        if len(segment) == 1:
            tokens.append(segment)
        else:
            for index in range(len(segment) - 1):
                tokens.append(segment[index : index + 2])
            if len(segment) <= 6:
                tokens.append(segment)
    return tokens


@dataclass(frozen=True)
class MaterialChunk:
    material_id: int
    experience_id: int
    experience_title: str
    filename: str
    start_char: int
    end_char: int
    text: str
    tokens: Counter
    length: int


class MaterialSearchIndex:
    """In-memory BM25 + phrase retriever strictly scoped to selected experiences' materials."""

    CHUNK_SIZE = 520
    CHUNK_OVERLAP = 100

    def __init__(self, materials: list[dict], allowed_experience_ids: set[int]):
        self.allowed_experience_ids = set(allowed_experience_ids)
        self._materials_by_id: dict[int, dict] = {}
        self._chunks: list[MaterialChunk] = []
        self.search_calls = 0
        self.read_calls = 0
        self.retrieved_chars = 0

        for item in materials:
            exp_id = int(item["experience_id"])
            if exp_id not in self.allowed_experience_ids:
                continue
            mat_id = int(item["id"])
            self._materials_by_id[mat_id] = item
            content = item.get("content_text") or ""
            if not content.strip():
                continue
            self._index_material(item, content)

        self._doc_freq: Counter = Counter()
        for chunk in self._chunks:
            for term in chunk.tokens:
                self._doc_freq[term] += 1
        self._avg_len = (
            sum(c.length for c in self._chunks) / len(self._chunks) if self._chunks else 1.0
        )

    def _index_material(self, item: dict, content: str):
        pos = 0
        total = len(content)
        while pos < total:
            end = min(total, pos + self.CHUNK_SIZE)
            if end < total:
                newline = content.rfind("\n", pos + self.CHUNK_SIZE // 2, end)
                if newline > pos:
                    end = newline + 1
            text = content[pos:end].strip()
            if text:
                toks = tokenize_for_search(text)
                self._chunks.append(
                    MaterialChunk(
                        material_id=int(item["id"]),
                        experience_id=int(item["experience_id"]),
                        experience_title=item.get("experience_title") or "",
                        filename=item["filename"],
                        start_char=pos,
                        end_char=end,
                        text=text,
                        tokens=Counter(toks),
                        length=max(1, len(toks)),
                    )
                )
            if end >= total:
                break
            pos = max(pos + 1, end - self.CHUNK_OVERLAP)

    @property
    def has_materials(self) -> bool:
        return bool(self._materials_by_id)

    def manifest(self) -> list[dict]:
        return [
            {
                "material_id": mat_id,
                "experience_id": int(item["experience_id"]),
                "experience_title": item.get("experience_title") or "",
                "filename": item["filename"],
                "file_type": item.get("file_type") or "",
                "char_count": int(item.get("char_count") or len(item.get("content_text") or "")),
            }
            for mat_id, item in self._materials_by_id.items()
        ]

    def search(self, query: str, experience_id: int | None = None, top_k: int = 4) -> dict:
        self.search_calls += 1
        query = (query or "").strip()
        if not query:
            return {"hits": [], "note": "查询词为空，请提供具体技术词、指标或业务关键词。"}
        if experience_id is not None and experience_id not in self.allowed_experience_ids:
            return {
                "hits": [],
                "error": f"经历 {experience_id} 不在当前岗位所选经历范围内，已拒绝跨作用域检索。",
            }
        if not self._chunks:
            return {"hits": [], "note": "当前岗位所选经历尚未挂载任何原始材料。"}

        q_tokens = list(dict.fromkeys(tokenize_for_search(query)))
        phrases = [p.casefold() for p in re.split(r"[\s,，、;；]+", query) if len(p.strip()) >= 2]
        total_docs = len(self._chunks)
        k1, b = 1.5, 0.75
        scored = []
        for chunk in self._chunks:
            if experience_id is not None and chunk.experience_id != experience_id:
                continue
            score = 0.0
            for term in q_tokens:
                tf = chunk.tokens.get(term, 0)
                if not tf:
                    continue
                df = self._doc_freq.get(term, 1)
                idf = math.log(1.0 + (total_docs - df + 0.5) / (df + 0.5))
                score += (
                    idf
                    * (tf * (k1 + 1.0))
                    / (tf + k1 * (1.0 - b + b * chunk.length / self._avg_len))
                )
            lowered = chunk.text.casefold()
            for phrase in phrases:
                if phrase in lowered:
                    score += 2.5
            if score > 0:
                scored.append((score, chunk))

        scored.sort(key=lambda pair: (-pair[0], pair[1].material_id, pair[1].start_char))
        hits = []
        for score, chunk in scored[: max(1, min(6, top_k))]:
            snippet = chunk.text[:600]
            self.retrieved_chars += len(snippet)
            hits.append(
                {
                    "material_id": chunk.material_id,
                    "experience_id": chunk.experience_id,
                    "experience_title": chunk.experience_title,
                    "filename": chunk.filename,
                    "start_char": chunk.start_char,
                    "end_char": chunk.end_char,
                    "score": round(score, 2),
                    "snippet": snippet,
                }
            )
        if not hits:
            return {"hits": [], "note": f"在已挂载原始材料中未检索到与“{query}”相关的片段。"}
        return {"hits": hits, "total_matched_chunks": len(scored)}

    def read_chunk(self, material_id: int, start_char: int = 0, max_chars: int = 1200) -> dict:
        self.read_calls += 1
        item = self._materials_by_id.get(material_id)
        if item is None:
            return {"error": f"材料 {material_id} 不存在或不在当前岗位所选经历范围内，已拒绝读取。"}
        content = item.get("content_text") or ""
        start = max(0, min(len(content), int(start_char)))
        length = max(100, min(1800, int(max_chars)))
        excerpt = content[start : start + length]
        self.retrieved_chars += len(excerpt)
        return {
            "material_id": material_id,
            "experience_id": int(item["experience_id"]),
            "experience_title": item.get("experience_title") or "",
            "filename": item["filename"],
            "start_char": start,
            "end_char": start + len(excerpt),
            "total_chars": len(content),
            "excerpt": excerpt,
        }


class ToolSpec:
    def __init__(self, name: str, label: str, description: str, parameters: dict, handler):
        self.name = name
        self.label = label
        self.description = description
        self.parameters = parameters
        self.handler = handler

    def openai_schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Scoped collection of read-only tools exposed to one Agent run."""

    def __init__(self, tools: list[ToolSpec]):
        self._tools = {tool.name: tool for tool in tools}

    def schemas(self) -> list[dict]:
        return [tool.openai_schema() for tool in self._tools.values()]

    def label_for(self, name: str) -> str:
        tool = self._tools.get(name)
        return tool.label if tool else name

    def execute(self, name: str, arguments: dict) -> dict:
        tool = self._tools.get(name)
        if tool is None:
            return {"error": f"未知工具：{name}，仅允许调用已注册的只读工具。"}
        if not isinstance(arguments, dict):
            return {"error": "工具参数必须是 JSON 对象。"}
        try:
            return tool.handler(arguments)
        except Exception as exc:
            return {"error": f"工具执行失败：{exc}"}


def build_discovery_tools(index: MaterialSearchIndex) -> ToolRegistry:
    def handle_search(args: dict) -> dict:
        exp_id = args.get("experience_id")
        if exp_id is not None:
            try:
                exp_id = int(exp_id)
            except (TypeError, ValueError):
                return {"error": "experience_id 必须为整数。"}
        top_k = args.get("top_k", 4)
        try:
            top_k = int(top_k)
        except (TypeError, ValueError):
            top_k = 4
        return index.search(str(args.get("query") or ""), experience_id=exp_id, top_k=top_k)

    def handle_read(args: dict) -> dict:
        try:
            mat_id = int(args["material_id"])
            start = int(args.get("start_char", 0))
            max_chars = int(args.get("max_chars", 1200))
        except (KeyError, TypeError, ValueError):
            return {"error": "请提供合法的整数 material_id、start_char 与 max_chars。"}
        return index.read_chunk(mat_id, start_char=start, max_chars=max_chars)

    return ToolRegistry(
        [
            ToolSpec(
                name="search_raw_materials",
                label="检索原始材料",
                description=(
                    "在当前岗位已勾选经历所挂载的原始材料（代码、论文、报告、文档）中按关键词检索相关片段。"
                    "识别 JD 表达缺口并决定向用户提问前，必须先调用此工具翻查原始材料。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "检索关键词或短语，如技术栈、评测指标、方案名词等，空格分隔。",
                        },
                        "experience_id": {
                            "type": "integer",
                            "description": "可选，限定只在某一段已选经历的材料中检索。",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "返回最相关片段数（1~6，默认 4）。",
                        },
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                handler=handle_search,
            ),
            ToolSpec(
                name="read_material_chunk",
                label="阅读材料上下文",
                description="按字符偏移读取指定已挂载原始材料的上下文窗口，核对检索命中片段前后的完整技术细节或数字。",
                parameters={
                    "type": "object",
                    "properties": {
                        "material_id": {"type": "integer", "description": "材料 ID"},
                        "start_char": {
                            "type": "integer",
                            "description": "起始字符偏移（默认 0）",
                        },
                        "max_chars": {
                            "type": "integer",
                            "description": "读取长度（100~1800，默认 1200）",
                        },
                    },
                    "required": ["material_id"],
                    "additionalProperties": False,
                },
                handler=handle_read,
            ),
        ]
    )


def build_tailoring_tools(
    *,
    jd_text: str,
    valid_facts: dict,
    profile: dict,
    layout_density: str = "standard",
    photo_bytes: bytes | None = None,
    single_mode: bool = False,
) -> ToolRegistry:
    density = normalize_density(layout_density)
    preset = LAYOUT_PRESETS[density]
    source_text = "\n".join([f["text"] for f in valid_facts.values()] + list(profile.values()))
    source_numbers = quantitative_tokens(source_text)
    jd_keywords = extract_jd_keywords(jd_text)

    def handle_check_page_layout(args: dict) -> dict:
        text = str(args.get("resume_markdown") or "")
        if not text.strip():
            return {"ok": False, "error": "简历正文为空。"}
        cleaned = sanitize_markdown_formatting(text)
        chars, lines = resume_metrics(cleaned)
        try:
            pdf_bytes = resume_pdf(
                cleaned,
                photo_bytes=photo_bytes,
                layout_density=density,
                allow_multiple_pages=True,
            )
        except UserError as exc:
            return {
                "ok": False,
                "fits_single_page": False,
                "error": exc.message,
                "visible_chars": chars,
                "visible_lines": lines,
            }
        reader = PdfReader(BytesIO(pdf_bytes))
        page_count = len(reader.pages)
        overflow_preview = ""
        if page_count > 1:
            overflow_preview = re.sub(r"\s+", " ", reader.pages[1].extract_text() or "").strip()[
                :140
            ]
        if page_count == 1:
            advice = "当前恰好 1 页 A4，满足单页排版目标。"
        else:
            advice = (
                f"当前在 {density} 密度下实际为 {page_count} 页，已超出单页 A4。"
                "请精简次要经历要点、压缩冗长修饰或将弱相关经历设为 brief/omit 后复检。"
            )
        return {
            "ok": page_count == 1,
            "fits_single_page": page_count == 1,
            "page_count": page_count,
            "layout_density": density,
            "visible_chars": chars,
            "visible_lines": lines,
            "target_char_range": list(preset["target_chars"]),
            "page_2_overflow_preview": overflow_preview,
            "advice": advice,
        }

    def handle_inspect_quality(args: dict) -> dict:
        text = sanitize_markdown_formatting(str(args.get("resume_markdown") or ""))
        if not text.strip():
            return {"ok": False, "error": "待巡检文本为空。"}
        cliches = [w for w in CLICHES if w in text]
        low_value = [w for w in LOW_VALUE_PHRASES if w in text]
        _, list_items = resume_structure(text)
        bullets = [item for _, item in list_items]
        mixed = [b[:72] for b in bullets if mixed_admin_and_technical(b)]
        bolded = sum(bool(re.search(r"\*\*[^*\n]+\*\*", b)) for b in bullets)
        overbold = [b[:60] for b in bullets if len(re.findall(r"\*\*[^*\n]+\*\*", b)) > 3]
        unknown_nums = [
            tok for key, tok in quantitative_tokens(text).items() if key not in source_numbers
        ]
        hit = [kw for kw in jd_keywords if keyword_present(kw, text)]
        missing = [kw for kw in jd_keywords if kw not in hit]
        leaked_ids = bool(FACT_ID.search(text))
        passed = not (cliches or low_value or mixed or overbold or unknown_nums or leaked_ids)
        return {
            "passed": passed,
            "cliches_found": cliches,
            "low_value_phrases_found": low_value,
            "mixed_admin_tech_bullets": mixed,
            "overbold_bullets": overbold,
            "bolded_bullet_ratio": f"{bolded}/{len(bullets)}" if bullets else "0/0",
            "unregistered_numbers": unknown_nums[:15],
            "fact_id_leaked_in_body": leaked_ids,
            "jd_keyword_coverage": f"{len(hit)}/{len(jd_keywords)}" if jd_keywords else "0/0",
            "missing_jd_keywords": missing[:12],
        }

    def handle_verify_citations(args: dict) -> dict:
        model_cls = SingleExperienceRewriteOutput if single_mode else ResumeTailoringOutput
        try:
            candidate = model_cls.model_validate(args)
        except ValidationError as exc:
            return {
                "passed": False,
                "schema_errors": [f"{e['loc']}: {e['type']}" for e in exc.errors()][:20],
                "guardrail_errors": [],
                "unregistered_numbers": [],
            }
        if isinstance(candidate, ResumeTailoringOutput):
            candidate.full_resume_markdown = sanitize_markdown_formatting(
                candidate.full_resume_markdown
            )
            body = candidate.full_resume_markdown
            sections = candidate.tailored_experiences
        else:
            candidate.markdown_block = sanitize_markdown_formatting(candidate.markdown_block)
            body = candidate.markdown_block
            sections = [candidate]
        for section in sections:
            for bullet in section.bullets:
                bullet.bullet_text = sanitize_markdown_formatting(bullet.bullet_text)
        guard_errors = verify_tailoring_guardrails(candidate, valid_facts)
        unknown_nums = [
            tok for key, tok in quantitative_tokens(body).items() if key not in source_numbers
        ]
        return {
            "passed": not guard_errors and not unknown_nums,
            "schema_errors": [],
            "guardrail_errors": guard_errors,
            "unregistered_numbers": unknown_nums[:15],
        }

    tools = []
    if not single_mode:
        tools.append(
            ToolSpec(
                name="check_page_layout",
                label="A4 单页排版预检",
                description="调用真实 ReportLab PDF 引擎预检简历正文在当前排版密度和证件照设置下的实际页数，排查超页与不支持字符。",
                parameters={
                    "type": "object",
                    "properties": {
                        "resume_markdown": {
                            "type": "string",
                            "description": "完整的候选简历 Markdown 正文。",
                        }
                    },
                    "required": ["resume_markdown"],
                    "additionalProperties": False,
                },
                handler=handle_check_page_layout,
            )
        )
    tools.extend(
        [
            ToolSpec(
                name="inspect_resume_quality",
                label="套话与质量巡检",
                description="检查候选正文中的空洞套话、学生腔、行政技术缝合句、过度加粗、未登记数字及 JD 关键词覆盖率。",
                parameters={
                    "type": "object",
                    "properties": {
                        "resume_markdown": {
                            "type": "string",
                            "description": "待巡检的候选简历 Markdown 正文或单段 Markdown。",
                        }
                    },
                    "required": ["resume_markdown"],
                    "additionalProperties": False,
                },
                handler=handle_inspect_quality,
            ),
            ToolSpec(
                name="verify_fact_citations",
                label="事实溯源护栏校验",
                description=(
                    "按服务端最终落库门禁规则预校验候选 JSON 输出：检查 Schema、source_fact_ids 归属、"
                    "正文与 bullets 一致性、主题缝合拦截、正文是否残留 EXPx_Fxx 编号以及未登记数字。"
                ),
                parameters=(
                    SingleExperienceRewriteOutput.model_json_schema()
                    if single_mode
                    else ResumeTailoringOutput.model_json_schema()
                ),
                handler=handle_verify_citations,
            ),
        ]
    )
    return ToolRegistry(tools)
