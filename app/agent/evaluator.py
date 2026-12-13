"""Local citation checks and transparent heuristics, not a semantic truth judge."""

import re
from collections import Counter
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.agent.schemas import EvalIssue, ResumeEvalReport, SingleExperienceRewriteOutput
from app.layout import LAYOUT_PRESETS, normalize_density
from app.rendering import markdown

FACT_ID = re.compile(r"EXP\d+_F\d+", re.IGNORECASE)
BOLD_SPAN = re.compile(r"(?<![\\*])(?:\*\*|\*[ \t]+\*)(?!\*)([^*\r\n]+?)\*\*(?!\*)")
INLINE_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)")
ADMIN_WORDS = ("例会", "会议纪要", "上传下达", "配合领导")
TECH_WORK_WORDS = ("排查", "幂等", "接口", "代码", "开发", "数据库", "表格配置", "算法", "模型")
HARD_JOIN = re.compile(r"[；;。]\s*(?:同时|此外|并且)")
TECH_DETAILS = (
    "Python",
    "FastAPI",
    "SQL",
    "SQLite",
    "PostgreSQL",
    "RAG",
    "LLM",
    "SVR",
    "SFDGM-SVR",
    "LSTM",
    "PR-AUC",
    "ROC-AUC",
    "Optuna",
    "pandas",
    "PyTorch",
    "飞书多维表格",
    "幂等",
    "知识域",
    "只读工具",
    "逻辑回归",
    "类别加权",
)
CLICHES = ["赋能", "抓手", "闭环", "组合拳", "底层逻辑", "深度参与", "颗粒度对齐", "生态化", "矩阵"]
LOW_VALUE_PHRASES = [
    "体系化学习",
    "系统学习",
    "学习了",
    "理解了",
    "熟悉了",
    "结课证书",
    "口头反馈",
    "上传下达",
]
ENGLISH_STOP = set(
    "a an and are as at be by can for from have in is it of on or our that the this to "
    "we will with you your years year experience skills required preferred job responsibilities "
    "ability strong good work working etc using including familiar knowledge plus must able".split()
)
CHINESE_KEYWORDS = (
    "数据分析",
    "数据清洗",
    "数据处理",
    "数据挖掘",
    "数据建模",
    "数据可视化",
    "机器学习",
    "深度学习",
    "自然语言处理",
    "计算机视觉",
    "大模型",
    "智能体",
    "检索增强",
    "模型训练",
    "模型评估",
    "模型部署",
    "提示词",
    "微调",
    "算法",
    "后端",
    "前端",
    "数据库",
    "分布式",
    "高并发",
    "性能优化",
    "架构设计",
    "系统设计",
    "接口开发",
    "自动化",
    "单元测试",
    "软件测试",
    "工程化",
    "项目管理",
    "团队协作",
    "沟通能力",
    "问题解决",
    "业务分析",
    "需求分析",
    "实验设计",
    "科研",
    "统计学",
    "数学",
    "英语",
    "产品设计",
    "用户研究",
)
NUMBER = re.compile(
    r"(?<![a-zA-Z0-9_.])(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?"
    r"\s*(?:[%％]|亿|万|千|[kK](?![a-zA-Z])|ms\b|GB\b|MB\b|TB\b|毫秒|秒|分钟|小时|倍)?"
)


def plain(value):
    return re.sub(r"[*_`\s]", "", value)


def sanitize_markdown_formatting(text: str) -> str:
    """Repair malformed same-line bold markers, preserving literal code."""
    code_lines = {
        line
        for token in markdown.parse(text)
        if token.type in {"fence", "code_block"} and token.map
        for line in range(*token.map)
    }

    def repair(match):
        content = match[1].strip()
        return f"**{content}**" if content else match[0]

    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if index in code_lines:
            continue
        start = 0
        parts = []
        for code in INLINE_CODE.finditer(line):
            parts.extend((BOLD_SPAN.sub(repair, line[start : code.start()]), code[0]))
            start = code.end()
        parts.append(BOLD_SPAN.sub(repair, line[start:]))
        lines[index] = "".join(parts)
    return "".join(lines)


