# Career Workbench Agent

[![Checks](https://github.com/cyruszhng-afk/career-workbench-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/cyruszhng-afk/career-workbench-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**本地优先、零幻觉护栏、可观测的 AI 求职与简历定制工作台。**

以个人「公共经历库」为唯一事实底座，围绕不同岗位独立深挖材料、定制简历、校验 A4 单页排版并冻结投递快照——兼顾真实求职效率与可展示的 **Agent Harness 工程实践**。

![岗位工作台全景：可视化分块编辑、经典双对齐 A4 实时预览、三维评分与右下角 Agent 轨迹胶囊（虚构演示数据）](docs/screenshots/workspace-tailoring.png)

---

## 为什么做这款产品（应用价值）

在多岗位密集投递时，直接用通用聊天机器人（ChatGPT / Gemini 等）改简历通常会遇到四个高频痛点：

1. **多岗位反复复制粘贴、上下文串味**：A 岗的改法污染了 B 岗，投递后回头面试也记不清当时到底给哪家公司发了哪一版。
2. **AI 爱编造指标与空洞套话**：模型动辄替你“提升 35% 效率”“形成业务闭环”，面试被深挖时反而变成风险点。
3. **只靠回忆填表漏掉好细节**：很多硬核实现其实藏在之前的论文、报告或代码里，人自己都忘了，每次换新 JD 又懒得重新翻文档。
4. **排版与内容割裂**：改完 Markdown 还要手动调 Word / LaTeX，超出一页或字体错位非常耗神。

**Career Workbench Agent** 把“写简历”重构成了一套结构化、可追溯、本地私有的个人求职工作流：

- **一次沉淀，多岗复用**：将项目、实习、科研、比赛沉淀进公共经历库（支持**打字自述录入**、**多格式文档采编**与**无损增量更新**），每个岗位建立隔离空间按需引用，投递时事务级冻结正文、JD、证件照与 Agent 诊断轨迹。
- **先翻材料再提问，绝不瞎编**：拿到新 JD 后，Agent 先用作用域隔离检索工具翻查你挂载的原始文档把遗漏细节挖出来；实在挖不到才针对“表达缺口”发起 1 轮带选项的克制追问，对真实差距则诚实预警不诱导编造。
- **所见即所得的经典 A4 一页简历**：可视化分块与 Markdown 源码双模式编辑，与导出共享同一份 ReportLab + PDF.js 同源 A4 引擎，自带模块通栏底线、右对齐时间双栏与三档密度单页保护。

---

## 核心亮点

### 1. 主动深挖式访谈 Agent（检索先行 + 1 轮强熔断）
- **先检索、后提问**：基于纯标准库实现本地 BM25 + 中英文短语分块检索工具（`search_raw_materials` / `read_material_chunk`），作用域严格限定于当前岗位所选经历的挂载材料，不向 Prompt 盲灌大文件。若挂载了材料但模型未检索就直接提问，代码层 Harness 会自动拦截并要求先翻查材料。
- **三类结果清晰分流**：从材料中挖出的细节直接附原文摘录供勾选采纳；翻遍材料仍缺的表达缺口生成 **0～3 道带预设选项 + “未涉及此项”诚实兜底项** 的定向追问；真实差距单列不匹配风险预警与面试迁移思路。
- **确认写回与 1 轮熔断**：用户确认采纳后，自动以无损增量模式写回公共经历库（`version + 1`，生成正式 `EXPx_Fxx` 事实编号）并同步到当前岗位引用，随后强制熔断收口，不变成烦人的连环问卷。

### 2. 工具化自检闭环 + `max_steps` + 服务端 Hard Gate
- **只读工具自主修正**：将真实 ReportLab A4 测页（`check_page_layout`）、套话/学生腔/缝合句/过度加粗巡检（`inspect_resume_quality`）以及引用归属校验（`verify_fact_citations`）封装为只读工具，让 Agent 在落笔前自行发现超页或表达问题并修正。
- **有界循环与强制门禁**：`app/agent/harness.py` 强制 `max_steps` 步数上限防止死循环，自动降级兼容不支持原生 Function Calling 的第三方模型接口；无论模型是否调用过自检工具，最终落库前服务端均独立执行 **Hard Gate**（Pydantic 严格契约 + Markdown 格式自愈 + 事实编号与主题一致性校验），失败绝不污染草稿。

### 3. 渐进式披露的 Agent 思考与工具调用轨迹（Trace）
- **双层披露设计**：默认折叠为右下角极简实时状态胶囊（通过 `NDJSON` 流式实时跳动当前步数与工具名，给求职用户建立信任）；点击展开工程详情抽屉，可清晰检视 **Hard Gate 判定结果、上下文裁剪与隔离审计（节省原始材料上下文比例、排除未选经历数、API Key 零暴露）以及每步工具的入参/返回摘要**。
- **随投递快照冻结**：脱敏后的运行轨迹随 `agent_state_json` 持久化并在标记投递时一并冻结，方便复盘与面试演示。

![展开的 Agent 思考与工具调用轨迹抽屉：展示 Hard Gate 状态、上下文裁剪审计与工具调用时间轴（虚构演示数据）](docs/screenshots/agent-trace.png)

### 4. 经典一页式 A4 排版与极简桌面工作台
- **双源受控技能与岗位视角自适应**：简历定制可从「个人档案 + 所选经历事实」联合提炼真实技能，并按目标 JD（产品 / 研发 / 算法 / 数据）自动切换叙事重心与克制句首加粗策略。
- **经典 A4 PDF 引擎**：内置开源 Noto Sans SC 字体，原生支持二级模块通栏底线、`###` 与教育背景行末尾起止时间自动右对齐、紧凑技术栈/研究方向副标题行、右上角个人证件照冻结与宽松/标准/紧凑三档密度切换。
- **本地安全与数据强一致**：默认绑定 `127.0.0.1`，API Key 仅存于系统钥匙串 / 凭据管理器，SQLite 触发器强约束已投递快照不可变，全站严格执行无内联脚本与无内联样式的 CSP 安全策略。

![岗位申请看板：可交互状态指标卡、草稿更新提醒与投递后求职进度标签（虚构演示数据）](docs/screenshots/dashboard.png)

---

## 技术架构

项目不依赖 LangChain 等黑盒编排框架，基于 **Python + FastAPI + SQLite + Pydantic + 原生 JS/CSS + ReportLab + PDF.js** 从零自研轻量 Agent Harness 与确定性护栏体系。

```mermaid
flowchart LR
    subgraph Store["本地存储与隔离层 (SQLite v7 + 系统钥匙串)"]
        EXP["公共经历库<br/>STAR · version · EXPx_Fxx"]
        MAT["挂载原始材料<br/>PDF / DOCX / 代码 / 笔记"]
        WS["岗位隔离空间<br/>JD · 引用副本 · 投递不可变快照"]
        KEY["系统钥匙串 Keyring<br/>API Key 物理隔离"]
    end

    subgraph Harness["自研 Agent Harness (app/agent/)"]
        PIPE["Context Pipeline<br/>XML 标签转义 · 作用域裁剪审计"]
        DISC["JdDiscoverySkill<br/>检索先行拦截 · 1 轮熔断"]
        TAILOR["ResumeTailoring / Rewrite<br/>max_steps 有界循环 · 工具降级"]
        TOOLS["只读工具集 (tools.py)<br/>BM25 检索 · A4 测页 · 质量巡检 · 溯源预检"]
        GATE["服务端 Hard Gate<br/>Pydantic · 格式自愈 · 事实与主题校验"]
    end

    subgraph UI["极简桌面前端 & 同源渲染"]
        STUDIO["工作台界面<br/>分块编辑 · 访谈卡片 · NDJSON 实时 Trace"]
        PDF["ReportLab + PDF.js<br/>双栏时间 · 模块底线 · 单页保护"]
    end

    EXP & MAT --> PIPE
    WS --> PIPE
    KEY -.->|"仅出站鉴权，不入 Prompt"| Harness
    PIPE --> DISC & TAILOR
    DISC & TAILOR <-->|"Function Calling (≤ max_steps)"| TOOLS
    TOOLS -.->|"仅限已选经历作用域"| MAT
    DISC & TAILOR --> GATE
    GATE -->|"增量写回 / 保存状态 & 脱敏 Trace"| Store
    GATE -->|"实时流式推送"| STUDIO
    STUDIO <--> PDF
```

### 目录结构

```text
app/
  main.py                  # 页面路由、JSON / NDJSON 流式 API、CSP 与同源校验中间件
  database.py              # SQLite v7 表结构、平滑兼容迁移、快照只读触发器与主键序列
  services.py              # 经历版本、作用域材料审计、引用同步、岗位隔离与事务冻结
  configuration.py         # 个人基础档案、全局写作准则与模型配置契约
  credentials.py           # 系统原生钥匙串 / 凭据管理器集成（密钥与数据库物理分离）
  materials.py             # 文本、代码、Word (.docx) 与可提取文字 PDF (≤50MB) 解析
  layout.py                # 宽松 / 标准 / 紧凑三档 A4 密度预设与篇幅预算
  lifecycle.py             # 投递后求职进度常用标签与低饱和色板
  photos.py                # 个人证件照校验、裁剪与快照冻结
  rendering.py             # 安全 Markdown 渲染（禁用原始 HTML）
  pdf_export.py            # ReportLab 经典 A4 排版引擎（模块底线、右对齐时间、单页校验）
  agent/
    schemas.py             # 采编、深挖访谈、简历定制、单段重写与评估的严格 Pydantic 契约
    context_pipeline.py    # 不可信数据 XML 转义隔离、指令分离与 Prompt 装配
    skills.py              # Intake / JdDiscovery / ResumeTailoring / SingleRewrite 技能定义
    tools.py               # 作用域 BM25 原始材料检索引擎与 3 项只读简历自检工具
    harness.py             # max_steps 有界循环、检索先行拦截、协议降级、Hard Gate 与 Trace
    evaluator.py           # 免模型本地三维规则评分、数字出处核查与主题缝合拦截
    llm_client.py          # 纯标准库 OpenAI 兼容客户端（禁用重定向防凭据泄露）
  templates/               # Jinja2 中文页面模板（含共享自述/增量更新弹窗）
  static/                  # 原生 CSS、JS 与随应用分发的 PDF.js
  fonts/                   # 开源中文字体 Noto Sans SC 及 SIL OFL 许可证
examples/seed.py           # 独立的 100% 虚构演示数据生成脚本
tests/                     # 157 项自动化测试（含 Agent Harness、检索隔离、门禁与 PDF）
docs/                      # 架构约定、阶段设计文档与验证记录
```

---

## 快速启动

需要 **Python 3.11+**（推荐 Python 3.12），以下命令适用于 macOS / Linux。

### 1. 使用 uv 启动（推荐，与锁文件版本完全一致）

```bash
git clone https://github.com/cyruszhng-afk/career-workbench-agent.git
cd career-workbench-agent
uv sync --locked --extra dev --python 3.12
uv run --locked --extra dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

在浏览器打开 <http://127.0.0.1:8000>。首次启动会自动创建本地数据库 `data/workbench.sqlite3`；手动编辑、原子事实索引、本地三维评分与 A4 PDF 导出均无需 API Key，在侧栏「设置与个人档案」填入兼容 OpenAI 的模型接口（支持 DeepSeek、通义千问、Moonshot、GLM、OpenAI 或自定义接口）即可启用全部 AI Agent 能力。

### 2. 使用 pip 与 venv 启动

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. 先体验虚构演示数据

演示数据写入独立文件，不触碰个人库：

```bash
uv run --locked --extra dev python -m examples.seed
CAREER_WORKBENCH_DB=data/demo.sqlite3 uv run --locked --extra dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## 典型使用流程

1. **沉淀个人经历**：在「公共经历库」直接点击**「自述录入经历」**（打字口语讲述由 AI 提炼 STAR）或上传代码/论文/Word/PDF 梳理经历；有新成果时点卡片上的**「＋ 更新进展」**无损增量合入。
2. **创建岗位与深挖诊断**：在「岗位申请」新建岗位并粘贴 JD，勾选相关经历，点击**「AI 深挖诊断」**——Agent 先检索挂载原始材料挖出漏掉的细节，提示真实不匹配风险，并对缺细节处发起 1 轮带选项追问；勾选确认后自动写回公共经历并同步当前岗位。
3. **定制、微调与可观测校验**：点击**「AI 生成 / 微调简历」**，右下角可随时展开 **Agent 轨迹** 面板查看工具自检与 Hard Gate 记录；通过可视化分块 / Markdown 双模式和三档排版密度微调至完美 A4 单页。
4. **导出、冻结与进度追踪**：一键导出同源 A4 PDF，点击**「标记已投递」**永久冻结正文、JD、证件照、引用副本与 Agent 轨迹，并在看板跟踪面试进度标签。

---

## 数据安全与隐私边界

- **本地私有存储**：个人经历、简历与数据库仅存于本机 `data/` 目录（已被 `.gitignore` 排除），默认仅监听 `127.0.0.1`，无外部上报。
- **密钥与业务库分离**：API Key 保存在操作系统原生钥匙串 / 凭据管理器中，SQLite 只保留随机引用与脱敏后缀；安全存储不可用时明确报错，绝不回退明文保存（详见 [API Key 安全存储](docs/credentials.md)）。
- **出站数据边界**：仅在主动触发连接测试、采编、深挖或定制时，将当前任务所需字段发送至用户自行配置的模型服务商；未勾选经历、其他岗位与 API Key 均不进入模型上下文。

---

## 开发与验证

```bash
uv run --locked --extra dev ruff check .
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev pytest -q
```

全量自动化测试目前包含 **157 项用例**（均使用临时隔离数据库与内存假密钥），覆盖 SQLite 兼容迁移、快照只读保护、密钥安全存储、作用域 BM25 检索隔离、检索先行拦截、1 轮追问熔断、`max_steps` 截断、Hard Gate 反思重试、NDJSON 流式轨迹与 A4 单页 PDF 排版校验。详细阶段文档见 [MVP 约定](docs/mvp.md)、[经历采编](docs/phase2a.md)、[岗位定制](docs/phase2b.md)、[原子事实](docs/atomic-facts.md)、[生命周期](docs/lifecycle.md) 与 [更新记录](CHANGELOG.md)。

---

## 许可证

本项目代码基于 [MIT License](LICENSE) 开源。随应用分发的 Noto Sans SC 字体遵循 [SIL Open Font License 1.1](app/fonts/OFL.txt)，来源见 [字体说明](app/fonts/README.md)。
