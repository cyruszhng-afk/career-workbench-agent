"""Local citation checks and transparent heuristics, not a semantic truth judge."""

import re
from collections import Counter
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.agent.schemas import EvalIssue, ResumeEvalReport, SingleExperienceRewriteOutput
from app.layout import LAYOUT_PRESETS, normalize_density
from app.rendering import markdown

FACT_ID = re.compile(r"EXP\d+_F\d+", re.IGNORECASE)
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


def verify_tailoring_guardrails(output, valid_facts) -> list[str]:
    errors = []
    single = isinstance(output, SingleExperienceRewriteOutput)
    sections = [output] if single else output.tailored_experiences
    allowed_ids = {fact["experience_id"] for fact in valid_facts.values()}
    seen = set()
    markdown = output.markdown_block if single else output.full_resume_markdown
    body_bullets = [plain(text) for text in re.findall(r"(?m)^\s*-\s+(.+)$", markdown)]
    if FACT_ID.search(markdown):
        errors.append("简历正文残留事实编号，请移至 source_fact_ids。")
    if not single:
        ranks = [section.priority_rank for section in sections]
        if ranks != sorted(ranks):
            errors.append("tailored_experiences 必须按 priority_rank 从小到大排列（1 最优先）。")
        body_headings = re.findall(r"(?m)^###\s+(.+?)\s*$", markdown)
        section_headings = [section.section_heading for section in sections]
        positions = [body_headings.index(h) for h in section_headings if h in body_headings]
        if len(positions) != len(sections) or positions != sorted(positions):
            errors.append("正文经历顺序须与 tailored_experiences 的优先级顺序一致。")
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
        for index, bullet in enumerate(section.bullets, 1):
            if not bullet.source_fact_ids:
                errors.append(f"经历 {exp_id} 要点 {index} 缺少 source_fact_ids。")
            for fact_id in bullet.source_fact_ids:
                fact = valid_facts.get(fact_id)
                if not fact:
                    errors.append(f"经历 {exp_id} 要点 {index} 引用了不存在的事实编号。")
                elif fact["experience_id"] != exp_id:
                    errors.append(f"经历 {exp_id} 要点 {index} 引用了其他经历的事实。")
            if FACT_ID.search(bullet.bullet_text):
                errors.append(f"经历 {exp_id} 要点 {index} 残留事实编号。")
            # Prevent a model from returning a valid trace for an unrelated body.
            if plain(bullet.bullet_text) not in body_bullets:
                errors.append(f"经历 {exp_id} 要点 {index} 未出现在正文中。")
    if single:
        headings = re.findall(r"^#{1,6}\s+(.+)$", markdown, re.MULTILINE)
        if headings != [output.experience_title] or not markdown.startswith("### "):
            errors.append("单段正文必须且只能包含 ### 原始经历标题 和无序列表。")
        if len(re.findall(r"^\s*-\s+", markdown, re.MULTILINE)) != len(output.bullets):
            errors.append("单段正文的列表数量须与 bullets 一致。")
        if any(
            line.strip() and not re.match(r"^(?:### |\s*-\s+)", line)
            for line in markdown.splitlines()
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
            "建议删减低价值描述或切换至「紧凑」排版密度；网页为估算，实际以 PDF 导出为准。"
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
    bullets = re.findall(r"(?m)^\s*[-*+]\s+(.+)$", resume_markdown)
    bold_bullets = sum(bool(re.search(r"\*\*[^*\n]+\*\*", bullet)) for bullet in bullets)
    if bullets and bold_bullets / len(bullets) < 0.3:
        issue(
            "info",
            "表达含金量",
            f"仅 {bold_bullets}/{len(bullets)} 条要点有加粗锚点，扫读重点不明显。",
            "使用「句首小标题自动加粗」或智能亮点胶囊，突出核心动作、技术与关键数字，避免整句加粗。",
        )
    quantified = sum(bool(quantitative_tokens(bullet)) for bullet in bullets)
    if not bullets:
        impact -= 30
        issue(
            "info", "表达含金量", "未发现 - 开头的简历要点。", "将具体行动和结果整理为简洁的列表。"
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