def resume_structure(text):
    """Read actual Markdown list items and their containing experience headings."""
    headings, bullets, pending = [], [], []
    section = None
    experience_heading = False
    for token in markdown.parse(text):
        if token.type == "heading_open" and token.level == 0 and token.tag in {"h1", "h2", "h3"}:
            section = None
            experience_heading = token.tag == "h3"
        elif token.type == "heading_close":
            experience_heading = False
        elif token.type == "list_item_open":
            pending.append([])
        elif token.type == "list_item_close":
            parts = pending.pop()
            if parts:
                bullets.append((section, "\n".join(parts)))
        elif token.type == "inline":
            if pending:
                pending[-1].append(token.content)
            elif experience_heading:
                section = token.content.strip()
                headings.append(section)
    return headings, bullets


def mixed_admin_and_technical(text):
    value = plain(text)
    return any(word in value for word in ADMIN_WORDS) and any(
        word in value for word in TECH_WORK_WORDS
    )


def hard_topic_join(text, sources):
    topics = {fact.get("topic") or fact.get("section") or "通用" for fact in sources}
    return len(topics) > 1 and bool(HARD_JOIN.search(plain(text)))


def check_selection(output, headings, valid_facts):
    errors = []
    sections = output.tailored_experiences
    retained = [section for section in sections if section.relevance_tier != "omit"]
    retained_headings = [section.section_heading for section in retained]
    ranks = [section.priority_rank for section in sections]
    if ranks != sorted(ranks):
        errors.append("tailored_experiences 必须按 priority_rank 从小到大排列（1 最优先）。")
    positions = [headings.index(title) for title in retained_headings if title in headings]
    if (
        not retained
        or len(positions) != len(retained)
        or positions != sorted(set(positions))
        or any(headings.count(title) != 1 for title in retained_headings)
    ):
        errors.append("正文至少保留一段经历；正文经历顺序和标题须与未略去的经历一致。")
    normalized_headings = {plain(heading) for heading in headings}
    for section in sections:
        if section.relevance_tier != "omit":
            continue
        titles = {section.section_heading}
        if section.experience_title not in retained_headings:
            titles.add(section.experience_title)
        if section.bullets or any(plain(title) in normalized_headings for title in titles):
            errors.append(f"已略去的经历 {section.experience_id} 必须无要点，且不能出现在正文。")

    used = {
        fact_id
        for section in retained
        for bullet in section.bullets
        for fact_id in bullet.source_fact_ids
    }
    omitted_facts = set()
    for item in output.dropped_facts:
        if item.fact_id not in valid_facts:
            errors.append(f"dropped_facts 引用了不存在的事实编号：{item.fact_id}。")
        if item.fact_id in used or item.fact_id in omitted_facts:
            errors.append(f"dropped_facts 不得重复或同时被正文引用：{item.fact_id}。")
        omitted_facts.add(item.fact_id)
    for item in output.jd_gap_matrix:
        if any(fact_id not in valid_facts for fact_id in item.evidence_fact_ids):
            errors.append("jd_gap_matrix 引用了不存在的事实编号。")
        if item.status == "true_gap" and item.evidence_fact_ids:
            errors.append("真实缺口没有已确认的匹配证据，evidence_fact_ids 必须为空。")
        if item.status != "true_gap" and not item.evidence_fact_ids:
            errors.append("已匹配和表达缺口都须引用已确认的事实。")
    return errors


