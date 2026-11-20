# Career Workbench Agent

[![Checks](https://github.com/cyruszhng-afk/career-workbench-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/cyruszhng-afk/career-workbench-agent/actions/workflows/ci.yml)

基于 Python 的 AI 求职工作台，以个人经历管理为基础，围绕不同岗位制作简历和准备面试。

这个项目首先解决个人求职中的实际问题：持续整理项目、科研、比赛和实习经历，为不同岗位分别维护申请资料，并保留实际投递的版本。同时积累可展示的产品设计、Python 开发和 Agent 工程实践。

## 当前进度

**第一阶段及第二阶段 A / B 已实现，可以在本机浏览器使用。** 已支持个人档案、材料挂载、经历采编追问和岗位简历定制；手动功能与规则评估无需模型 Key，AI 写作需自行配置兼容接口。面试功能留待下一阶段。

- 公共经历增删改查、归档恢复与内容版本号。
- 侧栏配置模型接口并测试连接，持久化个人档案与全局写作准则。
- 上传代码、Word、可提取文字的 PDF（单文件最多 50 MB）或粘贴材料，梳理 STAR、补充追问并融入正文，支持一步撤回。
- 按 Markdown 行确定性拆解事实，展示 `EXP1_F01` 等编号，并随经历引用与投递快照保留。
- 独立岗位空间、JD 录入、经历引用及历史内容副本。
- 可视化分块 / Markdown 源码双模式编辑、实时预览和亮点加粗，支持 `⌘/Ctrl + S` 保存。
- 基于所选经历生成岗位完整简历，输入指令定向微调，单段改写可复制、替换或追加，并支持一步撤回。
- 正文与事实溯源分开展示，检查引用编号、关键词、数字出处及套话；三维规则评分独立运行，不额外调用模型。
- 经历更新提醒，主动同步材料，保留手动编辑的简历正文。
- 投递时冻结简历、JD 和引用内容，已投递版本只读。
- 已投递岗位支持面试进度标签，自定义名称与颜色；岗位可归档、恢复，归档岗位与经历可二次确认后永久删除。
- 个人证件照可按岗位选择是否展示；投递时冻结照片，网页预览和 A4 PDF 导出均显示在右上角。
- A4 PDF 实时预览与导出共享同一文件，嵌入开源中文字体。可缩放预览、切换排版密度，并通过实际页数检查单页目标。

![岗位简历工作台，使用虚构演示数据和模拟模型](docs/screenshots/workspace-tailoring.png)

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

1. 在「公共经历库」新增经历，手动用 STAR 梳理；也可先在侧栏配置模型并挂载材料，使用采编及追问补充，核对后保存。
2. 在「岗位申请」创建岗位，填写公司、岗位及 JD。
3. 勾选经历，手写或点击「AI 生成 / 微调简历」生成完整简历；填写指令可针对当前正文微调。检查侧栏溯源与评估后，点击「保存草稿」保存正文与引用。
4. 经历有新版本时，点击「同步材料」更新该岗位的参考内容，再按需手动调整正文。
5. 已保存的引用卡片可「AI 重写此段」，复制、替换或追加到正文；改写后可独立重新评估。检查简历后导出 PDF；「标记已投递」只记录投递并冻结正文、引用与 Agent 报告，不会替你向招聘网站投递。

公共经历更新只产生提醒，不自动改写岗位简历。投递冻结时保留该岗位实际引用的版本；即使它落后于公共库，也不会被自动替换。已投递正文不能撤销或编辑；需要继续修改时新建一个岗位空间。

在「岗位申请 → 已投递」点击进度标签，可使用待回复、一面、二面、三面、HR 面等常用标签，或输入自定义名称并选择颜色。每个岗位独立记录当前进度，不限制面试顺序；新名称会出现在其他岗位的标签选择中。进度和归档状态独立于投递快照保存。

岗位列表可「归档」，侧栏「已归档岗位」可查看、导出、恢复或永久删除。公共经历在「已归档」筛选中提供永久删除。删除前会显示包含记录名称与影响范围的二次确认；重复或并发删除均安全返回成功，编号不会复用。删除岗位会一并移除其引用与快照，不影响公共经历；删除经历会移除其关联原始材料，岗位已有的历史引用副本、材料摘要和投递快照继续保留。操作细节见 [归档与求职进度](docs/lifecycle.md)。

正文支持标题、段落、列表、基础强调、代码和链接文本。PDF 使用固定 A4 模板，支持个人证件照，链接以文字呈现。部分 emoji 等字体未覆盖的字符会提示移除。工作台会显示实际页数，超出一页时可翻页查看。

经历保存时会自动生成事实编号；在「查看经历正文」和岗位的「查看引用内容」中可查阅。编号按正文行顺序生成，插入、删除或重排行后可能变化，溯源时需同时保存经历版本。它提供文本索引，不代表已经完成语义级事实核验，也不会自动向简历插入引用。

## 数据与配置

个人数据保存在运行机器上。默认路径是项目目录中的 `data/workbench.sqlite3`；环境变量 `CAREER_WORKBENCH_DB` 可以指定其他数据库文件。相对路径相对于启动命令所在目录。

- 应用面向本机单人使用，默认绑定 `127.0.0.1`，没有账号系统。
- `data/`、本地数据库、`.env`、密钥和缓存已被 `.gitignore` 排除。
- 真实简历、论文、笔记及导出结果请放在 `data/` 等被忽略的目录；公开示例放在 `examples/`。
- 备份时先停止服务，再复制数据库文件。重新放回原路径或通过环境变量指定即可恢复。数据库不包含实际 API Key，换机或对应钥匙串条目已删除时需重新填写。
- 不会自动读取 `.env` 文件；数据库路径通过 shell 传入，模型密钥在侧栏设置中填写。Key 单独保存在系统钥匙串 / 凭据管理器中，SQLite 只保存引用和脱敏后缀；系统安全存储不可用时不退回明文。个人档案、经历与材料仍是普通本地数据，不要分享真实数据库。
- 调用采编时会将个人档案、写作要求、草稿和所选材料发送至你配置的服务商；测试连接也会请求该接口。无需模型时可继续手动使用全部第一阶段功能。
- 岗位定制 / 重写会发送当前岗位 JD、所选经历事实、档案、写作准则与指令；全量定制还发送编辑器草稿。已有引用沿用其版本，新勾选经历使用公共库版本。规则评估在本机运行。生成和评估不自动保存简历正文，策略与来源及评估结果会持久化；使用边界见 [第二阶段 B](docs/phase2b.md)。
- 新版启动时会自动为旧数据库补充 `facts_json` 列、全局设置和原始材料表，并迁移旧版明文 Key 到系统安全存储，无需删除或重建数据库。旧内容的事实在读取时补齐，旧快照仅在内存中从其冻结正文派生，不改写已存快照。具体规则见 [原子事实说明](docs/atomic-facts.md)。

密钥迁移、系统要求、失败重试和旧备份处理见 [API Key 安全存储](docs/credentials.md)。Linux 保存 Key 需要可用的 Secret Service；macOS 首次访问可能提示授权钥匙串。

修改 Python 后端后，未使用 `--reload` 的运行进程需要在方便时停止并重新运行启动命令，才会加载新代码和执行迁移。浏览器刷新只会重新请求页面。

## 技术与结构

Python + FastAPI + Jinja2 + 少量 JavaScript，SQLite 使用标准库 `sqlite3`。Markdown 使用 `markdown-it-py`，PDF 使用 ReportLab 和随应用分发的 Noto Sans SC 字体。

```text
app/
  database.py       # SQLite 表、兼容迁移、约束和事务
  lifecycle.py      # 求职进度常用标签与颜色
  configuration.py  # 个人记忆和模型配置契约
  credentials.py    # 系统安全存储，密钥与数据库分离
  errors.py         # 跨模块的安全错误提示
  materials.py      # 文本、代码、Word 和 PDF 材料解析
  agent/            # 上下文装配、采编与定制 Skill、引用护栏、规则评估、兼容客户端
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

第二阶段 A 的使用、接口、材料限额和已知边界见 [经历采编说明](docs/phase2a.md)。
岗位定制、微调、单段改写、事实溯源和评估规则见 [第二阶段 B 说明](docs/phase2b.md)。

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
| 二 A：经历采编底座 | 全局记忆、模型设置、原始材料、STAR 采编与追问补充 | 已实现，待真实模型试用 |
| 二 B：岗位 AI 闭环 | 简历定制、指令微调、单段重写、来源事实关联、质量评估 | 已实现，待真实模型试用 |
| 三：面试与记忆 | 围绕投递快照练习面试、材料检索、记忆提示和经历写回 | 待开发 |
| 四：可靠性与体验 | 真实流程验证、模型输出容错和体验打磨 | 待开发 |

代码开源许可证尚未选定。随应用分发的字体遵循 [SIL Open Font License 1.1](app/fonts/OFL.txt)，来源说明见 [字体说明](app/fonts/README.md)。
