"""Run from the repo root: python -m examples.seed. Never overwrites existing data."""

import argparse
from pathlib import Path

from app.database import Database
from app.services import Store

RESUME = """# 林同学
计算机硕士 · demo@example.com

## 教育背景
示例大学 / 计算机技术 / 硕士在读

## 项目经历
### 校园数据分析工具
- 使用 **Python、pandas** 编写数据清洗脚本，统一报名数据的统计口径。
- 使用 SQLite 保存处理结果，交付可重复运行的分析脚本与说明。

### 文献阅读与检索助手
- 负责整理研究资料，为文献添加主题标签和可追溯的摘要笔记。
- 实现本地关键词检索，维护检索示例与使用说明。

## 专业技能
Python · SQLite · Git · 自动化测试
"""

EXPERIENCES = [
    {
        "title": "校园数据分析工具（演示）",
        "category": "项目",
        "content_markdown": """## 背景
校园活动报名数据分散，统计口径不一致。

## 任务
负责整理报名数据并提供可复用的分析结果。

## 行动
- 使用 Python、pandas 编写数据清洗脚本。
- 使用 SQLite 保存结果，编写接口与测试。

## 结果
交付可重复运行的分析脚本与使用说明。""",
    },
    {
        "title": "文献阅读与检索助手（演示）",
        "category": "科研",
        "content_markdown": """## 背景
课题组资料分散，阅读笔记难以复用。

## 任务
整理文献内容和实验记录，方便后续查阅。

## 行动
- 为文献添加主题标签，记录来源与实验细节。
- 使用 Python 实现本地关键词检索。

## 结果
形成有来源的阅读笔记，并交付可运行的检索工具。""",
    },
    {
        "title": "校园产品设计竞赛（演示）",
        "category": "比赛",
        "content_markdown": """## 背景
参赛团队需要明确校园信息服务的实际需求。

## 任务
负责梳理访谈记录与产品流程。

## 行动
- 整理访谈内容，归纳关键问题。
- 绘制低保真界面并记录试用反馈。

## 结果
交付产品原型与项目说明文档。""",
    },
]


def seed(path: Path):
    # Exclusive creation protects both personal databases and previous demo runs.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb"):
        pass
    database = Database(path)
    database.initialize()
    store = Store(database)
    experiences = [store.save_experience(item) for item in EXPERIENCES]
    jobs = [
        (
            "青禾科技（演示）",
            "Python 开发实习生",
            "熟悉 Python、SQLite 和 Git，能编写接口与自动化测试。",
        ),
        (
            "知序实验室（演示）",
            "AI 应用研发实习生",
            "参与 AI 应用原型开发，能够整理资料、实现检索并编写技术文档。",
        ),
        (
            "远山数据（演示）",
            "数据分析实习生",
            "使用 Python 和 SQL 清洗数据，形成清晰可复用的分析结论。",
        ),
    ]
    for index, (company, position, jd_text) in enumerate(jobs):
        w = store.create_workspace(company, position, jd_text)
        w = store.save_workspace(
            w["id"],
            {
                "company": company,
                "position": position,
                "jd_text": jd_text,
                "resume_markdown": RESUME,
                "experience_ids": [experiences[0]["id"], experiences[1]["id"]],
                "expected_updated_at": w["updated_at"],
            },
        )
        if index == 0:
            store.submit(w["id"], w["updated_at"])
    first = experiences[0]
    store.save_experience(
        {
            **first,
            "expected_version": first["version"],
            "content_markdown": first["content_markdown"]
            + "\n\n补充事实：为异常输入增加校验和测试。",
        },
        first["id"],
    )


def main():
    parser = argparse.ArgumentParser(description="生成独立的虚构演示数据库，不覆盖已有文件。")
    parser.add_argument("--database", type=Path, default=Path("data/demo.sqlite3"))
    args = parser.parse_args()
    try:
        seed(args.database)
    except FileExistsError:
        parser.exit(1, "目标数据库已存在，未修改任何内容。请使用新的 --database 路径。\n")
    print(f"演示数据库已创建：{args.database}")
    print("启动时将 CAREER_WORKBENCH_DB 设置为该路径。")


if __name__ == "__main__":
    main()
