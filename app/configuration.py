"""Local, single-user memory defaults and validated settings contracts."""

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_WRITING_RULES = (
    "1. 严格遵循 STAR 原则（背景、任务、行动、结果），句首优先使用具体动作动词；\n"
    "2. 优先保留真实的量化指标、实验对比数据与技术栈名称；\n"
    "3. 严禁使用‘赋能、抓手、闭环、深度参与’等空洞套话；\n"
    "4. 严守事实边界：原始材料与经历中未提及的技能或数据绝不编造。"
)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    full_name: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=320)
    location_or_target: str = Field(default="", max_length=500)
    education_markdown: str = Field(default="", max_length=10000)
    skills_markdown: str = Field(default="", max_length=10000)
    honors_markdown: str = Field(default="", max_length=10000)


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    llm_provider: str = Field(default="deepseek", min_length=1, max_length=50)
    llm_base_url: str = Field(default="https://api.deepseek.com/v1", max_length=1000)
    llm_api_key: str = Field(default="", max_length=4096)
    llm_model: str = Field(default="deepseek-chat", min_length=1, max_length=200)
    profile: Profile = Field(default_factory=Profile)
    writing_rules: str = Field(default=DEFAULT_WRITING_RULES, max_length=10000)
