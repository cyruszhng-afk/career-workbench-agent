# 第二阶段 A：经历采编与用户记忆

本批次完成本机单人使用的「设置 → 材料挂载 → STAR 梳理 → 追问补充 → 用户保存」流程。保留第一阶段的岗位隔离、主动同步、事实编号和只读投递快照。

## 使用步骤

1. 在侧栏打开「设置与个人档案」，选择服务商，填写自己的 API Key。预设的地址和模型可编辑；厂商可能调整模型权限，实际可用性以自己的账户为准。
2. 点击「测试连接」检查当前输入的接口，成功后「保存设置」。测试不自动保存。Key 留空时使用已保存值，更新设置时也保留原 Key。
3. 按需填写姓名、教育、技能、荣誉与写作准则，作为后续采编的全局记忆。
4. 新增或编辑公共经历，上传代码、文档或粘贴片段。粘贴后先点「添加片段」。也可以只提供现有经历草稿。
5. 点击「AI 从材料/草稿梳理 STAR」。正文进入编辑框，下方展示完整度说明及 2～3 条追问；手动核对内容后补充已确认的事实。
6. 点击「将补充细节融入正文」，再次整理；「撤回 AI 改写」恢复最近一次改写前的正文、标题和追问回答，仅支持一步撤回。
7. 最后点击「保存经历」，才会将改写正文和材料关联写入经历库，并重新生成事实编号。关闭或取消会询问是否放弃未保存修改。

不配置模型时，经历管理、手动编辑、岗位申请和 PDF 导出仍可使用。AI 不会自动改写岗位简历或投递记录。

![虚构数据的采编批注与追问](screenshots/experience-intake.png)

## 数据与迁移

`Database.initialize()` 为旧库补齐 `facts_json`、`user_settings`、`raw_materials` 及索引；当前版本为 `PRAGMA user_version = 4`。旧明文 Key 先写入系统安全存储，再在 SQLite 事务内替换旧列，清理旧页和当前日志后完成版本升级。重复启动不覆盖已有配置；旧经历、引用及冻结 JSON 不重写。备份方法见 README。

- `user_settings` 只允许 `id = 1`，保存服务商、Base URL、模型、密钥引用与脱敏后缀、`profile_json`、`writing_rules` 与更新时间。
- 档案包含姓名、电话、邮箱、意向、教育、技能、荣誉字段。调用采编时作为背景传入，技能清单不能作为本段经历实际使用技能的证据。
- API 和模板从不回显完整 Key；`has_api_key` 与 `api_key_masked` 仅表示保存状态。表单中的新 Key 在关闭弹窗后清空。空 Key 表示保留原值，本版未提供清除密钥按钮。
- Key 单独保存在系统钥匙串 / 凭据管理器中，SQLite 不保存完整 Key；锁定或不可用时不退回明文。查看脱敏设置不访问安全存储，实际模型调用才取回 Key。个人档案和材料仍是普通本地数据。迁移、失败处理、备份及保护范围见 [安全存储说明](credentials.md)。
- `raw_materials` 保存解析出的文本和文件名，不把原始二进制文件保存到项目或执行其中代码。
- 新增经历前材料以空 `experience_id` 暂存；保存时在同一事务中校验并绑定所选 ID。已属于其他经历的材料不能被抢占。
- 保存时 `material_ids=[]` 表示解除所有关联；旧调用省略字段则保留原关联。经历材料关联发生变化也增加经历版本，重复保存不增版。
- 编辑窗「移除」先改变待保存列表；取消不影响原关联。保存后未选择的旧材料解除关联，文本仍保留在数据库中。新上传但未保存的材料在正常关闭弹窗时清理；浏览器崩溃或关闭标签页可能留下未关联材料，本版没有清理管理页。
- 删除经历会将材料关联设为空；删除已绑定材料会增加所属经历版本。引用副本和新快照只保存当时的材料**摘要**，不冻结完整原始材料文本。删除材料不改变旧副本或快照。

