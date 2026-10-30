# Career Workbench Agent

[![Checks](https://github.com/cyruszhng-afk/career-workbench-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/cyruszhng-afk/career-workbench-agent/actions/workflows/ci.yml)

基于 Python 的 AI 求职工作台，以个人经历管理为基础，围绕不同岗位制作简历和准备面试。

这个项目首先解决个人求职中的实际问题：持续整理项目、科研、比赛和实习经历，为不同岗位分别维护申请资料，并保留实际投递的版本。同时积累可展示的产品设计、Python 开发和 Agent 工程实践。

## 当前进度

**第一阶段基础工作台已实现，可以在本机浏览器使用。** 当前不依赖模型 API；经历采编、AI 简历定制、评估和面试功能在后续阶段开发。

- 公共经历增删改查、归档恢复与内容版本号。
- 独立岗位空间、JD 录入、经历引用及历史内容副本。
- Markdown 手动编辑与实时预览，支持 `⌘/Ctrl + S` 保存。
- 经历更新提醒，主动同步材料，保留手动编辑的简历正文。
- 投递时冻结简历、JD 和引用内容，已投递版本只读。
- 固定 A4 单页 PDF 导出，嵌入开源中文字体；超长时提示精简，不截断正文。

![岗位简历工作台，使用虚构演示数据](docs/screenshots/studio.png)

## 快速启动

需要 Python 3.11 及以上，推荐 Python 3.12。以下命令适用于 macOS / Linux。

获取项目；已经在本地项目目录中时跳过：

```bash
git clone https://github.com/cyruszhng-afk/career-workbench-agent.git
cd career-workbench-agent
```

推荐使用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 按锁文件安装。已有 Python 3.12 时，也可以先用它安装 uv：

```bash
python3.12 -m pip install --user uv==0.13.6
uv sync --locked --extra dev --python 3.12
uv run --locked --extra dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000>。首次启动会自动创建空的 `data/workbench.sqlite3`；关闭终端中的服务可按 `Ctrl + C`，再次启动后数据仍在。更换端口时，同时调整浏览器地址。

如果使用 pip 和 venv：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

pip 的上述安装方式按 `pyproject.toml` 的版本范围解析依赖；需要与已验证版本完全一致时使用 uv 和 `uv.lock`。已经安装好依赖后，也可以直接使用 `.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000` 启动。

## 先体验虚构演示数据

演示数据使用独立文件，包含三段经历、三个岗位、草稿更新提醒和已冻结版本：

```bash
uv run --locked --extra dev python -m examples.seed
CAREER_WORKBENCH_DB=data/demo.sqlite3 uv run --locked --extra dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

如果已经运行个人工作台，先停止原服务，或者为演示服务改用 `--port 8001`。使用 pip 环境时，将 `uv run --locked --extra dev python` 替换为 `python`，将第二行的 `uv run --locked --extra dev uvicorn` 替换为 `python -m uvicorn`。

脚本不会覆盖已有文件。再次生成时请指定新路径，例如 `python -m examples.seed --database data/demo-new.sqlite3`，启动时将 `CAREER_WORKBENCH_DB` 指向同一路径。截图和示例中的公司、学校及个人信息均为虚构。

## 使用流程

1. 在「公共经历库」新增经历，用 STAR 梳理背景、任务、行动和结果。
2. 在「岗位申请」创建岗位，填写公司、岗位及 JD。
3. 勾选经历，在编辑区整理完整简历；点击「保存草稿」保存正文与引用。
4. 经历有新版本时，点击「同步材料」更新该岗位的参考内容，再按需手动调整正文。
5. 检查简历后导出 PDF；「标记已投递」只记录投递并冻结版本，不会替你向招聘网站投递。

公共经历更新只产生提醒，不自动改写岗位简历。投递冻结时保留该岗位实际引用的版本；即使它落后于公共库，也不会被自动替换。已投递版本不能撤销、编辑或删除；需要继续修改时新建一个岗位空间。

正文支持标题、段落、列表、基础强调、代码和链接文本。PDF 使用固定模板，不提供图片或复杂版式；部分 emoji 等字体未覆盖的字符会明确提示移除。网页预览关闭原始 HTML 和图片加载，链接在 PDF 中以文字呈现。

## 数据与配置

个人数据保存在运行机器上。默认路径是项目目录中的 `data/workbench.sqlite3`；环境变量 `CAREER_WORKBENCH_DB` 可以指定其他数据库文件。相对路径相对于启动命令所在目录。

- 应用面向本机单人使用，默认绑定 `127.0.0.1`，没有账号系统。
- `data/`、本地数据库、`.env`、密钥和缓存已被 `.gitignore` 排除。
- 真实简历、论文、笔记及导出结果请放在 `data/` 等被忽略的目录；公开示例放在 `examples/`。
- 备份时先停止服务，再复制数据库文件。重新放回原路径或通过环境变量指定即可恢复。
- 不会自动读取 `.env` 文件；目前只需通过 shell 传入数据库路径，无需模型密钥。

## 技术与结构

Python + FastAPI + Jinja2 + 少量 JavaScript，SQLite 使用标准库 `sqlite3`。Markdown 使用 `markdown-it-py`，PDF 使用 ReportLab 和随应用分发的 Noto Sans SC 字体。

```text
app/
  database.py       # 四张核心表、约束和事务
  services.py       # 版本、引用同步、岗位隔离和投递冻结
  main.py           # 页面、JSON API 和本地请求检查
  rendering.py      # Markdown 渲染
  pdf_export.py     # 固定模板与单页校验
  templates/        # 中文界面
  static/           # CSS 和 JavaScript
  fonts/            # PDF 字体及许可证
examples/seed.py    # 独立的虚构演示数据
tests/             # 核心规则、接口、PDF 与重启验证
docs/              # MVP 约定、验收说明和截图
uv.lock            # 跨平台依赖锁文件
```

数据规则及第一阶段范围见 [MVP 开发约定](docs/mvp.md)，验证记录见 [验收说明](docs/verification.md)，阶段变更见 [更新记录](CHANGELOG.md)。

## 开发验证

```bash
uv run --locked --extra dev ruff check .
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev pytest -q
```

使用已激活的 pip 虚拟环境时，可直接运行 `ruff check .`、`ruff format --check .` 和 `pytest -q`。测试使用临时数据库，不修改个人或演示数据。第一阶段已通过 GitHub Actions 在 Ubuntu / Python 3.11、3.12 上的依赖安装、代码检查和测试，具体记录见 [验收说明](docs/verification.md#github-远程验证)。后续提交的状态以本页检查入口和仓库 Actions 页面为准。

## 后续路线

| 阶段 | 交付范围 | 状态 |
| --- | --- | --- |
| 一：基础工作台 | 经历版本、岗位隔离、Markdown 编辑、引用提醒、投递快照、PDF 导出 | 已实现，待个人试用反馈 |
| 二：AI 核心闭环 | 经历采编追问、简历定制、来源事实关联、质量评估 | 待开发 |
| 三：面试与记忆 | 围绕投递快照练习面试、材料检索、记忆提示和经历写回 | 待开发 |
| 四：可靠性与体验 | 真实流程验证、模型输出容错和体验打磨 | 待开发 |

代码开源许可证尚未选定。随应用分发的字体遵循 [SIL Open Font License 1.1](app/fonts/OFL.txt)，来源说明见 [字体说明](app/fonts/README.md)。
