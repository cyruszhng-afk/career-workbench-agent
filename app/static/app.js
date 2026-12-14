"use strict";

const $ = (selector, parent = document) => parent.querySelector(selector);
const $$ = (selector, parent = document) => [...parent.querySelectorAll(selector)];
let dirty = false;
let pageDirty = false;
const dirtyDialogs = new Set();
function refreshDirty() { dirty = pageDirty || dirtyDialogs.size > 0; }
function markDialogDirty(dialog) { dirtyDialogs.add(dialog); refreshDirty(); }
function cleanDialog(dialog) { dirtyDialogs.delete(dialog); refreshDirty(); }
function node(tag, text, className = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  if (className) el.className = className;
  return el;
}
let busy = false;
let noticeTimer;

function notice(message, error = false) {
  clearTimeout(noticeTimer);
  const box = $("#notice");
  $("#notice-text").textContent = message;
  box.classList.toggle("error", error);
  box.hidden = false;
  if (!error) noticeTimer = setTimeout(() => { box.hidden = true; }, 4500);
}
$("#dismiss-notice").addEventListener("click", () => { $("#notice").hidden = true; });

async function api(url, data, method = "POST") {
  const response = await fetch(url, {
    method, headers: {"Content-Type": "application/json"},
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  if (!response.ok) {
    let message = "操作没有完成，请稍后重试。";
    try { message = (await response.json()).detail || message; } catch { /* Keep fallback. */ }
    throw new Error(typeof message === "string" ? message : "请检查输入内容。");
  }
  if (response.status === 204) return null;
  if (response.headers.get("Content-Type")?.includes("text/html")) return response.text();
  return response.json();
}

async function streamApi(url, data, onEvent) {
  const response = await fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json", "Accept": "application/x-ndjson"},
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    let message = "操作没有完成，请稍后重试。";
    try { message = (await response.json()).detail || message; } catch { /* Keep fallback. */ }
    throw new Error(typeof message === "string" ? message : "请检查输入内容。");
  }
  const contentType = response.headers.get("Content-Type") || "";
  if (!contentType.includes("ndjson") || !response.body) return response.json();
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResult = null;
  function handleLine(raw) {
    const line = raw.trim();
    if (!line) return;
    const event = JSON.parse(line);
    if (event.type === "error") throw new Error(event.detail || "操作没有完成，请稍后重试。");
    if (event.type === "result") finalResult = event.data;
    else if (onEvent) onEvent(event);
  }
  while (true) {
    const {value, done} = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, {stream: true});
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    lines.forEach(handleLine);
  }
  if (buffer.trim()) handleLine(buffer);
  if (finalResult === null) throw new Error("流式响应意外中断，请重试。");
  return finalResult;
}

async function action(callback, form = null, errorTarget = null) {
  if (busy) return;
  busy = true;
  const controls = $$("button, input, textarea, select").filter(el => !el.disabled && !el.hasAttribute("data-always-enabled"));
  controls.forEach(el => { el.disabled = true; });
  const error = errorTarget || (form && $(".form-error", form));
  if (error) error.hidden = true;
  try { await callback(); }
  catch (err) {
    if (error) { error.textContent = err.message; error.hidden = false; }
    else notice(err.message, true);
  } finally {
    controls.forEach(el => { el.disabled = false; });
    busy = false;
  }
}

function ask(message) {
  if (busy || $("#confirm-dialog").open) return Promise.resolve(false);
  return new Promise(resolve => {
    const dialog = $("#confirm-dialog");
    $("#confirm-message").textContent = message;
    const finish = value => { dialog.close(); resolve(value); };
    $("#confirm-accept").onclick = () => finish(true);
    $("#confirm-cancel").onclick = () => finish(false);
    dialog.oncancel = event => { event.preventDefault(); finish(false); };
    dialog.showModal();
    $("#confirm-cancel").focus();
  });
}

async function closeDialog(dialog) {
  if (busy) return;
  if (dirtyDialogs.has(dialog) && !await ask("有未保存的内容，确定放弃并关闭吗？")) return;
  cleanDialog(dialog);
  dialog.close();
}
$$('[data-open]').forEach(button => button.addEventListener("click", () => {
  $(`#${button.dataset.open}`).showModal();
}));
$$('[data-close]').forEach(button => button.addEventListener("click", () => closeDialog(button.closest("dialog"))));
$$('dialog:not(#confirm-dialog)').forEach(dialog => {
  dialog.addEventListener("cancel", event => { event.preventDefault(); closeDialog(dialog); });
  dialog.addEventListener("input", () => markDialogDirty(dialog));
});
window.addEventListener("beforeunload", event => {
  if (dirty) { event.preventDefault(); event.returnValue = ""; }
});
$$('time[datetime]').forEach(el => {
  const date = new Date(el.dateTime);
  el.textContent = date.toLocaleDateString("zh-CN", {year: "numeric", month: "2-digit", day: "2-digit"});
  el.title = date.toLocaleString("zh-CN");
});

const listUrl = new URL(location.href);
const savedFilter = listUrl.searchParams.get("filter");
let filter = $$('[data-filter]').some(button => button.dataset.filter === savedFilter)
  ? savedFilter : $("[data-filter].selected")?.dataset.filter || "all";
function showFilter() {
  $$('[data-filter]').forEach(tab => {
    tab.classList.toggle("selected", tab.dataset.filter === filter);
    tab.setAttribute("aria-pressed", String(tab.dataset.filter === filter));
  });
  $$('[data-stat-filter]').forEach(card => {
    card.classList.toggle("selected", card.dataset.statFilter === filter);
    card.setAttribute("aria-pressed", String(card.dataset.statFilter === filter));
  });
}
showFilter();
function filterList() {
  const query = $("#list-search")?.value.trim().toLocaleLowerCase() || "";
  let count = 0;
  $$("[data-list-item]").forEach(item => {
    const matchesState = filter === "all"
      || (filter === "stale" ? item.dataset.stale === "true" : item.dataset.state === filter);
    item.hidden = !matchesState || !item.dataset.search.toLocaleLowerCase().includes(query);
    if (!item.hidden) count++;
  });
  if ($("#no-results")) $("#no-results").hidden = count !== 0;
}
function applyFilter(next) {
  filter = next;
  showFilter();
  listUrl.searchParams.set("filter", filter);
  history.replaceState(null, "", listUrl);
  filterList();
}
$$('[data-filter]').forEach(button => button.addEventListener("click", () => applyFilter(button.dataset.filter)));
$$('[data-stat-filter]').forEach(card => card.addEventListener("click", () => applyFilter(card.dataset.statFilter)));
$("#list-search")?.addEventListener("input", filterList);
if ($("#list-search")) filterList();

$("#workspace-create")?.addEventListener("submit", event => {
  event.preventDefault();
  const form = event.currentTarget;
  // Read before disabling controls, as disabled fields are omitted by FormData.
  const data = Object.fromEntries(new FormData(form));
  action(async () => {
    const workspace = await api("/api/workspaces", data);
    dirty = false;
    location.href = `/workspaces/${workspace.id}`;
  }, form);
});

$$('[data-archive-workspace]').forEach(button => button.addEventListener("click", () => action(async () => {
  await api(`/api/workspaces/${button.dataset.archiveWorkspace}/archive`, {
    archived: button.dataset.value === "true", expected_tracking_updated_at: button.dataset.revision,
  });
  location.reload();
})));
$$('[data-delete-workspace]').forEach(button => button.addEventListener("click", async () => {
  if (!await ask(`永久删除「${button.dataset.title}」？该岗位的草稿、引用和投递快照将一并删除，无法恢复。公共经历库不受影响。`)) return;
  action(async () => {
    await api(`/api/workspaces/${button.dataset.deleteWorkspace}`, {confirmed: true}, "DELETE");
    location.reload();
  });
}));
if ($("#stage-form")) {
  const form = $("#stage-form");
  const dialog = $("#stage-dialog");
  let editingStage = null;
  function setStage(name, color) {
    form.elements.stage_name.value = name;
    form.elements.stage_color.value = color;
  }
  $$('[data-edit-stage]').forEach(button => button.addEventListener("click", () => {
    if (busy) return;
    editingStage = button;
    form.reset();
    setStage(button.dataset.stage, button.dataset.color);
    $("#stage-workspace-title").textContent = button.dataset.title;
    $(".form-error", form).hidden = true;
    cleanDialog(dialog);
    dialog.showModal();
  }));
  $$('[data-stage-preset]').forEach(button => button.addEventListener("click", () => {
    setStage(button.dataset.stagePreset, button.dataset.color);
    markDialogDirty(dialog);
  }));
  form.addEventListener("submit", event => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    const button = editingStage;
    action(async () => {
      await api(`/api/workspaces/${button.dataset.editStage}/stage`, {
        ...values, expected_tracking_updated_at: button.dataset.revision,
      }, "PUT");
      cleanDialog(dialog);
      location.reload();
    }, form);
  });
}

const providerPresets = {
  deepseek: ["https://api.deepseek.com/v1", "deepseek-chat"],
  qwen: ["https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"],
  moonshot: ["https://api.moonshot.cn/v1", "moonshot-v1-8k"],
  glm: ["https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"],
  openai: ["https://api.openai.com/v1", "gpt-4.1-mini"],
};
const profileFields = ["full_name", "phone", "email", "location_or_target", "education_markdown", "skills_markdown", "honors_markdown"];
const settingsDialog = $("#settings-dialog");
const settingsForm = $("#settings-form");
let settingsUsesSecureStorage = false;
function renderSettingsPhoto(hasPhoto) {
  const preview = $("#settings-photo-preview");
  const empty = $("#settings-photo-empty");
  const button = $("#remove-photo-btn");
  preview.querySelector("img")?.remove();
  empty.hidden = hasPhoto;
  button.hidden = !hasPhoto;
  if (hasPhoto) {
    const image = document.createElement("img");
    image.src = `/api/settings/photo?v=${encodeURIComponent(preview.dataset.version || "")}`;
    image.alt = "当前个人证件照";
    preview.append(image);
  }
}
function connectionInput() {
  return {llm_base_url: $("#llm-base-url").value.trim(), llm_api_key: $("#llm-api-key").value.trim(), llm_model: $("#llm-model").value.trim()};
}
function connectionStatus(message = "", error = false) {
  const status = $("#llm-test-status");
  status.classList.toggle("error", error);
  status.setAttribute("role", error ? "alert" : "status");
  status.setAttribute("aria-live", error ? "assertive" : "polite");
  status.textContent = message;
}
$("#open-settings").addEventListener("click", () => action(async () => {
  const settings = await api("/api/settings", undefined, "GET");
  settingsForm.reset();
  $("#settings-photo-preview").dataset.version = settings.photo_updated_at || "";
  renderSettingsPhoto(settings.has_photo);
  for (const name of ["llm_provider", "llm_base_url", "llm_model", "writing_rules"]) settingsForm.elements[name].value = settings[name];
  for (const name of profileFields) settingsForm.elements[name].value = settings.profile[name] || "";
  settingsUsesSecureStorage = settings.api_key_storage === "system_keyring";
  const keyStatus = settings.has_api_key ? `已保存密钥 ${settings.api_key_masked}，留空保持不变。` : "尚未保存密钥。";
  $("#api-key-status").textContent = settingsUsesSecureStorage ? keyStatus : `${keyStatus} 当前服务尚未升级安全存储，请重启项目后再保存设置。`;
  $("#api-key-status").classList.toggle("amber-text", !settingsUsesSecureStorage);
  $("#settings-storage-note").textContent = settingsUsesSecureStorage
    ? "个人档案保存在本机数据库；API Key 单独保存在系统钥匙串或凭据管理器中，不写入数据库。测试连接会请求所填接口；采编会把档案、写作要求和所选材料发送给该服务商。"
    : "当前服务仍使用旧版密钥存储，设置保存暂不可用。重新启动项目后会迁移到系统安全存储；个人档案仍保存在本机数据库。";
  connectionStatus();
  $(".form-error", settingsForm).hidden = true;
  cleanDialog(settingsDialog);
  settingsDialog.showModal();
}));
$("#upload-photo-btn").addEventListener("click", () => $("#photo-file-input").click());
$("#photo-file-input").addEventListener("change", event => {
  const file = event.currentTarget.files[0];
  event.currentTarget.value = "";
  if (!file) return;
  action(async () => {
    $("#photo-error").hidden = true;
    if (file.size > 3 * 1024 * 1024) throw new Error("证件照大小不能超过 3MB，请压缩后上传。");
    if (!new Set(["image/jpeg", "image/png", "image/webp"]).has(file.type)) throw new Error("仅支持 JPG、PNG、WebP 格式的证件照。");
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("照片读取失败，请重新选择文件。"));
      reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
      reader.readAsDataURL(file);
    });
    const result = await api("/api/settings/photo", {
      filename: file.name, mime_type: file.type, data_base64: encoded,
    });
    $("#settings-photo-preview").dataset.version = result.photo_updated_at;
    renderSettingsPhoto(true);
    document.dispatchEvent(new Event("photo-updated"));
    notice("证件照已保存到本机数据库。");
  }, null, $("#photo-error"));
});
$("#remove-photo-btn").addEventListener("click", async () => {
  if (!await ask("移除本机保存的个人证件照？已经投递的岗位仍会保留当时冻结的照片。")) return;
  action(async () => {
    await api("/api/settings/photo", {}, "DELETE");
    renderSettingsPhoto(false);
    document.dispatchEvent(new Event("photo-updated"));
    notice("个人证件照已移除；已投递照片快照不受影响。");
  });
});
$("#photo-file-input").addEventListener("click", () => { $("#photo-error").hidden = true; });
$("#llm-provider").addEventListener("change", event => {
  const preset = providerPresets[event.target.value];
  if (preset) [$("#llm-base-url").value, $("#llm-model").value] = preset;
  connectionStatus();
  markDialogDirty(settingsDialog);
});
for (const field of ["#llm-base-url", "#llm-model", "#llm-api-key"]) {
  $(field).addEventListener("input", () => connectionStatus());
}
$("#test-llm-btn").addEventListener("click", () => {
  const data = connectionInput();
  action(async () => {
    const button = $("#test-llm-btn");
    button.textContent = "正在连接…";
    connectionStatus();
    try {
      const result = await api("/api/settings/test-llm", data);
      connectionStatus(`连接成功 · ${result.model} · ${result.latency_ms} ms`);
    } catch (err) {
      connectionStatus(err.message, true);
    } finally { button.textContent = "测试连接"; }
  }, settingsForm);
});
settingsForm.addEventListener("submit", event => {
  event.preventDefault();
  if (!settingsUsesSecureStorage) {
    connectionStatus("请先重新启动项目，启用系统安全存储后再保存设置。", true);
    return;
  }
  const values = Object.fromEntries(new FormData(settingsForm));
  const profile = Object.fromEntries(profileFields.map(name => [name, values[name]]));
  const data = {...connectionInput(), llm_provider: values.llm_provider, writing_rules: values.writing_rules, profile};
  action(async () => {
    await api("/api/settings", data, "PUT");
    settingsForm.elements.llm_api_key.value = "";
    cleanDialog(settingsDialog);
    settingsDialog.close();
    notice("设置与个人档案已保存。");
  }, settingsForm);
});
settingsDialog.addEventListener("close", () => { $("#llm-api-key").value = ""; });