def verify_tailoring_guardrails(output, valid_facts) -> list[str]:
    errors = []
    single = isinstance(output, SingleExperienceRewriteOutput)
    sections = [output] if single else output.tailored_experiences
    allowed_ids = {fact["experience_id"] for fact in valid_facts.values()}
    seen = set()
    body = output.markdown_block if single else output.full_resume_markdown
    headings, body_bullets = resume_structure(body)
    body_by_heading = {}
    for heading, text in body_bullets:
        body_by_heading.setdefault(heading, set()).add(plain(text))
    if FACT_ID.search(body):
        errors.append("简历正文残留事实编号，请移至 source_fact_ids。")
    if not single:
        errors.extend(check_selection(output, headings, valid_facts))
    if any(mixed_admin_and_technical(text) for _, text in body_bullets):
        errors.append("正文存在缝合要点：请拆开行政协调与技术开发或排障，舍弃无关事项。")
    for section in sections:
        exp_id = section.experience_id
        if exp_id not in allowed_ids or exp_id in seen:
            errors.append(f"经历 {exp_id} 未在所选事实中或重复出现。")
        seen.add(exp_id)
        titles = {
            f["experience_title"] for f in valid_facts.values() if f["experience_id"] == exp_id
        }
        if section.experience_title not in titles:
            errors.append(f"经历 {exp_id} 的标题与事实来源不符。")
        if not single and section.relevance_tier == "omit":
            continue
        if not section.bullets:
            errors.append(f"保留的经历 {exp_id} 至少需要一条要点。")
        heading = section.experience_title if single else section.section_heading
        visible = body_by_heading.get(heading, set())
        if visible - {plain(bullet.bullet_text) for bullet in section.bullets}:
            errors.append(f"经历 {exp_id} 的正文含有未建立引用的要点。")
        for index, bullet in enumerate(section.bullets, 1):
            sources = []
            if not bullet.source_fact_ids:
                errors.append(f"经历 {exp_id} 要点 {index} 缺少 source_fact_ids。")
            for fact_id in bullet.source_fact_ids:
                fact = valid_facts.get(fact_id)
                if not fact:
                    errors.append(f"经历 {exp_id} 要点 {index} 引用了不存在的事实编号。")
                elif fact["experience_id"] != exp_id:
                    errors.append(f"经历 {exp_id} 要点 {index} 引用了其他经历的事实。")
                else:
                    sources.append(fact)
            if FACT_ID.search(bullet.bullet_text):
                errors.append(f"经历 {exp_id} 要点 {index} 残留事实编号。")
            if mixed_admin_and_technical(bullet.bullet_text) or hard_topic_join(
                bullet.bullet_text, sources
            ):
                errors.append(
                    f"经历 {exp_id} 要点 {index} 疑似缝合不同主题，请拆分或只保留一个事件。"
                )
            if plain(bullet.bullet_text) not in visible:
                errors.append(f"经历 {exp_id} 要点 {index} 未出现在正文对应的经历下。")
    if single:
        all_headings = re.findall(r"^#{1,6}\s+(.+)$", body, re.MULTILINE)
        if all_headings != [output.experience_title] or not body.startswith("### "):
            errors.append("单段正文必须且只能包含 ### 原始经历标题 和无序列表。")
        if len(body_bullets) != len(output.bullets):
            errors.append("单段正文的列表数量须与 bullets 一致。")
        if any(
            line.strip() and not re.match(r"^(?:### |\s*-\s+)", line) for line in body.splitlines()
        ):
            errors.append("单段正文不能夹带未建立引用的额外段落。")
    return list(dict.fromkeys(errors))[:30]


def extract_jd_keywords(jd_text):
    words = []
    for word in re.findall(
        r"(?<![a-zA-Z0-9])(?:C\+\+|C#|\.NET|[a-zA-Z][a-zA-Z0-9]*(?:[.-][a-zA-Z0-9]+)*)", jd_text
    ):
        if word.casefold() not in ENGLISH_STOP and len(word) > 1:
            words.append(word)
    words.extend(word for word in CHINESE_KEYWORDS if word in jd_text)
    # Repeated short Chinese phrases supplement the small domain vocabulary.
    counts = Counter(re.findall(r"[\u4e00-\u9fff]{2,6}", jd_text))
    stop = {
        "岗位职责",
        "任职要求",
        "优先考虑",
        "工作内容",
        "相关经验",
        "工作经验",
        "具有",
        "熟悉",
        "掌握",
    }
    words.extend(w for w, count in counts.items() if count >= 2 and w not in stop)
    seen = set()
    return [w for w in words if not (w.casefold() in seen or seen.add(w.casefold()))][:60]


def keyword_present(keyword, text):
    if re.search(r"[a-zA-Z]", keyword):
        return bool(
            re.search(
                r"(?<![a-zA-Z0-9])" + re.escape(keyword) + r"(?![a-zA-Z0-9])", text, re.IGNORECASE
            )
        )
    return keyword in text


def quantitative_tokens(text):
    # Ignore Markdown ordered-list numbers and links, and calendar years. A token
    # match checks only numeric provenance; equal numbers can describe different things.
    text = re.sub(r"(?m)^\s*\d+[.)]\s+", "", text)
    text = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+", "", text)
    found = {}
    for match in NUMBER.finditer(text):
        token = match.group().strip().replace("，", ",").replace("％", "%")
        # A four-digit token is ignored only when it is explicitly a calendar year.
        after = text[match.end() : match.end() + 2]
        if re.fullmatch(r"(?:19|20)\d{2}", token) and "年" in after:
            continue
        normalized = re.sub(r"[,\s]", "", token).casefold()
        numeric = re.fullmatch(r"(\d+(?:\.\d+)?)([万亿千k]?)", normalized)
        if numeric:
            scale = {"": 1, "千": 1000, "k": 1000, "万": 10000, "亿": 100000000}[numeric[2]]
            normalized = format(Decimal(numeric[1]) * scale, "f")
            if "." in normalized:
                normalized = normalized.rstrip("0").rstrip(".")
        found[normalized] = token
    return found


