"""Shared A4 density presets and deterministic writing budgets."""

from typing import Literal

LayoutDensity = Literal["relaxed", "standard", "compact"]
LAYOUT_PRESETS = {
    "relaxed": {
        "font_size": 10.5,
        "line_height": 1.55,
        "margin_mm": 15,
        "paragraph_after": 5,
        "section_before": 10,
        "section_after": 5,
        "entry_before": 6,
        "target_chars": (750, 950),
        "warning_chars": 1000,
        "warning_lines": 43,
    },
    "standard": {
        "font_size": 9.8,
        "line_height": 1.45,
        "margin_mm": 13,
        "paragraph_after": 4,
        "section_before": 8,
        "section_after": 4,
        "entry_before": 4,
        "target_chars": (900, 1150),
        "warning_chars": 1220,
        "warning_lines": 49,
    },
    "compact": {
        "font_size": 9.0,
        "line_height": 1.34,
        "margin_mm": 10.5,
        "paragraph_after": 2,
        "section_before": 5,
        "section_after": 2,
        "entry_before": 3,
        "target_chars": (1050, 1300),
        "warning_chars": 1380,
        "warning_lines": 59,
    },
}


def normalize_density(value):
    return value if value in LAYOUT_PRESETS else "standard"


def page_budget(experience_count, layout_density="standard"):
    density = normalize_density(layout_density)
    if experience_count <= 2:
        limits = {"core": 4, "supporting": 4, "brief": 2}
        allocation = "每段核心或辅助经历建议 3～4 条要点；弱相关及课程训练营压缩为 1～2 条。"
    elif experience_count == 3:
        limits = {"core": 3, "supporting": 3, "brief": 2}
        allocation = "core 最多 3 条，supporting 最多 2～3 条，brief 最多 1～2 条。"
    else:
        limits = {"core": 3, "supporting": 2, "brief": 1, "omit": 0}
        allocation = (
            "勾选至少 4 段且存在明显弱相关经历时，优先纵切：弱相关设为 brief，只保留 1 条"
            "最有说服力的交付物，或设为 omit 直接略去。把篇幅留给 core 的具体实现和量化成果；"
            "不要为了保留全部经历而把核心项目压成摘要。"
        )
    return {
        "layout_density": density,
        "experience_count": experience_count,
        "resume_target_chars": list(LAYOUT_PRESETS[density]["target_chars"]),
        "bullet_target_chars": [40, 80],
        "max_bullets_by_tier": limits,
        "allocation": allocation,
        "principle": "A4 单页为总预算；为抬头、教育、技能留空间，少于预算无需凑字，无事实不扩写。",
    }