const STARTER_EXPERIENCE_MARKDOWN = "## 背景\n\n\n## 任务\n\n\n## 行动\n\n\n## 结果\n";
function hasSubstantiveDraft(text) {
  return text.split(/\r?\n/).some(line => line.trim() && !/^\s*(?:#{1,6}(?:\s.*)?|[-*_ ]{3,})\s*$/.test(line));
}

let openExperienceDialog = null;
if ($("#experience-dialog")) {
  const dialog = $("#experience-dialog");
  const form = $("#experience-form");
  const markdown = $("[name=content_markdown]", form);
  const narrative = $("#experience-narrative");
  let editing = null;
  let dialogMode = "standard";
  let activeTab = "narrative";
  let lastIntakeMode = "standard";
  let attachedMaterials = [];
  let newMaterialIds = new Set();
  let previousExperienceMarkdown = null;
  let followupState = null;
  let unmergedNarrative = false;
  let categoryTouched = false;
  let saveOptions = {fromWorkspace: false, isExistingWorkspaceRef: false, referencedVersion: null, onSaved: null};

  function syncIntakeUi() {
    $("#intake-tab-narrative").textContent = editing ? "追加进展 / 补充事实" : "打字自述录入";
    $("#intake-tab-materials").textContent = attachedMaterials.length ? `挂载原始材料 (${attachedMaterials.length})` : "挂载原始材料";
    $$("[data-intake-tab]", form).forEach(tab => {
      const selected = tab.dataset.intakeTab === activeTab;
      tab.classList.toggle("selected", selected);
      tab.setAttribute("aria-pressed", String(selected));
    });
    $("#narrative-intake-box").hidden = activeTab !== "narrative";
    $("#materials-intake-box").hidden = activeTab !== "materials";
    if (editing) {
      $("#narrative-box-title").textContent = "本次新增进展或补充细节（打字自述）";
      $("#narrative-mode-badge").textContent = "无损增量融合";
      $("#narrative-box-hint").textContent = "直接打字描述新进展、补充细节或指标更新（无需按 STAR 格式）；AI 会将新内容增量融入下方现有正文，保留其余已确认事实不变。";
      narrative.placeholder = "例如：新增了离线黄金集盲测与线上 24h 回复率护栏指标；或将原来运行一个月 500 条记录更新为运行两月累计约千条记录……";
      $("#run-narrative-intake-btn").textContent = "AI 增量融入正文";
      $("#narrative-to-draft-btn").textContent = "不调 AI，追加到正文手改";
      $("#experience-markdown-label").textContent = `当前经历正文（基线 v${editing.version}）`;
      $("#experience-dialog-title").textContent = dialogMode === "incremental" ? `更新经历进展 · v${editing.version}` : `编辑经历 · v${editing.version}`;
    } else {
      $("#narrative-box-title").textContent = "个人自述讲述";
      $("#narrative-mode-badge").textContent = "无需按格式填写";
      $("#narrative-box-hint").textContent = "像平时跟人介绍一样直接打字讲述即可：当时做什么事、你具体负责哪部分、用了什么工具或方法、最后做出了什么交付物或效果。";
      narrative.placeholder = "例如：去年暑假我在某电商平台做内容标注实习生，主要评估大模型生成的商品图、短视频和文案。两个月大概处理了三千多条数据，把常见的物体变形、常识错误归纳成结构化报告反馈给算法团队优化 Prompt……";
      $("#run-narrative-intake-btn").textContent = "AI 从自述提炼 STAR";
      $("#narrative-to-draft-btn").textContent = "不调 AI，直接转入正文手改";
      $("#experience-markdown-label").textContent = "经历正文";
      $("#experience-dialog-title").textContent = dialogMode === "narrative" ? "自述录入经历" : "新增经历";
    }
    const showWorkspaceSync = Boolean(saveOptions.fromWorkspace && editing && saveOptions.isExistingWorkspaceRef);
    $("#workspace-sync-option").hidden = !showWorkspaceSync;
    if (saveOptions.fromWorkspace && editing) {
      const nextVersion = editing.version + 1;
      if (showWorkspaceSync && saveOptions.referencedVersion && saveOptions.referencedVersion < editing.version) {
        $("#experience-version-hint").textContent = `公共库当前为 v${editing.version}（本岗位原引用 v${saveOptions.referencedVersion}）；保存后将升至 v${nextVersion}。`;
      } else if (showWorkspaceSync) {
        $("#experience-version-hint").textContent = `保存后公共库将升至 v${nextVersion}；勾选上方同步不会覆盖右侧已编辑的简历正文。`;
      } else {
        $("#experience-version-hint").textContent = `保存后公共库将升至 v${nextVersion}，当前岗位勾选该经历时会自动使用新版事实。`;
      }
    } else if (saveOptions.fromWorkspace) {
      $("#experience-version-hint").textContent = "保存后将写入公共经历库，并自动在当前岗位勾选这段经历。";
    } else {
      $("#experience-version-hint").textContent = "修改正文或材料关联后版本号 +1；岗位会收到更新提醒，已有简历不会自动改写。";
    }
  }

  function showMaterials() {
    const list = $("#attached-materials-list");
    list.replaceChildren();
    attachedMaterials.forEach(material => {
      const row = node("li", "", "material-row");
      row.append(node("span", `${material.filename} (${material.char_count.toLocaleString("zh-CN")} 字符)`));
      const remove = node("button", "移除", "text-button");
      remove.type = "button";
      remove.setAttribute("aria-label", `移除 ${material.filename}`);
      remove.addEventListener("click", () => {
        if (busy) return;
        attachedMaterials = attachedMaterials.filter(item => item.id !== material.id);
        showMaterials();
        syncIntakeUi();
        markDialogDirty(dialog);
      });
      row.append(remove);
      list.append(row);
    });
    syncIntakeUi();
  }
  function showFollowups(result) {
    followupState = result;
    const questions = result?.follow_up_questions || [];
    $("#intake-followup-panel").hidden = !result || questions.length === 0;
    $("#intake-questions").replaceChildren();
    if (!result) return;
    $("#intake-completeness-note").textContent = result.completeness_note;
    questions.forEach((question, index) => {
      const label = node("label", `${index + 1}. ${question.aspect} · ${question.question}`);
      const input = document.createElement("input");
      input.type = "text";
      input.maxLength = 3000;
      input.dataset.followupQuestion = question.question;
      input.placeholder = question.placeholder;
      input.value = question.answer || "";
      label.append(input);
      $("#intake-questions").append(label);
    });
  }
  function experienceError(message) {
    const error = $(".form-error", form);
    error.textContent = message;
    error.hidden = false;
  }
  $$("[data-intake-tab]", form).forEach(tab => tab.addEventListener("click", () => {
    activeTab = tab.dataset.intakeTab;
    syncIntakeUi();
    if (activeTab === "narrative") narrative.focus();
  }));
  narrative.addEventListener("input", () => {
    unmergedNarrative = Boolean(narrative.value.trim());
  });
  form.elements.category.addEventListener("change", () => {
    categoryTouched = true;
  });
  $("#narrative-to-draft-btn").addEventListener("click", () => {
    const raw = narrative.value.trim();
    if (!raw) {
      experienceError("请先在自述框中输入要整理或补充的内容。");
      narrative.focus();
      return;
    }
    $(".form-error", form).hidden = true;
    const bullets = raw.split(/\r?\n+/).map(line => line.trim()).filter(Boolean)
      .map(line => /^(?:[-*+]\s|\d+[.)]\s)/.test(line) ? line : `- ${line}`).join("\n");
    if (!hasSubstantiveDraft(markdown.value)) {
      markdown.value = `## 背景\n待补充\n\n## 任务\n待补充\n\n## 行动\n${bullets}\n\n## 结果\n待补充\n`;
    } else {
      const resultHeading = markdown.value.match(/^##[ \t]+结果[ \t]*$/m);
      if (resultHeading && resultHeading.index !== undefined) {
        const index = resultHeading.index;
        markdown.value = `${markdown.value.slice(0, index).trimEnd()}\n${bullets}\n\n${markdown.value.slice(index)}`;
      } else {
        markdown.value = `${markdown.value.trimEnd()}\n${bullets}\n`;
      }
    }
    narrative.value = "";
    unmergedNarrative = false;
    markDialogDirty(dialog);
    markdown.focus();
    notice("自述内容已转入下方经历正文，请核对或补充 STAR 各段后保存。");
  });

  async function runIntake({source = "toolbar", withAnswers = false} = {}) {
    if ($("#pasted-material-text").value.trim()) { experienceError("请先点击“添加片段”，将粘贴的材料挂载后再梳理。"); return; }
    const answers = withAnswers ? $$("[data-followup-question]", form)
      .filter(input => input.value.trim()).map(input => ({question: input.dataset.followupQuestion, answer: input.value.trim()})) : [];
    if (withAnswers && !answers.length) { experienceError("请至少填写一项补充细节。"); return; }
    const narrativeText = narrative.value.trim();
    if (source === "narrative" && !narrativeText && !attachedMaterials.length) {
      experienceError(editing ? "请先填写本次新增进展或挂载新材料。" : "请先在自述框中打字讲述这段经历。");
      narrative.focus();
      return;
    }
    let intakeMode = "standard";
    if (withAnswers) {
      intakeMode = lastIntakeMode;
    } else if (source === "narrative" || (unmergedNarrative && narrativeText)) {
      intakeMode = editing && hasSubstantiveDraft(markdown.value) ? "incremental" : "narrative";
    }
    const sendNarrative = withAnswers
      ? (intakeMode === "narrative" ? narrativeText : "")
      : narrativeText;
    const data = {
      title: form.elements.title.value,
      category: form.elements.category.value,
      content_markdown: markdown.value,
      narrative_text: sendNarrative,
      intake_mode: intakeMode,
      material_ids: attachedMaterials.map(item => item.id),
      supplementary_answers: answers,
      user_instruction: $("#intake-instruction").value.trim(),
    };
    const before = {
      markdown: markdown.value,
      narrative: narrative.value,
      unmergedNarrative,
      title: form.elements.title.value,
      category: form.elements.category.value,
      categoryTouched,
      followups: followupState ? {...followupState, follow_up_questions: followupState.follow_up_questions.map((q, index) => ({...q, answer: $$("[data-followup-question]", form)[index].value}))} : null,
    };
    await action(async () => {
      const button = withAnswers ? $("#apply-followup-btn") : (source === "narrative" ? $("#run-narrative-intake-btn") : $("#run-intake-btn"));
      const label = button.textContent;
      button.textContent = intakeMode === "incremental" ? "正在增量融入..." : "正在梳理...";
      form.setAttribute("aria-busy", "true");
      try {
        const result = await api("/api/agent/experiences/intake", data);
        previousExperienceMarkdown = before;
        lastIntakeMode = intakeMode;
        markdown.value = result.structured_star_markdown;
        if (!form.elements.title.value.trim()) form.elements.title.value = result.title_suggestion;
        if (!editing && !categoryTouched && result.category_suggestion) form.elements.category.value = result.category_suggestion;
        if (intakeMode === "incremental" && !withAnswers) narrative.value = "";
        unmergedNarrative = false;
        $("#undo-intake-btn").hidden = false;
        showFollowups(result);
        if (!result.follow_up_questions.length) {
          notice(intakeMode === "incremental" ? "新增进展已无损融入下方 STAR 正文，请核对后保存。" : "经历已梳理为 STAR 结构，核心要素完整，可直接核对并保存。");
        }
        markDialogDirty(dialog);
        if ($("#experience-preview-details").open) $("#experience-preview").innerHTML = await api("/api/preview", {text: markdown.value});
      } finally {
        button.textContent = label;
        form.removeAttribute("aria-busy");
      }
    }, form);
  }
  $("#run-narrative-intake-btn").addEventListener("click", () => runIntake({source: "narrative"}));
  $("#run-intake-btn").addEventListener("click", () => runIntake({source: "toolbar"}));
  $("#apply-followup-btn").addEventListener("click", () => runIntake({withAnswers: true}));
  $("#dismiss-intake-followup-btn").addEventListener("click", () => {
    $("#intake-followup-panel").hidden = true;
    $("#experience-markdown").focus();
  });
  $("#undo-intake-btn").addEventListener("click", async () => {
    if (!previousExperienceMarkdown) return;
    markdown.value = previousExperienceMarkdown.markdown;
    narrative.value = previousExperienceMarkdown.narrative;
    unmergedNarrative = previousExperienceMarkdown.unmergedNarrative;
    form.elements.title.value = previousExperienceMarkdown.title;
    form.elements.category.value = previousExperienceMarkdown.category;
    categoryTouched = previousExperienceMarkdown.categoryTouched;
    showFollowups(previousExperienceMarkdown.followups);
    previousExperienceMarkdown = null;
    $("#undo-intake-btn").hidden = true;
    markDialogDirty(dialog);
    if ($("#experience-preview-details").open) {
      try { $("#experience-preview").innerHTML = await api("/api/preview", {text: markdown.value}); }
      catch (err) { notice(err.message, true); }
    }
  });
  $("#upload-material-btn").addEventListener("click", () => $("#material-file-input").click());
  $("#material-file-input").addEventListener("change", event => {
    const files = [...event.target.files];
    event.target.value = "";
    action(async () => {
      for (const file of files) {
        if (attachedMaterials.length >= 50) throw new Error("每段经历最多挂载 50 份材料。");
        if (file.size > 50 * 1024 * 1024) throw new Error(`${file.name} 超过 50 MB，请拆分后上传。`);
        const content_base64 = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(",")[1]);
          reader.onerror = () => reject(new Error("无法读取文件，请重新选择。"));
          reader.readAsDataURL(file);
        });
        const material = await api("/api/materials", {filename: file.name, content_base64});
        attachedMaterials.push(material);
        newMaterialIds.add(material.id);
        showMaterials();
        markDialogDirty(dialog);
      }
    }, form);
  });
  $("#paste-material-btn").addEventListener("click", event => {
    const panel = $("#paste-material-panel");
    panel.hidden = !panel.hidden;
    event.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) $("#pasted-material-name").focus();
  });
  $("#save-pasted-material-btn").addEventListener("click", () => {
    const data = {filename: $("#pasted-material-name").value.trim() || "材料片段.txt", content_text: $("#pasted-material-text").value};
    action(async () => {
      if (attachedMaterials.length >= 50) throw new Error("每段经历最多挂载 50 份材料。");
      const material = await api("/api/materials", data);
      attachedMaterials.push(material);
      newMaterialIds.add(material.id);
      showMaterials();
      markDialogDirty(dialog);
      $("#pasted-material-name").value = "";
      $("#pasted-material-text").value = "";
      $("#paste-material-panel").hidden = true;
      $("#paste-material-btn").setAttribute("aria-expanded", "false");
    }, form);
  });
  dialog.addEventListener("close", () => {
    const discarded = [...newMaterialIds];
    newMaterialIds = new Set();
    // Only newly uploaded, unsaved materials are discarded. Saved attachments stay intact.
    discarded.forEach(id => api(`/api/materials/${id}`, {}, "DELETE").catch(() => {}));
  });

  openExperienceDialog = ({
    experience = null,
    mode = "standard",
    fromWorkspace = false,
    isExistingWorkspaceRef = false,
    referencedVersion = null,
    gapHint = "",
    onSaved = null,
  } = {}) => {
    editing = experience;
    dialogMode = mode;
    activeTab = mode === "standard" ? "materials" : "narrative";
    lastIntakeMode = mode;
    saveOptions = {fromWorkspace, isExistingWorkspaceRef, referencedVersion, onSaved};
    form.reset();
    $("[name=title]", form).value = editing?.title || "";
    $("[name=category]", form).value = editing?.category || "项目";
    $("[name=content_markdown]", form).value = editing?.content_markdown || STARTER_EXPERIENCE_MARKDOWN;
    narrative.value = "";
    unmergedNarrative = false;
    categoryTouched = Boolean(editing);
    $(".form-error", form).hidden = true;
    $("#experience-gap-context").hidden = !gapHint;
    $("#experience-gap-context-text").textContent = gapHint;
    $("#experience-preview-details").open = false;
    $("#sync-after-save-toggle").checked = true;
    attachedMaterials = [...(editing?.materials || [])];
    newMaterialIds = new Set();
    previousExperienceMarkdown = null;
    showMaterials();
    showFollowups(null);
    $("#intake-instruction").value = "";
    $("#undo-intake-btn").hidden = true;
    $("#paste-material-panel").hidden = true;
    $("#paste-material-btn").setAttribute("aria-expanded", "false");
    syncIntakeUi();
    cleanDialog(dialog);
    dialog.showModal();
    if (activeTab === "narrative") narrative.focus();
  };

  form.addEventListener("submit", event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    data.material_ids = attachedMaterials.map(item => item.id);
    if ($("#pasted-material-text").value.trim()) {
      experienceError("还有未添加的材料片段，请先点击“添加片段”或清空片段内容。");
      return;
    }
    if (unmergedNarrative && narrative.value.trim()) {
      experienceError("自述框中还有未融入正文的内容，请先点击「AI 提炼 / 融入正文」或「不调 AI 转入正文手改」。");
      return;
    }
    if (!hasSubstantiveDraft(data.content_markdown || "")) {
      experienceError("经历正文还没有实际内容，请先通过自述提炼、材料梳理或直接填写正文后再保存。");
      return;
    }
    if (editing) data.expected_version = editing.version;
    const syncToWorkspace = $("#sync-after-save-toggle").checked;
    action(async () => {
      const saved = await api(editing ? `/api/experiences/${editing.id}` : "/api/experiences", data, editing ? "PUT" : "POST");
      const unused = [...newMaterialIds].filter(id => !data.material_ids.includes(id));
      newMaterialIds.clear();
      await Promise.allSettled(unused.map(id => api(`/api/materials/${id}`, {}, "DELETE")));
      if (saveOptions.onSaved) {
        await saveOptions.onSaved(saved, {isNew: !editing, syncToWorkspace});
        cleanDialog(dialog);
        dialog.close();
      } else {
        cleanDialog(dialog);
        location.reload();
      }
    }, form);
  });
  $("#experience-preview-details").addEventListener("toggle", async event => {
    if (!event.currentTarget.open) return;
    try { $("#experience-preview").innerHTML = await api("/api/preview", {text: $("[name=content_markdown]", form).value}); }
    catch (err) { notice(err.message, true); }
  });
}