def resume_metrics(value):
    """Count visible content, excluding Markdown syntax and link destinations."""
    lines = []
    for token in markdown.parse(value):
        if token.type == "inline":
            text = "".join(
                child.content if child.type not in {"softbreak", "hardbreak"} else "\n"
                for child in token.children or []
                if child.type in {"text", "code_inline", "image", "softbreak", "hardbreak"}
            )
            lines.extend(line for line in text.splitlines() if line.strip())
        elif token.type in {"fence", "code_block"}:
            lines.extend(line for line in token.content.splitlines() if line.strip())
    return len(re.sub(r"\s", "", "".join(lines))), len(lines)


def evaluate_resume(
    jd_text, resume_markdown, valid_facts, profile, tailoring_output=None, layout_density="standard"
):
    issues = []

    def issue(severity, dimension, message, suggestion):
        issues.append(
            EvalIssue(
                severity=severity, dimension=dimension, message=message, suggestion=suggestion
            )
        )

    keywords = extract_jd_keywords(jd_text)
    hit = [word for word in keywords if keyword_present(word, resume_markdown)]
    missing = [word for word in keywords if word not in hit]
    jd_score = round(100 * len(hit) / len(keywords)) if keywords else 0
    if not keywords:
        issue(
            "info",
            "JD匹配度",
            "没有可识别的 JD 核心关键词，匹配度暂记 0 分。",
            "补充明确的岗位描述后重新评估。",
        )
    elif missing:
        issue(
            "info",
            "JD匹配度",
            "尚未覆盖：" + "、".join(missing[:12]),
            "仅补充有真实经历或档案支持的关键词，缺失能力如实保留。",
        )

    body_matches = tailoring_output is not None and (
        getattr(tailoring_output, "full_resume_markdown", None) == resume_markdown
        or getattr(tailoring_output, "markdown_block", None) == resume_markdown
    )
    citation_passed = body_matches and not verify_tailoring_guardrails(
        tailoring_output, valid_facts
    )
    faithfulness = 100 if citation_passed else 70
    if not citation_passed:
        issue(
            "info",
            "事实忠实度",
            "当前正文没有匹配且有效的逐句引用记录，事实忠实度从 70 分起评。",
            "可生成定制结果以建立引用；手动修改后请对照原始事实核实。",
        )
        if tailoring_output is not None and body_matches:
            faithfulness = 30
            issue(
                "warning",
                "事实忠实度",
                "事实引用校验未通过。",
                "修正无效引用并重新生成，不能将编号存在视为语义真实。",
            )
    if FACT_ID.search(resume_markdown):
        faithfulness -= 15
        issue(
            "warning",
            "事实忠实度",
            "正文中残留事实编号。",
            "将编号移出简历正文，保留在溯源面板中。",
        )
    source_text = "\n".join([f["text"] for f in valid_facts.values()] + list(profile.values()))
    source_numbers = quantitative_tokens(source_text)
    unknown = [
        token
        for key, token in quantitative_tokens(resume_markdown).items()
        if key not in source_numbers
    ]
    if unknown:
        faithfulness -= min(45, len(unknown) * 15)
        issue(
            "warning",
            "事实忠实度",
            "发现未登记的疑似量化数字：" + "、".join(unknown[:20]),
            "对照证据核实并补录公共经历或个人档案。相同数字也需人工核实含义和单位。",
        )

    cliches = [word for word in CLICHES if word in resume_markdown]
    impact = 100 - len(cliches) * 10
    if cliches:
        issue(
            "warning",
            "表达含金量",
            "发现可能空泛的表达：" + "、".join(cliches),
            "换成具体行动、方法与结果；矩阵等技术术语请结合上下文判断。",
        )
    density = normalize_density(layout_density)
    preset = LAYOUT_PRESETS[density]
    char_count, line_count = resume_metrics(resume_markdown)
    if char_count > preset["warning_chars"] or line_count > preset["warning_lines"]:
        issue(
            "warning",
            "表达含金量",
            f"当前正文偏长（约 {char_count} 字、{line_count} 行），可能超出 A4 单页。",
            "建议删减低价值描述或切换至「紧凑」排版密度；请查看 PDF 预览确认实际页数。"
            if density != "compact"
            else "已使用紧凑密度，建议继续删减低价值描述，保留核心成果。",
        )
    low_value = [word for word in LOW_VALUE_PHRASES if word in resume_markdown]
    if low_value:
        impact -= min(40, 8 * len(low_value))
        issue(
            "warning",
            "表达含金量",
            "发现学生腔或低价值描述：" + "、".join(low_value),
            "改写为真实交付物、具体动作与量化结果；删去课程证书、主观反馈和无关杂务。",
        )
    _, list_items = resume_structure(resume_markdown)
    bullets = [text for _, text in list_items]
    mixed = {plain(bullet): bullet for bullet in bullets if mixed_admin_and_technical(bullet)}
    if tailoring_output is not None:
        sections = (
            [tailoring_output]
            if isinstance(tailoring_output, SingleExperienceRewriteOutput)
            else tailoring_output.tailored_experiences
        )
        visible_bullets = {plain(bullet) for bullet in bullets}
        for section in sections:
            for bullet in section.bullets:
                key = plain(bullet.bullet_text)
                if key not in visible_bullets:
                    continue
                sources = [
                    valid_facts[fact_id]
                    for fact_id in bullet.source_fact_ids
                    if fact_id in valid_facts
                ]
                if hard_topic_join(bullet.bullet_text, sources):
                    mixed.setdefault(key, bullet.bullet_text)
                source = "\n".join(fact["text"] for fact in sources)
                details = [term for term in TECH_DETAILS if keyword_present(term, source)]
                if len(details) >= 2 and not any(
                    keyword_present(term, bullet.bullet_text) for term in details
                ):
                    issue(
                        "info",
                        "表达含金量",
                        f"要点「{bullet.bullet_text[:56]}」过于抽象，流失了源事实中的具体实现细节。",
                        f"对照事实保留相关工具或机制，如{'、'.join(details[:4])}。",
                    )
    for bullet in mixed.values():
        issue(
            "warning",
            "表达含金量",
            f"疑似缝合不同性质的工作：「{bullet[:72]}」",
            "每条聚焦一个主题，拆开独立的工作；与岗位无关的行政杂务可直接删去。",
        )
    bold_bullets = sum(bool(re.search(r"\*\*[^*\n]+\*\*", bullet)) for bullet in bullets)
    if bullets and bold_bullets / len(bullets) < 0.3:
        issue(
            "info",
            "表达含金量",
            f"仅 {bold_bullets}/{len(bullets)} 条要点有加粗锚点，扫读重点不明显。",
            "使用「句首小标题自动加粗」突出每条 4～8 字核心小标题，避免整句加粗。",
        )
    overbold_bullets = sum(len(re.findall(r"\*\*[^*\n]+\*\*", bullet)) > 3 for bullet in bullets)
    if overbold_bullets:
        issue(
            "info",
            "表达含金量",
            f"有 {overbold_bullets} 条要点单条加粗超过 3 处，视觉重点过于分散。",
            "建议仅保留句首 4～8 字小标题加粗（句中最多点缀 1 处核心量化结果），去掉普通技术词的零碎加粗。",
        )
    quantified = sum(bool(quantitative_tokens(bullet)) for bullet in bullets)
    if not bullets:
        impact -= 30
        issue(
            "info", "表达含金量", "未发现列表形式的简历要点。", "将具体行动和结果整理为简洁的列表。"
        )
    elif quantified / len(bullets) < 0.4:
        impact -= 20
        issue(
            "info",
            "表达含金量",
            f"{len(bullets)} 条要点中 {quantified} 条包含数字指标。",
            "有证据时补充规模、效果或对比数据；无数据时说明交付物，不编造数字。",
        )
    if not resume_markdown.strip():
        faithfulness = impact = 0
        issue("warning", "表达含金量", "简历正文为空。", "先填写或生成正文后再评估。")
    faithfulness, impact = max(0, faithfulness), max(0, impact)
    overall = int(
        (
            Decimal(faithfulness) * Decimal("0.45")
            + Decimal(jd_score) * Decimal("0.35")
            + Decimal(impact) * Decimal("0.20")
        ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    return ResumeEvalReport(
        faithfulness_score=faithfulness,
        jd_alignment_score=jd_score,
        impact_score=impact,
        overall_score=overall,
        citation_check_passed=bool(citation_passed),
        hit_keywords=hit,
        missing_keywords=missing,
        cliche_words_found=cliches,
        issues=issues,
        evaluated_at=datetime.now(UTC).isoformat(),
    )