## 运行时

```text
IntakeInput
  → transform_intake_context（按 ID 取材料、去重、裁剪、去除 UI 字段）
  → IntakeContext（Pydantic）
  → convert_intake_to_llm（安全协议 + Skill + 写作偏好 + JSON Schema）
  → LLMClient（urllib / chat completions / JSON mode）
  → ExperienceIntakeOutput.model_validate_json
  → 编辑框与追问面板
  → 用户保存经历
```

`app/agent/` 仅启用 `ExperienceIntakeSkill`，没有任意工具执行、自动文件读取、后台循环或向量检索。Key 仅用于请求鉴权，不进入模型上下文。原始材料、草稿、档案与补充回答被独立标签包裹并转义，写作偏好不能覆盖硬编码事实协议。

兼容接口发送 `response_format={"type":"json_object"}`；完整 Schema 放入系统消息，返回后由本地 Pydantic 严格校验类别、字段、四段 STAR 标题顺序及问题数量。格式失败时只重试一次，并附不含输入值的校验位置与类型。两次无效、鉴权失败、限流、网络异常均返回可读错误，编辑框和数据库不受失败请求影响。

JSON 校验保证结构有效，**不能验证陈述是否真实**。提示词隔离也不能保证完全抵抗提示词注入；请继续核对个人分工和数字。当前测试使用模拟模型，真实服务的输出质量、成本和账户兼容性需要用户配置后试用。接口格式参考 [OpenAI Chat Completions 文档](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。

## 格式与限额

| 项目 | 支持与边界 |
| --- | --- |
| 文本与代码 | `.md .txt .py .js .ts .sql .json .csv .tex .yaml .yml .html`；UTF-8 优先，回退 GB18030 |
| Word | `.docx`；标准库解包并按段落提取正文，不读取宏、批注、图片或嵌入文件 |
| PDF | 优先 `pypdf`，其次 PyMuPDF 的 `fitz`；没有库时明确提示换格式或粘贴文本；无 OCR，不支持加密 PDF |
| 文件大小 | 单文件 50 MB，单份解析文本 200,000 字符，最多关联 50 份 |
| 模型材料 | 每份前 15,000 字符，按选择顺序共不超过 60,000 字符；截断状态传入上下文 |
| 其他输入 | 草稿 50,000 字符，写作准则 10,000 字符，最多 3 条补充回答，每条 3,000 字符 |
| 调用 | 每次 HTTP 网络调用超时 45 秒，结构修复最多再调用一次；单次响应最多 2 MB |

`pypdf` 已包含在开发依赖中；使用最小运行安装又需要 PDF 材料时，可额外安装 `python -m pip install 'pypdf>=6,<7'`。无需安装 `openai` SDK。

测试连接与采编会从后端请求设置中的地址，可能产生服务商用量；采编会传出档案、写作要求和所选事实材料。接口只允许 HTTPS（本机调试允许 loopback HTTP），禁止带账号或参数的 URL，不跟随重定向以免转发 Key。错误不转发服务商原始响应。页面沿用同源 JSON 检查及严格 CSP，无内联脚本、样式或 CDN。

## 新增接口

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/settings` | 脱敏配置、档案及写作准则 |
| `PUT /api/settings` | 保存全套配置；空 Key 保留 |
| `POST /api/settings/test-llm` | 使用当前输入的 Base URL / 模型 / 新 Key 或保存的 Key 测试连接，不保存 |
| `POST /api/materials` | `filename` + `content_base64` 或 `content_text`，可选 `experience_id`，返回摘要及 200 字符预览 |
| `DELETE /api/materials/{id}` | 删除材料；写请求仍须 `Content-Type: application/json` |
| `POST /api/agent/experiences/intake` | 接收标题、分类、草稿、材料 ID 和 `{question, answer}` 数组，返回结构化采编结果，不保存 |

经历创建及更新接口新增可选 `material_ids`，其他已有参数和版本冲突检查保持不变。
