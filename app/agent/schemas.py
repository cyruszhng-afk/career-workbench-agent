"""Contracts for input facts and locally validated model output."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.layout import LayoutDensity


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class FollowUpQuestion(Contract):
    aspect: str = Field(min_length=1, max_length=200, description="缺失信息维度")
    question: str = Field(min_length=1, max_length=1000, description="向用户提出的具体追问")
    placeholder: str = Field(min_length=1, max_length=500, description="简短填写提示，不代替事实")


class SupplementaryAnswer(Contract):
    question: str = Field(min_length=1, max_length=1000)
    answer: str = Field(min_length=1, max_length=3000)


class ExperienceIntakeOutput(Contract):
    title_suggestion: str = Field(min_length=1, max_length=200, description="精炼的经历名称建议")
    category_suggestion: Literal["实习", "项目", "科研", "比赛"]
    is_sufficient: bool = Field(
        default=True,
        description="当前经历的核心事实（背景/任务、核心动作/技术栈、主要结果/指标）是否已达到可写进简历的完整度",
    )
    structured_star_markdown: str = Field(
        min_length=1, max_length=50000, description="标准 STAR 正文"
    )
    completeness_note: str = Field(min_length=1, max_length=1000, description="客观说明事实完整度")
    follow_up_questions: list[FollowUpQuestion] = Field(
        default_factory=list,
        max_length=2,
        description="最多 0～2 个高价值问题；若 is_sufficient 为 true 必须为空列表",
    )

    @model_validator(mode="after")
    def sufficient_experience_has_no_questions(self):
        if self.is_sufficient and self.follow_up_questions:
            raise ValueError("经历已达到可写入简历的完整度时不得提出追问")
        return self

    @field_validator("structured_star_markdown")
    @classmethod
    def validate_star(cls, value):
        headings = re.findall(r"^##\s+(.+?)\s*$", value, flags=re.MULTILINE)
        if headings != ["背景", "任务", "行动", "结果"]:
            raise ValueError("必须依次包含且只包含 ## 背景、## 任务、## 行动、## 结果 四个二级标题")
        return value


class MaterialContext(Contract):
    id: int
    filename: str
    content_text: str
    truncated: bool


class IntakeContext(Contract):
    title: str
    category: str
    draft_markdown: str
    materials: list[MaterialContext]
    supplementary_answers: list[SupplementaryAnswer]
    writing_rules: str
    profile: dict[str, str]
    user_instruction: str = ""


class TailoredBullet(Contract):
    bullet_text: str = Field(
        min_length=1,
        max_length=3000,
        description="含 Markdown 加粗锚点的要点，不含列表前缀或事实编号",
    )
    source_fact_ids: list[str] = Field(max_length=100, description="支撑此要点的真实原子事实 ID")
    matched_jd_keywords: list[str] = Field(max_length=50, description="命中的 JD 关键词")


class TailoredExperienceSection(Contract):
    experience_id: int = Field(ge=1)
    experience_title: str = Field(min_length=1, max_length=200)
    section_heading: str = Field(min_length=1, max_length=300)
    relevance_tier: Literal["core", "supporting", "brief"] = Field(
        default="supporting", description="相对当前 JD 的篇幅等级：核心展开、辅助佐证或弱相关压缩"
    )
    priority_rank: int = Field(default=1, ge=1, description="展示优先级，1 为最优先展示")
    rationale: str = Field(default="", max_length=2000, description="排序理由及裁剪的低价值细节")
    bullets: list[TailoredBullet] = Field(min_length=1, max_length=20)


class SkillGapItem(Contract):
    missing_skill: str = Field(min_length=1, max_length=200)
    jd_requirement: str = Field(min_length=1, max_length=1000)
    transferable_hint: str = Field(min_length=1, max_length=1000)


class ResumeTailoringOutput(Contract):
    strategy_summary: str = Field(min_length=1, max_length=3000)
    tailored_experiences: list[TailoredExperienceSection] = Field(min_length=1, max_length=200)
    skill_gaps: list[SkillGapItem] = Field(max_length=30)
    full_resume_markdown: str = Field(min_length=1, max_length=100000)


class SingleExperienceRewriteOutput(Contract):
    experience_id: int = Field(ge=1)
    experience_title: str = Field(min_length=1, max_length=200)
    rewrite_note: str = Field(min_length=1, max_length=2000)
    bullets: list[TailoredBullet] = Field(min_length=1, max_length=20)
    markdown_block: str = Field(min_length=1, max_length=30000)


class EvalIssue(Contract):
    severity: Literal["warning", "info"]
    dimension: Literal["事实忠实度", "JD匹配度", "表达含金量"]
    message: str
    suggestion: str


class ResumeEvalReport(Contract):
    faithfulness_score: int = Field(ge=0, le=100)
    jd_alignment_score: int = Field(ge=0, le=100)
    impact_score: int = Field(ge=0, le=100)
    overall_score: int = Field(ge=0, le=100)
    citation_check_passed: bool
    hit_keywords: list[str]
    missing_keywords: list[str]
    cliche_words_found: list[str]
    issues: list[EvalIssue]
    evaluated_at: str


class TailoringContext(Contract):
    company: str
    position: str
    jd_text: str
    current_resume_markdown: str
    user_instruction: str
    selected_experiences: list[dict]
    valid_facts: dict[str, dict]
    profile: dict[str, str]
    writing_rules: str
    layout_density: LayoutDensity = "standard"
    page_budget: dict = Field(default_factory=dict)