if ($("#experience-data")) {
  const experiences = JSON.parse($("#experience-data").textContent);
  const findExp = id => experiences.find(item => item.id === Number(id)) || null;
  $("#new-experience")?.addEventListener("click", () => openExperienceDialog?.({mode: "standard"}));
  $("#new-narrative-experience")?.addEventListener("click", () => openExperienceDialog?.({mode: "narrative"}));
  $("#first-experience")?.addEventListener("click", () => openExperienceDialog?.({mode: "standard"}));
  $("#first-narrative-experience")?.addEventListener("click", () => openExperienceDialog?.({mode: "narrative"}));
  $$("[data-update-experience]").forEach(button => button.addEventListener("click", () => {
    const exp = findExp(button.dataset.updateExperience);
    if (exp) openExperienceDialog?.({experience: exp, mode: "incremental"});
  }));
  $$("[data-edit-experience]").forEach(button => button.addEventListener("click", () => {
    const exp = findExp(button.dataset.editExperience);
    if (exp) openExperienceDialog?.({experience: exp, mode: "standard"});
  }));
  $$('[data-archive]').forEach(button => button.addEventListener("click", () => action(async () => {
    await api(`/api/experiences/${button.dataset.archive}/archive`, {archived: button.dataset.value === "true"});
    location.reload();
  })));
  $$('[data-delete-experience]').forEach(button => button.addEventListener("click", async () => {
    if (!await ask(`永久删除「${button.dataset.title}」及其关联原始材料？删除后无法恢复；岗位已保存的引用副本和投递快照会保留。`)) return;
    action(async () => {
      await api(`/api/experiences/${button.dataset.deleteExperience}`, {confirmed: true}, "DELETE");
      location.reload();
    });
  }));
}

if ($("#workspace-data")) {
  let workspace = JSON.parse($("#workspace-data").textContent);
  const frozen = workspace.status === "submitted";
  const editable = !frozen && !workspace.archived_at;
  const id = workspace.id;
  const editor = $("#resume-markdown");
  const photoToggle = $("#show-photo-toggle");
  const previewPaper = $("#pdf-preview-page");
  let layoutDensity = workspace.layout_density || "standard";
  let savedPreviewSelection = "";
  const pdfPreview = mountResumePreview(
    `/api/workspaces/${id}/pdf`,
    () => editable ? {text: editor.value, show_photo: photoToggle.checked, layout_density: layoutDensity} : null,
    Boolean((frozen ? workspace.snapshot.frozen_markdown : workspace.resume_markdown).trim()),
  );
  function updatePreview() {
    savedPreviewSelection = "";
    pdfPreview.schedule();
  }
  $$(".density-tab").forEach(button => {
    button.addEventListener("click", () => {
      if (!editable || button.dataset.density === layoutDensity) return;
      layoutDensity = button.dataset.density;
      $$(".density-tab").forEach(tab => {
        tab.classList.toggle("selected", tab === button);
        tab.setAttribute("aria-pressed", String(tab === button));
      });
      setDirty(true);
      updateEvalFreshness();
      updatePreview();
    });
  });
  $("#toggle-source-panel-btn")?.addEventListener("click", () => {
    const studio = $("#studio");
    const collapsed = studio.classList.toggle("source-collapsed");
    $("#toggle-source-panel-btn").setAttribute("aria-expanded", String(!collapsed));
    $("#toggle-source-panel-label").textContent = collapsed ? "展开左侧栏" : "收起左侧栏";
    window.dispatchEvent(new Event("resize"));
  });
  window.addEventListener("resize", () => {
    $$(".visual-bullet-input").forEach(syncTextareaRows);
  });
  let previousResumeMarkdown = null;
  function setResume(markdown) {
    if (markdown.length > 100000) { notice("正文超过 10 万字符，请精简后再插入。", true); return; }
    previousResumeMarkdown = editor.value;
    showUndo();
    setMarkdown(markdown);
  }
  function showUndo() {
    $("#undo-tailor-btn").hidden = previousResumeMarkdown === null;
  }
  function reportIsCurrent() {
    const input = workspace.agent_state?.eval_input;
    if (!input) return false;
    const markdown = frozen ? workspace.snapshot.frozen_markdown : (editable ? editor.value : workspace.resume_markdown);
    const jd = frozen ? workspace.snapshot.context.jd_text : (editable ? $("#jd-text").value : workspace.jd_text);
    const refs = frozen ? workspace.snapshot.context.experience_refs : workspace.refs;
    const selected = !editable ? refs.map(ref => ref.experience_id) : $$('[name=experience_ids]:checked').map(el => Number(el.value));
    if (input.resume_markdown !== markdown || input.jd_text !== jd || (input.layout_density || "standard") !== layoutDensity ||
        JSON.stringify([...selected].sort((a, b) => a - b)) !== JSON.stringify([...(input.experience_ids || [])].sort((a, b) => a - b))) return false;
    return (input.source_experiences || []).every(source => {
      const ref = refs.find(item => item.experience_id === source.id);
      const currentVersion = ref?.referenced_version || Number($(`[name=experience_ids][value="${source.id}"]`)?.dataset.version);
      return currentVersion === source.version;
    });
  }
  function updateEvalFreshness() {
    const note = $("#eval-freshness");
    const current = reportIsCurrent();
    if (note) {
      note.textContent = current ? "报告对应当前正文、JD、引用版本与排版密度。" : "此报告对应先前版本。正文、JD、选材或排版密度已变化，请重新评估。";
      note.className = current ? "form-hint" : "eval-warning";
    }
    const citation = $("#eval-citation-state");
    if (citation) {
      const passed = current && workspace.agent_state?.eval_report?.citation_check_passed;
      citation.textContent = !current ? "旧报告的引用结论不适用于当前正文。" : passed
        ? "事实引用编号校验通过；仍需人工核对内容与数字。" : "当前正文没有可验证的逐句引用，或存在引用问题。";
      citation.className = `citation-state ${passed ? "good" : "low"}`;
    }
  }
  function renderAgentEvalPanel() {
    const container = $("#agent-eval-container");
    const openDetails = new Set($$(".trace-details[open]", container).map(details => details.id));
    container.replaceChildren();
    const state = workspace.agent_state || {};
    const trace = state.tailoring_trace;
    const report = state.eval_report;
    if (!trace && !report) {
      container.append(node("p", "完成一次定制或评估后，这里会显示策略、关键词和事实来源。", "form-hint"));
      return;
    }
    if (report) {
      const hero = node("div", "", "eval-hero");
      const overallTone = report.overall_score >= 80 ? "good" : report.overall_score < 60 ? "low" : "";
      hero.append(
        node("strong", `${report.overall_score}`, `eval-overall-score ${overallTone}`),
        (() => {
          const meta = node("div", "", "eval-hero-meta");
          meta.append(
            node("span", "综合质量评分"),
            node("small", new Date(report.evaluated_at).toLocaleString("zh-CN"), "muted"),
          );
          return meta;
        })(),
      );
      container.append(hero);
      const freshness = node("p", "", "form-hint");
      freshness.id = "eval-freshness";
      container.append(freshness);
      const scores = node("div", "", "eval-meters");
      [["事实忠实度", report.faithfulness_score], ["JD 匹配度", report.jd_alignment_score],
        ["表达含金量", report.impact_score]].forEach(([label, score]) => {
        const tone = score >= 80 ? "good" : score < 60 ? "low" : "";
        const row = node("div", "", "eval-meter-row");
        const head = node("div", "", "eval-meter-head");
        head.append(node("span", label), node("strong", `${score}`, `score-badge ${tone}`));
        const track = node("div", "", `eval-meter-track ${tone}`);
        track.setAttribute("aria-hidden", "true");
        const filled = Math.round(Math.max(0, Math.min(100, Number(score) || 0)) / 10);
        for (let seg = 1; seg <= 10; seg++) {
          track.append(node("span", "", `meter-seg${seg <= filled ? " filled" : ""}`));
        }
        row.append(head, track);
        scores.append(row);
      });
      container.append(scores);
      const citation = node("p", report.citation_check_passed
        ? "事实引用编号校验通过；仍需人工核对内容与数字。"
        : "当前正文没有可验证的逐句引用，或存在引用问题。", `citation-state ${report.citation_check_passed ? "good" : "low"}`);
      citation.id = "eval-citation-state";
      container.append(citation);
      updateEvalFreshness();
      container.append(node("p", "规则评分仅供检查：关键词覆盖与数字出处不能证明语义真实。", "form-hint"));
    }
    if (trace) renderTailoringTrace(container, trace, openDetails);
    if (report) {
      if (report.hit_keywords?.length) {
        container.append(node("h3", "已覆盖关键词"));
        const tags = node("div", "", "eval-tags");
        report.hit_keywords.forEach(word => tags.append(node("span", word, "eval-tag")));
        container.append(tags);
      }
      if (report.missing_keywords?.length) {
        container.append(node("h3", "尚未覆盖的 JD 关键词"));
        const tags = node("div", "", "eval-tags");
        report.missing_keywords.forEach(word => tags.append(node("span", word, "eval-tag muted-tag")));
        container.append(tags);
      }
      if (report.cliche_words_found?.length) {
        container.append(node("p", `表达提醒：${report.cliche_words_found.join("、")}`, "eval-warning"));
      }
      if (report.issues?.length) {
        const issues = node("div", "", "eval-issues");
        report.issues.forEach(issue => {
          const item = node("div", "", "eval-issue");
          item.append(node("strong", issue.message), node("p", issue.suggestion));
          issues.append(item);
        });
        container.append(issues);
      }
    }
  }

  function renderTailoringTrace(container, trace, openDetails) {
    const strategy = node("div", "", "strategy-card");
    if (trace.target_persona) {
      strategy.append(node("h3", "目标人设主线"), node("strong", trace.target_persona));
    }
    strategy.append(node("h3", "最近一次定制策略"), node("p", trace.strategy_summary, "strategy-summary"));
    container.append(strategy);

    const sources = new Map((trace.source_experiences || []).map(exp => [exp.id, exp]));
    const sourceFacts = new Map([...sources.values()].flatMap(exp => (exp.facts || []).map(fact => [fact.fact_id, fact])));
    function factChips(ids, showText = false) {
      const list = node("div", "", "trace-facts");
      for (const id of ids) {
        const fact = sourceFacts.get(id);
        const badge = node("span", "[" + id + "]", "fact-id");
        list.append(badge);
        if (fact) {
          const label = fact.topic || fact.section || "通用";
          badge.title = label + "：" + fact.text;
          if (showText) list.append(node("span", fact.text, "trace-source"));
        }
      }
      return list;
    }
    function traceDetails(id, title) {
      const details = document.createElement("details");
      details.id = id;
      details.className = "trace-details";
      details.open = openDetails.has(id);
      details.append(node("summary", title));
      return details;
    }
    const gapStatuses = [
      ["matched", "已匹配", "matched"],
      ["expression_gap", "表达缺口 · 改简历可补救", "expression"],
      ["true_gap", "真实缺口 · 建议面试兜底", "true-gap"],
    ];
    if (trace.jd_gap_matrix?.length) {
      const matrix = node("div", "", "gap-matrix");
      for (const [status, label, tone] of gapStatuses) {
        for (const gap of trace.jd_gap_matrix.filter(item => item.status === status)) {
          const card = node("article", "", "gap-card");
          card.append(node("span", label, "gap-badge " + tone), node("strong", gap.requirement));
          if (gap.evidence_fact_ids?.length) card.append(factChips(gap.evidence_fact_ids));
          if (status === "true_gap") card.append(node("p", "当前资料无证据支持，勿编造进简历。", "form-hint"));
          if (gap.action_hint) card.append(node("p", gap.action_hint));
          if (editable && status === "expression_gap" && gap.evidence_fact_ids?.length) {
            const expId = gap.evidence_fact_ids.map(factId => {
              const match = /^EXP(\d+)_/i.exec(factId);
              return match ? Number(match[1]) : null;
            }).find(candidate => candidate && !workspace.refs.find(r => r.experience_id === candidate)?.source_deleted);
            if (expId) {
              const supplement = node("button", "＋ 补充该经历事实", "text-button gap-update-btn");
              supplement.type = "button";
              supplement.addEventListener("click", () => openWorkspaceExperienceUpdate(
                expId,
                `${gap.requirement}${gap.action_hint ? " — " + gap.action_hint : ""}`,
              ));
              card.append(supplement);
            }
          }
          matrix.append(card);
        }
      }
      container.append(node("h3", "JD 缺口诊断"), matrix);
    } else if (trace.skill_gaps?.length) {
      const gaps = node("div", "", "eval-issues");
      for (const gap of trace.skill_gaps) {
        const item = node("div", "", "eval-issue");
        item.append(node("strong", gap.missing_skill + " · " + gap.jd_requirement), node("p", gap.transferable_hint));
        gaps.append(item);
      }
      container.append(node("h3", "能力差距"), gaps);
    }

    const sections = trace.tailored_experiences || [];
    const dropped = trace.dropped_facts || [];
    const omitted = sections.filter(section => section.relevance_tier === "omit");
    if (dropped.length || omitted.length) {
      const details = traceDetails("dropped-facts-details", "查看已主动舍弃的无关事实（" + dropped.length + " 条）");
      for (const item of dropped) {
        const row = node("article", "", "trace-item");
        row.append(factChips([item.fact_id], true), node("p", item.reason, "drop-reason"));
        details.append(row);
      }
      if (omitted.length) {
        details.append(node("h3", "已略去的经历"));
        for (const section of omitted) {
          const row = node("article", "", "trace-item");
          row.append(node("p", section.experience_title));
          if (section.rationale) row.append(node("p", section.rationale, "form-hint"));
          details.append(row);
        }
      }
      container.append(details);
    }
    if (sections.length) {
      const details = traceDetails("bullet-trace-details", "查看逐句事实溯源（生成时版本）");
      const tierLabels = {core: "核心", supporting: "辅助", brief: "精简", omit: "已略去"};
      for (const section of sections) {
        const group = node("section", "", "trace-group");
        const source = sources.get(section.experience_id);
        const heading = node("div", "", "trace-heading");
        heading.append(
          node("h4", section.section_heading + (source ? " · v" + source.version : "")),
          node("span", tierLabels[section.relevance_tier] || "辅助", "trace-tier"),
        );
        group.append(heading);
        if (section.rationale) group.append(node("p", "优先级 " + (section.priority_rank || 1) + " · " + section.rationale, "form-hint"));
        for (const bullet of section.bullets || []) {
          const item = node("article", "", "trace-item");
          item.append(node("p", bullet.bullet_text));
          if (bullet.topic) item.append(node("span", bullet.topic, "topic-badge"));
          item.append(factChips(bullet.source_fact_ids || [], true));
          group.append(item);
        }
        details.append(group);
      }
      container.append(details);
    }
  }
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      notice("已复制段落，可粘贴到右侧简历正文中。");
    } catch { notice("复制失败，请手动选择段落复制。", true); }
  }
  function renderRewrite(card, ref, rewrite) {
    let result = $(`[data-rewrite-results]`, card);
    if (!result) { result = node("div", "", "rewrite-result"); result.dataset.rewriteResults = "true"; card.append(result); }
    result.replaceChildren();
    result.append(node("p", rewrite.rewrite_note, "muted small"));
    result.append(node("pre", rewrite.markdown_block, "rewrite-preview"));
    const facts = node("div", "", "trace-facts");
    rewrite.bullets.forEach(bullet => {
      bullet.source_fact_ids.forEach(factId => {
        const fact = (ref.experience.facts || []).find(item => item.fact_id === factId);
        facts.append(node("span", factId, "fact-id"));
        if (fact) facts.append(node("span", `${fact.section}：${fact.text}`, "trace-source"));
      });
    });
    result.append(facts);
    if (!editable) return;
    const actions = node("div", "", "compact-actions rewrite-actions");
    const copy = node("button", "复制段落", "button small");
    copy.type = "button";
    copy.addEventListener("click", () => copyText(rewrite.markdown_block));
    const replace = node("button", "替换 / 追加到正文", "button small");
    replace.type = "button";
    replace.addEventListener("click", () => {
      if (!editable) return;
      const lines = editor.value.split("\n");
      const tailoredHeading = workspace.agent_state?.tailoring_trace?.tailored_experiences?.find(section => section.experience_id === ref.experience_id)?.section_heading;
      const headingIndex = lines.findIndex(line => {
        const match = line.match(/^###\s+(.+?)\s*$/);
        if (!match) return false;
        const rawHeading = match[1].trim();
        const baseHeading = rawHeading.split(/\s*[|｜]\s*/)[0].replace(/\*\*/g, "").trim();
        return [ref.experience.title, tailoredHeading].includes(rawHeading) || baseHeading === ref.experience.title;
      });
      if (headingIndex < 0) {
        setResume(`${editor.value.trimEnd()}${editor.value.trim() ? "\n\n" : ""}${rewrite.markdown_block}\n`);
        return;
      }
      let end = lines.length;
      for (let index = headingIndex + 1; index < lines.length; index++) {
        if (/^#{1,3}\s+/.test(lines[index])) { end = index; break; }
      }
      let firstContent = headingIndex + 1;
      while (firstContent < end && !lines[firstContent].trim()) firstContent++;
      const hasSubtitle = firstContent < end && !/^\s*(?:[-*+]\s|\d+[.)]\s)/.test(lines[firstContent]);
      const preservedHeader = hasSubtitle ? [lines[headingIndex], lines[firstContent]] : [lines[headingIndex]];
      const rewrittenBullets = rewrite.markdown_block.split("\n").slice(1);
      lines.splice(headingIndex, end - headingIndex, ...preservedHeader, ...rewrittenBullets, "");
      setResume(lines.join("\n"));
    });
    actions.append(copy, replace);
    result.append(actions);
  }
  function showReferences() {
    const container = $("#reference-cards");
    container.replaceChildren();
    const refs = frozen ? workspace.snapshot.context.experience_refs : workspace.refs;
    refs.forEach(ref => {
      const card = node("article", "", "reference-card");
      card.append(node("h3", ref.experience.title));
      const meta = node("div", "", "reference-meta");
      meta.append(node("span", `引用 v${ref.referenced_version}`));
      const facts = ref.experience.facts;
      if (Array.isArray(facts)) meta.append(node("span", `· ${facts.length} 条事实`));
      if (editable) {
        if (!ref.source_deleted && !ref.archived_at) {
          const updateExp = node("button", "＋ 更新经历", "text-button");
          updateExp.type = "button";
          updateExp.addEventListener("click", () => openWorkspaceExperienceUpdate(ref.experience_id));
          meta.append(updateExp);
        }
        const rewriteToggle = node("button", "AI 重写此段", "text-button");
        rewriteToggle.type = "button";
        rewriteToggle.addEventListener("click", () => {
          const box = $(`[data-rewrite-box]`, card);
          box.hidden = !box.hidden;
          if (!box.hidden) $("[data-rewrite-instruction]", box).focus();
        });
        meta.append(rewriteToggle);
      }
      if (ref.source_deleted) meta.append(node("span", "· 公共库原件已删除，保留引用副本", "muted"));
      if (ref.stale && editable) {
        meta.append(node("span", `公共库 v${ref.current_version}`, "amber-text"));
        const sync = node("button", "同步材料", "text-button");
        sync.type = "button";
        sync.addEventListener("click", () => action(async () => {
          const selected = $$('[name=experience_ids]:checked').some(el => Number(el.value) === ref.experience_id);
          if (!selected) throw new Error("这段经历已取消勾选，请先保存草稿以移除引用。");
          await save();
          workspace = await api(`/api/workspaces/${id}/refs/${ref.experience_id}/sync`, {expected_updated_at: workspace.updated_at});
          showReferences();
          renderAgentEvalPanel();
          notice("材料已同步，简历正文未改动。");
        }));
        meta.append(sync);
      }
      card.append(meta);
      const details = document.createElement("details");
      details.append(node("summary", "查看引用内容"));
      if (Array.isArray(facts) && facts.length) {
        const list = node("ul", "", "fact-list");
        list.setAttribute("aria-label", "引用的原子事实");
        facts.forEach(fact => {
          const item = node("li", "", "fact-item");
          item.append(
            node("span", fact.fact_id, "fact-id"),
            node("span", fact.section, "fact-section"),
            node("span", fact.text, "fact-text"),
          );
          list.append(item);
        });
        details.append(list);
      } else {
        details.append(node("pre", ref.experience.content_markdown));
      }
      card.append(details);
      if (editable) {
        const box = node("div", "", "rewrite-box");
        box.hidden = true;
        box.dataset.rewriteBox = "true";
        const input = document.createElement("input");
        input.type = "text";
        input.maxLength = 1000;
        input.placeholder = "局部指令（可选）";
        input.setAttribute("aria-label", `${ref.experience.title} 的重写指令`);
        input.dataset.rewriteInstruction = "true";
        const run = node("button", "确认重写", "button small");
        run.type = "button";
        run.addEventListener("click", () => action(async () => {
          if (!$$('[name=experience_ids]:checked').some(el => Number(el.value) === ref.experience_id)) throw new Error("这段经历已取消勾选，请先重新勾选或保存草稿。");
          run.textContent = "正在重写…";
          startLiveTrace("rewrite", "单段局部重写", 4);
          try {
            const output = await streamApi(`/api/agent/workspaces/${id}/refs/${ref.experience_id}/rewrite?stream=1`, {
              jd_text: $("#jd-text").value, user_instruction: input.value.trim(), layout_density: layoutDensity,
            }, handleLiveTraceEvent);
            const rewriteResult = output.rewrite || output;
            workspace.agent_state = output.agent_state || workspace.agent_state || {};
            workspace.agent_state.section_rewrites ||= {};
            workspace.agent_state.section_rewrites[String(ref.experience_id)] = {
              ...rewriteResult, source_experience: ref.experience, jd_text: $("#jd-text").value,
            };
            renderRewrite(card, ref, rewriteResult);
            renderAgentEvalPanel();
            renderTraceDock();
          } finally { finishLiveTrace(); run.textContent = "确认重写"; }
        }));
        box.append(input, run);
        card.append(box);
        const cached = workspace.agent_state?.section_rewrites?.[String(ref.experience_id)];
        if (cached?.source_experience?.version === ref.referenced_version) renderRewrite(card, ref, cached);
      } else {
        const cached = workspace.agent_state?.section_rewrites?.[String(ref.experience_id)];
        if (cached?.source_experience?.version === ref.referenced_version) renderRewrite(card, ref, cached);
      }
      container.append(card);
    });
    if (!refs.length) container.append(node("p", frozen ? "投递时未引用公共经历。" : "尚未保存引用的经历。", "form-hint"));
    if (editable) $("#stale-banner").hidden = !workspace.refs.some(ref => ref.stale);
  }
  async function handleWorkspaceExperienceSaved(savedExp, {isNew, syncToWorkspace}) {
    const picker = $(".experience-picker");
    if (picker) {
      let checkbox = $(`[name=experience_ids][value="${savedExp.id}"]`, picker);
      if (!checkbox && isNew) {
        $("p.muted", picker)?.remove();
        const row = node("label", "", "checkbox-row");
        checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.name = "experience_ids";
        checkbox.value = String(savedExp.id);
        checkbox.checked = true;
        checkbox.addEventListener("input", () => { setDirty(true); updateEvalFreshness(); });
        const text = document.createElement("span");
        row.append(checkbox, text);
        picker.prepend(row);
      }
      if (checkbox) {
        checkbox.dataset.version = String(savedExp.version);
        const text = checkbox.nextElementSibling;
        if (text) {
          const archivedSuffix = savedExp.archived_at ? " · 已归档" : "";
          text.replaceChildren(
            document.createTextNode(savedExp.title),
            node("small", `${savedExp.category} · 公共库 v${savedExp.version}${archivedSuffix}`),
          );
        }
      }
    }
    if (isNew) {
      setDirty(true);
      updateEvalFreshness();
      notice(`「${savedExp.title}」已存入公共经历库并自动勾选，可生成简历或保存草稿。`);
      return;
    }
    const existingRef = workspace.refs.find(item => item.experience_id === savedExp.id);
    if (existingRef && syncToWorkspace) {
      const synced = await api(`/api/workspaces/${id}/refs/${savedExp.id}/sync`, {expected_updated_at: workspace.updated_at});
      workspace.updated_at = synced.updated_at;
      workspace.refs = synced.refs;
      showReferences();
      renderAgentEvalPanel();
      updateEvalFreshness();
      notice(`「${savedExp.title}」已更新至 v${savedExp.version} 并同步到当前岗位引用。`);
      return;
    }
    if (existingRef) {
      existingRef.current_version = savedExp.version;
      existingRef.stale = savedExp.version > existingRef.referenced_version;
      showReferences();
      renderAgentEvalPanel();
      updateEvalFreshness();
      notice(`「${savedExp.title}」已更新至公共库 v${savedExp.version}；当前岗位保留原引用版本。`);
      return;
    }
    updateEvalFreshness();
    notice(`「${savedExp.title}」已更新至公共库 v${savedExp.version}。`);
  }
  function openWorkspaceExperienceUpdate(experienceId, gapHint = "") {
    if (!editable || !openExperienceDialog) return;
    action(async () => {
      const latest = await api(`/api/experiences/${experienceId}`, undefined, "GET");
      const ref = workspace.refs.find(item => item.experience_id === Number(experienceId));
      openExperienceDialog({
        experience: latest,
        mode: "incremental",
        fromWorkspace: true,
        isExistingWorkspaceRef: Boolean(ref),
        referencedVersion: ref?.referenced_version || null,
        gapHint,
        onSaved: handleWorkspaceExperienceSaved,
      });
    });
  }
  $("#workspace-new-experience")?.addEventListener("click", () => {
    openExperienceDialog?.({
      mode: "narrative",
      fromWorkspace: true,
      onSaved: handleWorkspaceExperienceSaved,
    });
  });

  let liveTrace = null;
  let selectedTraceRunId = null;
  const phaseLabels = {
    context: "上下文隔离",
    thought: "推理摘要",
    tool_call: "工具调用",
    nudge: "策略护栏",
    fallback: "兼容降级",
    hard_gate: "Hard Gate",
  };
  function renderTracePips(current, max) {
    const pips = $("#trace-pill-pips");
    if (!pips) return;
    pips.replaceChildren();
    const total = Math.max(1, Math.min(8, Number(max) || 0));
    if (!max) return;
    for (let index = 1; index <= total; index++) {
      pips.append(node("span", "", `trace-pip${index <= current ? " filled" : ""}`));
    }
  }
  function startLiveTrace(kind, kindLabel, maxSteps) {
    liveTrace = {
      run_id: "live",
      kind,
      kind_label: kindLabel,
      model: "",
      duration_ms: 0,
      max_steps: maxSteps,
      steps_used: 1,
      tool_calls_count: 0,
      tool_protocol_fallback: false,
      running: true,
      progress_label: `${kindLabel}：准备上下文…`,
      context_audit: {},
      hard_gate: null,
      steps: [],
    };
    selectedTraceRunId = "live";
    renderTraceDock();
  }
  function handleLiveTraceEvent(event) {
    if (!liveTrace) return;
    if (event.progress) {
      liveTrace.steps_used = event.progress.current || liveTrace.steps_used;
      liveTrace.max_steps = event.progress.max || liveTrace.max_steps;
      if (event.progress.label) liveTrace.progress_label = event.progress.label;
    }
    if (event.type === "step" && event.trace_step) {
      liveTrace.steps.push(event.trace_step);
      if (event.trace_step.phase === "tool_call") liveTrace.tool_calls_count += 1;
    }
    renderTraceDock();
  }
  function finishLiveTrace() {
    liveTrace = null;
    selectedTraceRunId = workspace.agent_state?.agent_traces?.[0]?.run_id || null;
    renderTraceDock();
  }
  function renderTraceDock() {
    const dock = $("#agent-trace-dock");
    if (!dock) return;
    const savedTraces = Array.isArray(workspace.agent_state?.agent_traces) ? workspace.agent_state.agent_traces : [];
    const allTraces = liveTrace ? [liveTrace, ...savedTraces] : savedTraces;
    const active = allTraces.find(item => item.run_id === selectedTraceRunId) || allTraces[0] || null;
    if (active) selectedTraceRunId = active.run_id;

    const pill = $("#trace-pill-btn");
    const dot = $("#trace-pill-dot");
    const label = $("#trace-pill-label");
    if (liveTrace) {
      dot.className = "trace-dot running";
      pill.dataset.state = "running";
      label.textContent = `${liveTrace.steps_used}/${liveTrace.max_steps} ${liveTrace.progress_label}`;
      renderTracePips(liveTrace.steps_used, liveTrace.max_steps);
    } else if (active) {
      const gate = active.hard_gate || {};
      const gateText = gate.passed ? (gate.repaired ? "门禁修正后通过" : "Hard Gate 通过") : "Hard Gate 拦截";
      dot.className = `trace-dot ${gate.passed ? (gate.repaired ? "warn" : "ok") : "error"}`;
      pill.dataset.state = gate.passed ? "ok" : "error";
      label.textContent = `Agent 轨迹 · ${active.kind_label} · ${active.steps_used}/${active.max_steps} 步 · ${gateText}`;
      renderTracePips(active.steps_used, active.max_steps);
    } else {
      dot.className = "trace-dot idle";
      pill.dataset.state = "idle";
      label.textContent = "Agent 轨迹 · 暂无运行记录";
      renderTracePips(0, 0);
    }

    const tabs = $("#trace-run-tabs");
    tabs.replaceChildren();
    tabs.hidden = allTraces.length <= 1;
    allTraces.forEach(item => {
      const tab = node("button", `${item.running ? "进行中 · " : ""}${item.kind_label} (${item.steps_used}/${item.max_steps})`, `trace-run-tab${item.run_id === active?.run_id ? " selected" : ""}`);
      tab.type = "button";
      tab.dataset.alwaysEnabled = "";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", String(item.run_id === active?.run_id));
      tab.addEventListener("click", () => {
        selectedTraceRunId = item.run_id;
        renderTraceDock();
      });
      tabs.append(tab);
    });

    const body = $("#trace-drawer-body");
    body.replaceChildren();
    if (!active) {
      body.append(node("p", "发起一次「AI 深挖诊断」「AI 生成 / 微调简历」或「AI 重写此段」后，这里会记录完整的检索、工具自检、上下文裁剪与 Hard Gate 门禁轨迹。", "form-hint"));
      return;
    }

    const summary = node("div", "", "trace-summary-grid");
    const gate = active.hard_gate;
    const gateLabel = active.running ? "执行中…" : (gate?.passed ? (gate.repaired ? "门禁修正后通过" : "Hard Gate 通过") : "Hard Gate 拦截");
    const gateTone = active.running ? "amber" : (gate?.passed ? (gate.repaired ? "amber" : "green") : "");
    const metrics = [
      ["任务类型", active.kind_label],
      ["步数预算", `${active.steps_used} / ${active.max_steps} max_steps`],
      ["工具调用", `${active.tool_calls_count || 0} 次`],
      ["耗时", active.running ? "流式推送中" : `${active.duration_ms} ms`],
    ];
    metrics.forEach(([k, v]) => {
      const cell = node("div", "", "trace-metric");
      cell.append(node("span", k, "muted small"), node("strong", v));
      summary.append(cell);
    });
    const gateRow = node("div", "", "trace-gate-banner");
    gateRow.append(node("span", gateLabel, `badge ${gateTone}`), node("span", active.model ? `模型：${active.model}` : "实时轨迹流", "muted small"));
    body.append(gateRow, summary);

    const audit = active.context_audit || {};
    if (Object.keys(audit).length) {
      const auditBox = node("section", "", "trace-audit-box");
      auditBox.append(node("h3", "上下文裁剪与安全隔离"));
      const items = node("ul", "", "trace-audit-list");
      items.append(node("li", `作用域：仅当前岗位 #${audit.workspace_id || id} · 已选经历 ${audit.selected_experience_count ?? 0} 段 / 物理排除未选经历 ${audit.excluded_experience_count ?? 0} 段`));
      if (audit.available_material_count > 0) {
        const retrieved = audit.retrieved_chars || 0;
        const savedText = audit.saved_ratio_pct !== undefined ? `（节省 ${audit.saved_ratio_pct}% 原始上下文）` : "（按需分块检索，不盲灌）";
        items.append(node("li", `原始材料裁剪：挂载 ${audit.available_material_count} 份共 ${(audit.total_raw_material_chars || 0).toLocaleString("zh-CN")} 字 → 实际检索注入 ${retrieved.toLocaleString("zh-CN")} 字${savedText}`));
      } else {
        items.append(node("li", "原始材料：未向 Prompt 灌入原始附件正文，仅注入原子事实索引。"));
      }
      if (audit.layout_density) items.append(node("li", `排版密度预算：${audit.layout_density} · 凭据隔离：API Key 零暴露`));
      else items.append(node("li", "凭据隔离：API Key 仅驻留系统钥匙串，未进入上下文或日志。"));
      auditBox.append(items);
      body.append(auditBox);
    }

    const timeline = node("ol", "", "trace-timeline");
    (active.steps || []).forEach(step => {
      const li = node("li", "", `trace-step status-${step.status || "ok"}`);
      const top = node("div", "", "trace-step-top");
      top.append(
        node("span", phaseLabels[step.phase] || step.phase, `trace-phase phase-${step.phase}`),
        node("strong", step.title),
        step.duration_ms ? node("span", `${step.duration_ms} ms`, "mono muted trace-step-ms") : node("span", ""),
      );
      li.append(top, node("p", step.summary, "trace-step-summary"));
      if (step.args_preview || step.result_preview) {
        const details = document.createElement("details");
        details.className = "trace-io";
        details.append(node("summary", "展开入参 / 返回摘要"));
        if (step.args_preview) {
          details.append(node("span", "入参 Arguments", "small muted"));
          details.append(node("pre", JSON.stringify(step.args_preview, null, 2)));
        }
        if (step.result_preview) {
          details.append(node("span", "返回 Observation", "small muted"));
          details.append(node("pre", JSON.stringify(step.result_preview, null, 2)));
        }
        li.append(details);
      }
      timeline.append(li);
    });
    if (active.running) {
      const pending = node("li", "", "trace-step status-running");
      pending.append(node("strong", active.progress_label));
      timeline.append(pending);
    }
    body.append(timeline);
  }

  $("#trace-pill-btn")?.addEventListener("click", () => {
    const drawer = $("#trace-drawer");
    drawer.hidden = !drawer.hidden;
    $("#trace-pill-btn").setAttribute("aria-expanded", String(!drawer.hidden));
  });
  $("#trace-close-btn")?.addEventListener("click", () => {
    $("#trace-drawer").hidden = true;
    $("#trace-pill-btn").setAttribute("aria-expanded", "false");
  });

  function renderDiscoveryPanel() {
    const panel = $("#discovery-panel");
    const body = $("#discovery-body");
    if (!panel || !body) return;
    const state = workspace.agent_state?.discovery_state;
    if (!state || !state.fit_summary) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    const badge = $("#discovery-status-badge");
    const statusMap = {
      pending: ["待确认（1 轮熔断）", "amber"],
      completed: ["已写回并同步 · 追问已熔断收口", "green"],
      skipped: ["已跳过补充", ""],
    };
    const [badgeText, badgeTone] = statusMap[state.status] || ["已完成", "green"];
    badge.textContent = badgeText;
    badge.className = `badge ${badgeTone}`;

    body.replaceChildren();
    body.append(node("p", state.fit_summary, "discovery-summary"));
    if (state.matched_points?.length) {
      const tags = node("div", "", "eval-tags discovery-matched");
      state.matched_points.forEach(point => tags.append(node("span", `✓ ${point}`, "eval-tag")));
      body.append(tags);
    }

    if (state.mismatch_warnings?.length) {
      const section = node("div", "", "discovery-block");
      section.append(node("h4", "岗位不匹配风险预警（真实缺口 · 不诱导编造）"));
      state.mismatch_warnings.forEach(warn => {
        const card = node("article", "", "mismatch-card");
        card.append(node("strong", warn.jd_requirement), node("p", warn.reason));
        if (warn.mitigation_tip) card.append(node("p", `面试兜底思路：${warn.mitigation_tip}`, "form-hint"));
        section.append(card);
      });
      body.append(section);
    }

    if (state.status === "completed" && state.applied_summary?.length) {
      const done = node("div", "", "discovery-done-banner");
      const summaryText = state.applied_summary.map(item =>
        `「${item.title}」已升至 v${item.new_version}（+${item.added_count} 条事实${item.synced ? "，已同步至当前岗位" : ""}）`
      ).join("；");
      done.append(node("p", summaryText));
      if (editable) {
        const regen = node("button", "立即基于新版事实生成简历", "button primary small");
        regen.type = "button";
        regen.addEventListener("click", () => runTailor());
        done.append(regen);
      }
      body.append(done);
      return;
    }

    if (state.mined_facts?.length) {
      const section = node("div", "", "discovery-block");
      section.append(node("h4", `从原始材料自动挖出 ${state.mined_facts.length} 条可补充证据（勾选即采纳写回经历）`));
      state.mined_facts.forEach((fact, index) => {
        const card = node("article", "", "mined-fact-card");
        const checkRow = node("label", "", "checkbox-row mined-check");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = true;
        box.disabled = !editable || state.status !== "pending";
        box.dataset.minedIndex = String(index);
        const titleWrap = node("span", "");
        titleWrap.append(
          node("strong", `${fact.jd_requirement} · 写回「${fact.experience_title}」`),
          node("small", `来源材料：${fact.material_filename}`),
        );
        checkRow.append(box, titleWrap);
        const editorInput = document.createElement("textarea");
        editorInput.rows = 2;
        editorInput.value = fact.proposed_fact;
        editorInput.disabled = !editable || state.status !== "pending";
        editorInput.dataset.minedText = String(index);
        editorInput.setAttribute("aria-label", `可补充证据 ${index + 1}`);
        const quote = node("p", `原文摘录：“${fact.evidence_quote}”`, "form-hint mined-quote");
        card.append(checkRow, editorInput, quote);
        section.append(card);
      });
      body.append(section);
    }

    if (state.interview_questions?.length && state.status === "pending") {
      const section = node("div", "", "discovery-block");
      section.append(node("h4", `定向补充追问（仅此 1 轮 · 共 ${state.interview_questions.length} 题）`));
      state.interview_questions.forEach((question, qIndex) => {
        const card = node("article", "", "interview-q-card");
        card.dataset.questionIndex = String(qIndex);
        card.append(
          node("span", `${question.jd_requirement} · 关联「${question.experience_title}」`, "gap-badge expression"),
          node("p", `${qIndex + 1}. ${question.question}`, "interview-q-text"),
        );
        const optWrap = node("div", "", "interview-options");
        question.options.forEach((opt, optIndex) => {
          const isOptOut = /未涉及|无此项|暂无/.test(opt);
          const row = node("label", "", `checkbox-row interview-option${isOptOut ? " opt-out" : ""}`);
          const input = document.createElement("input");
          input.type = question.allow_multiple ? "checkbox" : "radio";
          input.name = `discovery-q-${qIndex}`;
          input.value = opt;
          input.dataset.optOut = isOptOut ? "true" : "false";
          input.disabled = !editable;
          input.addEventListener("change", () => {
            if (!input.checked) return;
            const siblings = $$(`[name="discovery-q-${qIndex}"]`, card);
            if (isOptOut) siblings.forEach(s => { if (s !== input) s.checked = false; });
            else siblings.forEach(s => { if (s.dataset.optOut === "true") s.checked = false; });
          });
          row.append(input, node("span", opt));
          optWrap.append(row);
        });
        const extra = document.createElement("input");
        extra.type = "text";
        extra.maxLength = 1000;
        extra.disabled = !editable;
        extra.placeholder = question.input_placeholder || "补充具体工具、指标或细节（可选）";
        extra.dataset.questionExtra = String(qIndex);
        extra.setAttribute("aria-label", `第 ${qIndex + 1} 题补充细节`);
        card.append(optWrap, extra);
        section.append(card);
      });
      body.append(section);
    }

    if (editable && state.status === "pending") {
      const actions = node("div", "", "compact-actions discovery-actions");
      const skipBtn = node("button", "跳过补充，直接生成简历", "button small");
      skipBtn.type = "button";
      skipBtn.id = "discovery-skip-tailor-btn";
      skipBtn.addEventListener("click", () => applyDiscoveryAnswers({skip: true, thenTailor: true}));
      const applyBtn = node("button", "确认写回经历并同步", "button small");
      applyBtn.type = "button";
      applyBtn.id = "discovery-apply-btn";
      applyBtn.addEventListener("click", () => applyDiscoveryAnswers({skip: false, thenTailor: false}));
      const applyAndTailorBtn = node("button", "确认写回并立即生成简历", "button primary small");
      applyAndTailorBtn.type = "button";
      applyAndTailorBtn.id = "discovery-apply-tailor-btn";
      applyAndTailorBtn.addEventListener("click", () => applyDiscoveryAnswers({skip: false, thenTailor: true}));
      actions.append(skipBtn, applyBtn, applyAndTailorBtn);
      body.append(actions);
    }
  }

  $("#toggle-discovery-btn")?.addEventListener("click", event => {
    const body = $("#discovery-body");
    body.hidden = !body.hidden;
    event.currentTarget.textContent = body.hidden ? "展开" : "收起";
    event.currentTarget.setAttribute("aria-expanded", String(!body.hidden));
  });

  function collectDiscoveryConfirmations() {
    const state = workspace.agent_state?.discovery_state;
    const items = [];
    if (!state) return items;
    (state.mined_facts || []).forEach((fact, index) => {
      const box = $(`[data-mined-index="${index}"]`, $("#discovery-body"));
      const textEl = $(`[data-mined-text="${index}"]`, $("#discovery-body"));
      if (box?.checked && textEl?.value.trim()) {
        items.push({
          experience_id: fact.experience_id,
          source: "mined_fact",
          label: `${fact.jd_requirement}（${fact.material_filename}）`,
          text: textEl.value.trim(),
        });
      }
    });
    (state.interview_questions || []).forEach((q, qIndex) => {
      const card = $(`[data-question-index="${qIndex}"]`, $("#discovery-body"));
      if (!card) return;
      const checked = $$(`[name="discovery-q-${qIndex}"]:checked`, card);
      if (checked.some(el => el.dataset.optOut === "true")) return;
      const selectedLabels = checked.map(el => el.value.trim()).filter(Boolean);
      const extra = $(`[data-question-extra="${qIndex}"]`, card)?.value.trim() || "";
      const combined = [...selectedLabels, ...(extra ? [extra] : [])].join("；");
      if (combined) {
        items.push({
          experience_id: q.experience_id,
          source: "interview_answer",
          label: q.jd_requirement,
          text: combined,
        });
      }
    });
    return items;
  }

  async function applyDiscoveryAnswers({skip = false, thenTailor = false} = {}) {
    const items = skip ? [] : collectDiscoveryConfirmations();
    if (!skip && !items.length) {
      notice("尚未勾选或填写要补充的事实，可直接点击「跳过补充，直接生成简历」。", true);
      return;
    }
    let appliedOk = false;
    await action(async () => {
      const result = await api(`/api/agent/workspaces/${id}/discovery/apply`, {items, skip});
      if (result.workspace_updated_at) workspace.updated_at = result.workspace_updated_at;
      if (result.workspace_refs) workspace.refs = result.workspace_refs;
      workspace.agent_state = result.agent_state || workspace.agent_state;
      (result.updated_experiences || []).forEach(savedExp => {
        const checkbox = $(`.experience-picker [name=experience_ids][value="${savedExp.id}"]`);
        if (checkbox) {
          checkbox.dataset.version = String(savedExp.version);
          const text = checkbox.nextElementSibling;
          if (text) {
            text.replaceChildren(
              document.createTextNode(savedExp.title),
              node("small", `${savedExp.category} · 公共库 v${savedExp.version}`),
            );
          }
        }
      });
      showReferences();
      renderDiscoveryPanel();
      renderAgentEvalPanel();
      renderTraceDock();
      updateEvalFreshness();
      appliedOk = true;
      if (!thenTailor) {
        notice(skip ? "已跳过补充，可直接生成简历。" : "已将确认事实无损写回公共经历库并同步到当前岗位引用。");
      }
    });
    if (appliedOk && thenTailor) runTailor();
  }

  function runTailor() {
    if (!editable) return;
    action(async () => {
      const button = $("#run-tailor-btn");
      button.textContent = "正在生成…";
      $("#studio").setAttribute("aria-busy", "true");
      startLiveTrace("tailor", "简历定制闭环", 6);
      try {
        const selected = $$('[name=experience_ids]:checked').map(el => Number(el.value));
        const before = editor.value;
        const result = await streamApi(`/api/agent/workspaces/${id}/tailor?stream=1`, {
          company: $("#company").value, position: $("#position").value,
          jd_text: $("#jd-text").value, resume_markdown: editor.value,
          experience_ids: selected, user_instruction: $("#tailor-instruction").value.trim(),
          layout_density: layoutDensity, show_photo: photoToggle.checked,
        }, handleLiveTraceEvent);
        previousResumeMarkdown = before;
        setMarkdown(result.tailoring.full_resume_markdown);
        workspace.agent_state = result.agent_state;
        showUndo();
        renderAgentEvalPanel();
        notice("定制简历已生成，核对后保存草稿。");
      } finally {
        finishLiveTrace();
        button.textContent = "AI 生成 / 微调简历";
        $("#studio").removeAttribute("aria-busy");
      }
    });
  }

  showReferences();
  renderDiscoveryPanel();
  renderAgentEvalPanel();
  renderTraceDock();

  function setDirty(value) {
    pageDirty = value;
    refreshDirty();
    $("#save-state").textContent = value ? "未保存" : "已保存";
    $("#save-state").classList.toggle("dirty", value);
  }
  function parseMarkdownToBlocks(markdown) {
    const lines = markdown.match(/.*?(?:\r\n|\n|$)/g)?.filter(Boolean) || [];
    const value = line => line.replace(/\r?\n$/, "");
    const sectionStart = index => /^##[ \t]+(?!#)(.*?)\s*$/.test(value(lines[index]));
    let cursor = 0;
    while (cursor < lines.length && !sectionStart(cursor)) cursor++;
    const rootLines = lines.slice(0, cursor);
    const nameIndex = rootLines.findIndex(line => /^#[ \t]+/.test(value(line)));
    const name = nameIndex >= 0 ? value(rootLines[nameIndex]).replace(/^#[ \t]+/, "") : "";
    const contactLines = rootLines.filter((_, index) => index !== nameIndex);
    const sections = [];
    while (cursor < lines.length) {
      const start = cursor++;
      while (cursor < lines.length && !sectionStart(cursor)) cursor++;
      const sectionLines = lines.slice(start, cursor);
      const title = value(sectionLines[0]).replace(/^##[ \t]+/, "").trim();
      const markers = [];
      for (let index = 1; index < sectionLines.length; index++) {
        const match = value(sectionLines[index]).match(/^###[ \t]+(.*?)\s*$/);
        if (match) markers.push({index, title: match[1]});
      }
      const looseEnd = markers[0]?.index ?? sectionLines.length;
      const items = markers.map((marker, markerIndex) => {
        const end = markers[markerIndex + 1]?.index ?? sectionLines.length;
        const body = sectionLines.slice(marker.index + 1, end).map(value);
        const firstBullet = body.findIndex(line => /^\s*(?:[-*+]\s|\d+[.)]\s)/.test(line));
        const subtitleIndex = body.findIndex((line, index) => line.trim() && (firstBullet < 0 || index < firstBullet) && !/^\s*(?:[-*+]\s|\d+[.)]\s)/.test(line));
        const subtitle = subtitleIndex >= 0 ? body[subtitleIndex] : "";
        const rows = [];
        body.forEach((line, index) => {
          if (!line.trim() || index === subtitleIndex) return;
          const bullet = line.match(/^(\s*(?:[-*+]\s+|\d+[.)]\s+))(.*)$/);
          if (!bullet && /^[ \t]{2,}\S/.test(line) && rows.at(-1)?.bullet) rows.at(-1).text += `\n${line.trimStart()}`;
          else rows.push({text: bullet ? bullet[2] : line, bullet: Boolean(bullet)});
        });
        return {
          title: marker.title,
          subtitle,
          lines: rows,
          raw: sectionLines.slice(marker.index, end).join(""),
        };
      });
      sections.push({
        title,
        loose: sectionLines.slice(1, looseEnd).map(value).join("\n"),
        items,
        raw: sectionLines.join(""),
        dirty: false,
      });
    }
    return {name, contact: contactLines.map(value).join("\n"), rootRaw: rootLines.join(""),
      rootHasName: nameIndex >= 0, rootDirty: false, sections};
  }
  function serializeBlocksToMarkdown(blocks) {
    let root = blocks.rootRaw;
    if (blocks.rootDirty) {
      root = `${blocks.name.trim() ? `# ${blocks.name.trim()}\n` : ""}${blocks.contact.replace(/\s+$/, "")}`;
      if (root && blocks.sections.length) root += "\n\n";
    }
    const sections = blocks.sections.map(section => {
      if (!section.dirty) return section.raw;
      let result = `## ${section.title.trim()}\n`;
      if (section.loose.trim()) result += `\n${section.loose.trimEnd()}\n`;
      for (const item of section.items) {
        result += `\n### ${item.title.trim() || "新项目"}\n`;
        if (item.subtitle.trim()) result += `${item.subtitle.trimEnd()}\n`;
        for (const line of item.lines) result += `${line.bullet ? "- " : ""}${line.bullet ? line.text.replace(/\n/g, "\n  ") : line.text}\n`;
      }
      return `${result.trimEnd()}\n`;
    });
    return `${root}${sections.join("")}`;
  }
  const visualPane = $("#visual-editor-pane");
  let visualBlocks = parseMarkdownToBlocks(editor?.value || "");
  let lastSelectionTarget = editor;
  function syncTextareaRows(ta) {
    const styles = getComputedStyle(ta);
    const fontSize = parseFloat(styles.fontSize) || 12;
    const width = ta.clientWidth - (parseFloat(styles.paddingLeft) || 0) - (parseFloat(styles.paddingRight) || 0);
    const charsPerRow = Math.max(8, (width || 260) / fontSize);
    const rows = ta.value.split("\n").reduce((total, line) => {
      const units = [...line].reduce((count, char) => count + (/[^\x00-\xff]/.test(char) ? 1 : 0.58), 0);
      return total + Math.max(1, Math.ceil(units / charsPerRow));
    }, 0);
    ta.rows = Math.max(2, Math.min(10, rows));
  }
  function textControl(parent, value, placeholder, className = "") {
    const input = document.createElement("input");
    input.type = "text";
    input.value = value;
    input.placeholder = placeholder;
    if (className) input.className = className;
    parent.append(input);
    return input;
  }
  function controlButton(label, actionName, attrs = {}) {
    const icon = actionName.includes("up") ? "↑" : actionName.includes("down") ? "↓" : "×";
    const button = node("button", icon, "icon-control");
    button.type = "button";
    button.dataset.action = actionName;
    for (const [key, value] of Object.entries(attrs)) button.dataset[key] = value;
    button.setAttribute("aria-label", label);
    button.title = label;
    return button;
  }
  function renderVisualEditor() {
    visualPane.replaceChildren();
    const root = node("section", "", "resume-block visual-root");
    root.append(node("span", "个人抬头", "root-label"));
    const name = textControl(root, visualBlocks.name, "姓名", "resume-item-title");
    name.dataset.rootField = "name";
    name.setAttribute("aria-label", "姓名");
    const contact = document.createElement("textarea");
    contact.rows = 2;
    contact.value = visualBlocks.contact.replace(/\n+$/, "");
    contact.placeholder = "联系方式 / 简介，如：电话：... | 邮箱：...";
    contact.setAttribute("aria-label", "联系方式 / 简介");
    contact.dataset.rootField = "contact";
    root.append(contact);
    visualPane.append(root);
    visualBlocks.sections.forEach((section, sectionIndex) => {
      const card = node("section", "", "resume-block");
      const heading = node("div", "", "resume-block-heading");
      const title = textControl(heading, section.title, "模块标题");
      title.dataset.sectionTitle = sectionIndex;
      title.setAttribute("aria-label", "模块标题");
      const controls = node("div", "", "block-controls");
      controls.append(
        controlButton("上移模块", "move-section-up", {section: sectionIndex}),
        controlButton("下移模块", "move-section-down", {section: sectionIndex}),
        controlButton("删除模块", "delete-section", {section: sectionIndex}),
      );
      heading.append(controls);
      card.append(heading);
      const loose = document.createElement("textarea");
      const looseValue = section.loose.replace(/\n+$/, "");
      loose.rows = looseValue ? Math.max(1, Math.min(4, looseValue.split("\n").length)) : 1;
      loose.value = looseValue;
      loose.className = `section-loose-input${looseValue ? "" : " is-empty"}`;
      loose.placeholder = "+ 添加模块说明（可选）";
      loose.dataset.sectionLoose = sectionIndex;
      loose.setAttribute("aria-label", `${section.title} 模块说明`);
      card.append(loose);
      section.items.forEach((item, itemIndex) => {
        const itemCard = node("article", "", "resume-item-block");
        const titleInput = textControl(itemCard, item.title, "项目 / 单位名称", "resume-item-title");
        titleInput.dataset.itemTitle = sectionIndex;
        titleInput.dataset.itemIndex = itemIndex;
        titleInput.setAttribute("aria-label", "项目 / 单位主标题");
        const subtitle = textControl(itemCard, item.subtitle, "副标题 / 角色 / 技术栈 / 起止时间");
        subtitle.dataset.itemSubtitle = sectionIndex;
        subtitle.dataset.itemIndex = itemIndex;
        subtitle.setAttribute("aria-label", "副标题与时间");
        const lines = node("div", "", "resume-line-list");
        item.lines.forEach((line, lineIndex) => {
          const row = node("div", "", "resume-line-row visual-bullet-row");
          const input = document.createElement("textarea");
          input.value = line.text;
          input.rows = 2;
          input.placeholder = line.bullet ? "要点内容" : "补充说明";
          input.className = `resume-line-input visual-bullet-input${line.bullet ? " bullet-line" : ""}`;
          row.append(input);
          input.dataset.lineSection = sectionIndex;
          input.dataset.lineItem = itemIndex;
          input.dataset.lineIndex = lineIndex;
          input.dataset.lineBullet = String(line.bullet);
          input.setAttribute("aria-label", line.bullet ? `要点 ${lineIndex + 1}` : `补充内容 ${lineIndex + 1}`);
          row.append(
            controlButton("上移", "move-line-up", {section: sectionIndex, item: itemIndex, line: lineIndex}),
            controlButton("下移", "move-line-down", {section: sectionIndex, item: itemIndex, line: lineIndex}),
            controlButton("删除", "delete-line", {section: sectionIndex, item: itemIndex, line: lineIndex}),
          );
          lines.append(row);
        });
        const addLine = node("button", "+ 新增要点", "text-button add-line");
        addLine.type = "button";
        addLine.dataset.action = "add-line";
        addLine.dataset.section = sectionIndex;
        addLine.dataset.item = itemIndex;
        itemCard.append(lines);
        const footer = node("div", "", "visual-item-footer");
        const removeItem = node("button", "删除项目 / 子项", "text-button danger add-line");
        removeItem.type = "button";
        removeItem.dataset.action = "delete-item";
        removeItem.dataset.section = sectionIndex;
        removeItem.dataset.item = itemIndex;
        footer.append(addLine, removeItem);
        itemCard.append(footer);
        card.append(itemCard);
      });
      const addItem = node("button", "+ 新增项目 / 子项", "text-button add-line");
      addItem.type = "button";
      addItem.dataset.action = "add-item";
      addItem.dataset.section = sectionIndex;
      card.append(addItem);
      visualPane.append(card);
    });
    const addSection = node("div", "", "visual-add-section");
    const sectionName = textControl(addSection, "", "新模块名称");
    sectionName.id = "new-visual-section-title";
    const addSectionButton = node("button", "+ 新增模块", "button small");
    addSectionButton.type = "button";
    addSectionButton.dataset.action = "add-section";
    addSection.append(addSectionButton);
    visualPane.append(addSection);
    requestAnimationFrame(() => $$(".visual-bullet-input", visualPane).forEach(syncTextareaRows));
  }
  function syncVisualMarkdown() {
    editor.value = serializeBlocksToMarkdown(visualBlocks);
    setDirty(true);
    $("#word-count").textContent = `${editor.value.length} 字符`;
    updateEvalFreshness();
    updatePreview();
    renderHighlightPills();
  }
  function markVisualSection(sectionIndex) {
    visualBlocks.sections[sectionIndex].dirty = true;
    syncVisualMarkdown();
  }
  if (editable) {
    renderVisualEditor();
    $$("[data-editor-mode]").forEach(tab => tab.addEventListener("click", () => {
      const sourceMode = tab.dataset.editorMode === "source";
      $$("[data-editor-mode]").forEach(option => {
        option.classList.toggle("selected", option === tab);
        option.setAttribute("aria-pressed", String(option === tab));
      });
      visualPane.hidden = sourceMode;
      editor.hidden = !sourceMode;
      if (sourceMode) editor.focus();
    }));
    visualPane.addEventListener("focusin", event => {
      if (event.target.matches("input,textarea")) lastSelectionTarget = event.target;
    });
    visualPane.addEventListener("input", event => {
      const target = event.target;
      if (target.matches(".visual-bullet-input")) syncTextareaRows(target);
      if (target.dataset.rootField) {
        visualBlocks[target.dataset.rootField] = target.dataset.rootField === "contact" ? `${target.value}\n` : target.value;
        visualBlocks.rootDirty = true;
        syncVisualMarkdown();
      } else if (target.dataset.sectionTitle !== undefined) {
        visualBlocks.sections[Number(target.dataset.sectionTitle)].title = target.value;
        markVisualSection(Number(target.dataset.sectionTitle));
      } else if (target.dataset.sectionLoose !== undefined) {
        target.classList.toggle("is-empty", !target.value.trim());
        visualBlocks.sections[Number(target.dataset.sectionLoose)].loose = target.value;
        markVisualSection(Number(target.dataset.sectionLoose));
      } else if (target.dataset.itemTitle !== undefined) {
        const s = Number(target.dataset.itemTitle), i = Number(target.dataset.itemIndex);
        visualBlocks.sections[s].items[i].title = target.value;
        markVisualSection(s);
      } else if (target.dataset.itemSubtitle !== undefined) {
        const s = Number(target.dataset.itemSubtitle), i = Number(target.dataset.itemIndex);
        visualBlocks.sections[s].items[i].subtitle = target.value;
        markVisualSection(s);
      } else if (target.dataset.lineSection !== undefined) {
        const s = Number(target.dataset.lineSection), i = Number(target.dataset.lineItem), l = Number(target.dataset.lineIndex);
        visualBlocks.sections[s].items[i].lines[l].text = target.value;
        markVisualSection(s);
      }
    });
    visualPane.addEventListener("click", event => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      const {action: actionName} = button.dataset;
      const s = Number(button.dataset.section), i = Number(button.dataset.item), l = Number(button.dataset.line);
      if (actionName === "move-section-up" && s > 0) [visualBlocks.sections[s - 1], visualBlocks.sections[s]] = [visualBlocks.sections[s], visualBlocks.sections[s - 1]];
      else if (actionName === "move-section-down" && s < visualBlocks.sections.length - 1) [visualBlocks.sections[s + 1], visualBlocks.sections[s]] = [visualBlocks.sections[s], visualBlocks.sections[s + 1]];
      else if (actionName === "delete-section") visualBlocks.sections.splice(s, 1);
      else if (actionName === "add-item") visualBlocks.sections[s].items.push({title: "", subtitle: "", lines: [], raw: "", dirty: true});
      else if (actionName === "delete-item") visualBlocks.sections[s].items.splice(i, 1);
      else if (actionName === "add-line") visualBlocks.sections[s].items[i].lines.push({text: "", bullet: true});
      else if (actionName === "delete-line") visualBlocks.sections[s].items[i].lines.splice(l, 1);
      else if (actionName === "move-line-up" && l > 0) [visualBlocks.sections[s].items[i].lines[l - 1], visualBlocks.sections[s].items[i].lines[l]] = [visualBlocks.sections[s].items[i].lines[l], visualBlocks.sections[s].items[i].lines[l - 1]];
      else if (actionName === "move-line-down" && l < visualBlocks.sections[s].items[i].lines.length - 1) [visualBlocks.sections[s].items[i].lines[l + 1], visualBlocks.sections[s].items[i].lines[l]] = [visualBlocks.sections[s].items[i].lines[l], visualBlocks.sections[s].items[i].lines[l + 1]];
      else if (actionName === "add-section") {
        const title = $("#new-visual-section-title").value.trim();
        if (!title) { $("#new-visual-section-title").focus(); return; }
        visualBlocks.sections.push({title, loose: "", items: [], raw: "", dirty: true});
        $("#new-visual-section-title").value = "";
      } else return;
      if (s >= 0 && visualBlocks.sections[s]) visualBlocks.sections[s].dirty = true;
      visualBlocks.sections.forEach(section => { if (!section.raw) section.dirty = true; });
      renderVisualEditor();
      syncVisualMarkdown();
    });
    editor.addEventListener("input", () => {
      visualBlocks = parseMarkdownToBlocks(editor.value);
      renderVisualEditor();
      setDirty(true);
      $("#word-count").textContent = `${editor.value.length} 字符`;
      updateEvalFreshness();
      updatePreview();
      renderHighlightPills();
    });
  }
  function setMarkdown(next) {
    const previousTarget = lastSelectionTarget?.isConnected ? lastSelectionTarget : null;
    const keys = previousTarget ? Object.keys(previousTarget.dataset).filter(key => /^(rootField|sectionTitle|sectionLoose|itemTitle|itemSubtitle|itemIndex|lineSection|lineItem|lineIndex)$/.test(key)) : [];
    const selector = previousTarget === editor ? "#resume-markdown" : keys.map(key => `[data-${key.replace(/[A-Z]/g, letter => `-${letter.toLowerCase()}`)}="${previousTarget.dataset[key]}"]`).join("");
    const selection = previousTarget ? {start: previousTarget.selectionStart, end: previousTarget.selectionEnd, value: previousTarget.value} : null;
    editor.value = next;
    editor.dispatchEvent(new Event("input", {bubbles: true}));
    const target = selector ? $(selector) : null;
    if (target && selection) {
      const selected = selection.value.slice(selection.start, selection.end);
      const match = selected ? target.value.indexOf(selected, Math.max(0, selection.start - 2)) : -1;
      const start = match >= 0 ? match : Math.min(selection.start, target.value.length);
      const end = match >= 0 ? match + selected.length : Math.min(selection.end, target.value.length);
      target.setSelectionRange(start, end);
      target.focus({preventScroll: true});
      lastSelectionTarget = target;
    }
  }
  function wrapSelection(target) {
    const start = target.selectionStart, end = target.selectionEnd;
    if (start === undefined || end <= start) return false;
    let value = target.value;
    const alreadyBold = value.slice(start - 2, start) === "**" && value.slice(end, end + 2) === "**";
    if (alreadyBold) {
      value = `${value.slice(0, start - 2)}${value.slice(start, end)}${value.slice(end + 2)}`;
      target.value = value;
      target.setSelectionRange(start - 2, end - 2);
    } else {
      target.value = `${value.slice(0, start)}**${value.slice(start, end)}**${value.slice(end)}`;
      target.setSelectionRange(start + 2, end + 2);
    }
    target.dispatchEvent(new Event("input", {bubbles: true}));
    target.focus({preventScroll: true});
    return true;
  }
  function boldRangeInMarkdown(start, length) {
    if (start < 0 || length < 1) return false;
    const end = start + length;
    const alreadyBold = editor.value.slice(start - 2, start) === "**" && editor.value.slice(end, end + 2) === "**";
    const value = editor.value;
    editor.value = alreadyBold
      ? `${value.slice(0, start - 2)}${value.slice(start, end)}${value.slice(end + 2)}`
      : `${value.slice(0, start)}**${value.slice(start, end)}**${value.slice(end)}`;
    editor.dispatchEvent(new Event("input", {bubbles: true}));
    return true;
  }
  function toggleSelectedBold() {
    if (lastSelectionTarget?.isConnected && wrapSelection(lastSelectionTarget)) return;
    const selected = savedPreviewSelection;
    if (selected.length < 2 || selected.length > 30) { notice("请先选择 2～30 个字的亮点。", true); return; }
    const start = editor.value.indexOf(selected);
    if (!boldRangeInMarkdown(start, selected.length)) notice("选中的文字未在简历源码中找到，请检查是否有重复或格式差异。", true);
    savedPreviewSelection = "";
  }
  function toggleColonPrefixes() {
    const matches = [...editor.value.matchAll(/^(\s*(?:[-*+]\s+|\d+[.)]\s+))(\*\*([^*]{1,12})\*\*|([^:：\n]{1,12}))([:：])/gm)];
    if (!matches.length) { notice("没有找到 12 字以内并以冒号分隔的小标题。", true); return; }
    const unbold = matches.every(match => Boolean(match[3]));
    const next = editor.value.replace(/^(\s*(?:[-*+]\s+|\d+[.)]\s+))(\*\*([^*]{1,12})\*\*|([^:：\n]{1,12}))([:：])/gm,
      (_match, prefix, _whole, strong, plain, colon) => `${prefix}${unbold ? (strong || plain) : `**${strong || plain}**`}${colon}`);
    setMarkdown(next);
  }
  function highlightCandidates(markdown) {
    const candidates = new Set();
    for (const match of markdown.matchAll(/\*\*([^*\n]{2,48})\*\*/g)) candidates.add(match[1]);
    for (const match of markdown.matchAll(/(?:ROC[-\s]?AUC|AUC|F1|准确率|召回率|精确率|提升|降低|Top[- ]?\d+%?)\s*(?:达到|为|至|[:：])?\s*\d+(?:\.\d+)?%?|\d+(?:\.\d+)?%\s*(?:准确率|召回率|精确率|提升|降低)?|\d+(?:,\d{3})*(?:\.\d+)?\s*(?:条|个|项|次|秒|毫秒|分钟|小时|天|人|篇|名|张|倍|万元|元|GB|MB|ms|s)/gi)) candidates.add(match[0].trim());
    const stack = ["Python", "pandas", "scikit-learn", "SQLite", "FastAPI", "GWO-Optuna", "SVR", "LSTM", "Agent", "Git", "SQL", "NumPy", "PyTorch", "RAG", "Embedding", "PostgreSQL"];
    for (const token of stack) if (new RegExp(`(^|[^A-Za-z0-9_])${token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![A-Za-z0-9_])`, "i").test(markdown)) candidates.add(token);
    return [...candidates].filter(word => word.length > 1 && markdown.includes(word)).sort((a, b) => a.localeCompare(b, "zh-CN"));
  }
  function renderHighlightPills() {
    const bar = $("#highlight-pills-bar");
    if (!bar) return;
    bar.replaceChildren();
    for (const word of highlightCandidates(editor.value)) {
      const active = editor.value.includes(`**${word}**`);
      const pill = node("button", active ? `B ${word} ✓` : `+ ${word}`, `highlight-pill${active ? " active" : ""}`);
      pill.type = "button";
      pill.setAttribute("aria-pressed", String(active));
      pill.addEventListener("mousedown", event => event.preventDefault());
      pill.addEventListener("click", () => {
        let value = editor.value;
        const ranges = [];
        let index = 0;
        while ((index = value.indexOf(word, index)) >= 0) {
          const before = index > 0 ? value[index - 1] : "";
          const after = value[index + word.length] || "";
          const latin = /^[A-Za-z0-9_]$/.test(word[0]);
          if (latin && (/^[A-Za-z0-9_]$/.test(before) || /^[A-Za-z0-9_]$/.test(after))) { index += word.length; continue; }
          const strong = value.slice(index - 2, index) === "**" && value.slice(index + word.length, index + word.length + 2) === "**";
          if (strong === active) ranges.push({index, strong});
          index += word.length;
        }
        for (const range of ranges.reverse()) {
          const start = range.index;
          value = range.strong
            ? `${value.slice(0, start - 2)}${value.slice(start, start + word.length)}${value.slice(start + word.length + 2)}`
            : `${value.slice(0, start)}**${value.slice(start, start + word.length)}**${value.slice(start + word.length)}`;
        }
        if (ranges.length) setMarkdown(value);
      });
      bar.append(pill);
    }
  }
  if (editable) {
    $("#toggle-bold-btn").addEventListener("mousedown", event => event.preventDefault());
    $("#toggle-bold-btn").addEventListener("click", toggleSelectedBold);
    $("#bold-colon-prefix-btn").addEventListener("click", toggleColonPrefixes);
    document.addEventListener("selectionchange", () => {
      const active = document.activeElement;
      if (active === editor || active?.matches("#visual-editor-pane input,#visual-editor-pane textarea")) lastSelectionTarget = active;
    });
    previewPaper.addEventListener("mousedown", () => {
      lastSelectionTarget = null;
      savedPreviewSelection = "";
    });
    function rememberPreviewSelection() {
      const selection = window.getSelection();
      if (selection && previewPaper.contains(selection.anchorNode) && previewPaper.contains(selection.focusNode)) {
        savedPreviewSelection = selection.toString().trim();
      }
    }
    previewPaper.addEventListener("mouseup", rememberPreviewSelection);
    previewPaper.addEventListener("keyup", rememberPreviewSelection);
    document.addEventListener("keydown", event => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "b") {
        if (document.activeElement === editor || document.activeElement?.matches("#visual-editor-pane input,#visual-editor-pane textarea")) {
          event.preventDefault();
          toggleSelectedBold();
        }
      }
    });
    renderHighlightPills();
    photoToggle.addEventListener("change", () => {
      setDirty(true);
      updatePreview();
    });
  }
  if (!frozen) document.addEventListener("photo-updated", updatePreview);
  function currentEvaluation() {
    return {
      jd_text: $("#jd-text").value,
      resume_markdown: editor.value,
      experience_ids: $$('[name=experience_ids]:checked').map(el => Number(el.value)),
      layout_density: layoutDensity,
    };
  }
  if (editable) {
    $("#run-discover-btn")?.addEventListener("click", () => action(async () => {
      const button = $("#run-discover-btn");
      button.textContent = "正在深挖检索…";
      $("#studio").setAttribute("aria-busy", "true");
      startLiveTrace("discovery", "JD 深挖诊断", 5);
      try {
        const selected = $$('[name=experience_ids]:checked').map(el => Number(el.value));
        const result = await streamApi(`/api/agent/workspaces/${id}/discover?stream=1`, {
          company: $("#company").value, position: $("#position").value,
          jd_text: $("#jd-text").value, experience_ids: selected,
        }, handleLiveTraceEvent);
        workspace.agent_state = result.agent_state;
        $("#discovery-body").hidden = false;
        $("#toggle-discovery-btn").textContent = "收起";
        $("#toggle-discovery-btn").setAttribute("aria-expanded", "true");
        renderDiscoveryPanel();
        const minedCount = result.discovery?.mined_facts?.length || 0;
        const qCount = result.discovery?.interview_questions?.length || 0;
        notice(
          minedCount || qCount
            ? `深挖诊断完成：自动挖出 ${minedCount} 条材料证据，生成 ${qCount} 道定向补充问题。`
            : "深挖诊断完成：现有经历事实已较完整，可直接生成定制简历。",
        );
      } finally {
        finishLiveTrace();
        button.textContent = "AI 深挖诊断";
        $("#studio").removeAttribute("aria-busy");
      }
    }));
    $("#run-tailor-btn").addEventListener("click", () => runTailor());
    $("#undo-tailor-btn").addEventListener("click", () => {
      if (previousResumeMarkdown === null) return;
      setMarkdown(previousResumeMarkdown);
      previousResumeMarkdown = null;
      showUndo();
    });
    $("#run-eval-btn").addEventListener("click", () => action(async () => {
      await api(`/api/agent/workspaces/${id}/evaluate`, currentEvaluation());
      workspace.agent_state = (await api(`/api/workspaces/${id}`, undefined, "GET")).agent_state;
      renderAgentEvalPanel();
      notice("质量评估已更新。");
    }));
  }
  async function save() {
    if (!editable) return;
    for (const field of [$("#company"), $("#position")]) {
      if (!field.value.trim()) throw new Error("请填写公司和岗位名称。");
    }
    workspace = await api(`/api/workspaces/${id}`, {
      company: $("#company").value, position: $("#position").value, jd_text: $("#jd-text").value,
      resume_markdown: editor.value,
      show_photo: photoToggle.checked,
      layout_density: layoutDensity,
      experience_ids: $$('[name=experience_ids]:checked').map(el => Number(el.value)),
      expected_updated_at: workspace.updated_at,
    }, "PUT");
    setDirty(false);
    workspace.agent_state = workspace.agent_state || {};
    showReferences();
    renderAgentEvalPanel();
  }
  if (editable) {
    $$("#company,#position,#jd-text,[name=experience_ids]", $("#studio")).forEach(el => el.addEventListener("input", () => { setDirty(true); updateEvalFreshness(); }));
    $("#save-workspace").addEventListener("click", () => action(async () => { await save(); notice("草稿已保存。"); }));
    $("#submit-workspace").addEventListener("click", async () => {
      const stale = workspace.refs.some(ref => ref.stale);
      const text = "标记已投递后，简历、JD 和引用材料将冻结并只读。" + (stale ? "当前引用有新版本，将保留当前引用内容。" : "") + "确定已完成检查并投递吗？";
      if (!await ask(text)) return;
      action(async () => {
        await save();
        await api(`/api/workspaces/${id}/submit`, {expected_updated_at: workspace.updated_at});
        dirty = false;
        location.reload();
      });
    });
    document.addEventListener("keydown", event => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if ($("dialog[open]")) return;
        action(async () => { await save(); notice("草稿已保存。"); });
      }
    });
  }
  $("#export-pdf").addEventListener("click", () => action(async () => {
    if (editable) await save();
    const url = URL.createObjectURL(await pdfPreview.download());
    const link = document.createElement("a");
    link.href = url;
    link.download = `resume-${id}.pdf`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    notice("PDF 已生成。");
  }));
}
