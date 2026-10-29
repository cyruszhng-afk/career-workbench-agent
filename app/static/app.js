"use strict";

const $ = (selector, parent = document) => parent.querySelector(selector);
const $$ = (selector, parent = document) => [...parent.querySelectorAll(selector)];
let dirty = false;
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

async function action(callback, form = null) {
  if (busy) return;
  busy = true;
  const controls = $$("button, input, textarea, select").filter(el => !el.disabled);
  controls.forEach(el => { el.disabled = true; });
  const error = form && $(".form-error", form);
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
  return new Promise(resolve => {
    const dialog = $("#confirm-dialog");
    $("#confirm-message").textContent = message;
    const finish = value => { dialog.close(); resolve(value); };
    $("#confirm-accept").onclick = () => finish(true);
    $("#confirm-cancel").onclick = () => finish(false);
    dialog.oncancel = event => { event.preventDefault(); finish(false); };
    dialog.showModal();
  });
}

async function closeDialog(dialog) {
  if (busy) return;
  if (dirty && !await ask("有未保存的内容，确定放弃并关闭吗？")) return;
  dirty = false;
  dialog.close();
}
$$('[data-open]').forEach(button => button.addEventListener("click", () => {
  $(`#${button.dataset.open}`).showModal();
}));
$$('[data-close]').forEach(button => button.addEventListener("click", () => closeDialog(button.closest("dialog"))));
$$('dialog:not(#confirm-dialog)').forEach(dialog => {
  dialog.addEventListener("cancel", event => { event.preventDefault(); closeDialog(dialog); });
  dialog.addEventListener("input", () => { dirty = true; });
});
window.addEventListener("beforeunload", event => {
  if (dirty) { event.preventDefault(); event.returnValue = ""; }
});
$$('time[datetime]').forEach(el => {
  const date = new Date(el.dateTime);
  el.textContent = date.toLocaleDateString("zh-CN", {year: "numeric", month: "2-digit", day: "2-digit"});
  el.title = date.toLocaleString("zh-CN");
});

let filter = $("[data-filter].selected")?.dataset.filter || "all";
function filterList() {
  const query = $("#list-search")?.value.trim().toLocaleLowerCase() || "";
  let count = 0;
  $$("[data-list-item]").forEach(item => {
    item.hidden = !(filter === "all" || item.dataset.state === filter) || !item.dataset.search.toLocaleLowerCase().includes(query);
    if (!item.hidden) count++;
  });
  if ($("#no-results")) $("#no-results").hidden = count !== 0;
}
$$('[data-filter]').forEach(button => button.addEventListener("click", () => {
  filter = button.dataset.filter;
  $$('[data-filter]').forEach(tab => {
    tab.classList.toggle("selected", tab === button);
    tab.setAttribute("aria-pressed", String(tab === button));
  });
  filterList();
}));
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

if ($("#experience-data")) {
  const experiences = JSON.parse($("#experience-data").textContent);
  const dialog = $("#experience-dialog");
  const form = $("#experience-form");
  let editing = null;
  const starter = "## 背景\n\n\n## 任务\n\n\n## 行动\n\n\n## 结果\n";
  function openExperience(id = null) {
    editing = id === null ? null : experiences.find(item => item.id === Number(id));
    form.reset();
    $("[name=title]", form).value = editing?.title || "";
    $("[name=category]", form).value = editing?.category || "项目";
    $("[name=content_markdown]", form).value = editing?.content_markdown || starter;
    $("#experience-dialog-title").textContent = editing ? `编辑经历 · v${editing.version}` : "新增经历";
    $(".form-error", form).hidden = true;
    $("#experience-preview-details").open = false;
    dirty = false;
    dialog.showModal();
  }
  $("#new-experience").addEventListener("click", () => openExperience());
  $("#first-experience")?.addEventListener("click", () => openExperience());
  $$('[data-edit-experience]').forEach(button => button.addEventListener("click", () => openExperience(button.dataset.editExperience)));
  form.addEventListener("submit", event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    if (editing) data.expected_version = editing.version;
    action(async () => {
      await api(editing ? `/api/experiences/${editing.id}` : "/api/experiences", data, editing ? "PUT" : "POST");
      dirty = false;
      location.reload();
    }, form);
  });
  $("#experience-preview-details").addEventListener("toggle", async event => {
    if (!event.currentTarget.open) return;
    try { $("#experience-preview").innerHTML = await api("/api/preview", {text: $("[name=content_markdown]", form).value}); }
    catch (err) { notice(err.message, true); }
  });
  $$('[data-archive]').forEach(button => button.addEventListener("click", () => action(async () => {
    await api(`/api/experiences/${button.dataset.archive}/archive`, {archived: button.dataset.value === "true"});
    location.reload();
  })));
  $$('[data-delete-experience]').forEach(button => button.addEventListener("click", async () => {
    if (!await ask("删除这段未被引用的经历？删除后无法恢复。")) return;
    action(async () => {
      await api(`/api/experiences/${button.dataset.deleteExperience}`, {}, "DELETE");
      location.reload();
    });
  }));
}

if ($("#workspace-data")) {
  let workspace = JSON.parse($("#workspace-data").textContent);
  const frozen = workspace.status === "submitted";
  const id = workspace.id;
  const editor = $("#resume-markdown");
  function node(tag, text, className = "") {
    const el = document.createElement(tag);
    el.textContent = text;
    if (className) el.className = className;
    return el;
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
      if (ref.stale) {
        meta.append(node("span", `公共库 v${ref.current_version}`, "amber-text"));
        const sync = node("button", "同步材料", "text-button");
        sync.type = "button";
        sync.addEventListener("click", () => action(async () => {
          const selected = $$('[name=experience_ids]:checked').some(el => Number(el.value) === ref.experience_id);
          if (!selected) throw new Error("这段经历已取消勾选，请先保存草稿以移除引用。");
          await save();
          workspace = await api(`/api/workspaces/${id}/refs/${ref.experience_id}/sync`, {expected_updated_at: workspace.updated_at});
          showReferences();
          notice("引用材料已同步。简历正文保留原样，请按需调整。");
        }));
        meta.append(sync);
      }
      card.append(meta);
      const details = document.createElement("details");
      details.append(node("summary", "查看引用内容"), node("pre", ref.experience.content_markdown));
      card.append(details);
      container.append(card);
    });
    if (!refs.length) container.append(node("p", frozen ? "投递时未引用公共经历。" : "尚未保存引用的经历。", "form-hint"));
    if (!frozen) $("#stale-banner").hidden = !workspace.refs.some(ref => ref.stale);
  }
  showReferences();

  function setDirty(value) {
    dirty = value;
    $("#save-state").textContent = value ? "有未保存的修改" : "已保存";
    $("#save-state").classList.toggle("dirty", value);
  }
  let previewTimer;
  let previewSequence = 0;
  async function updatePreview() {
    const sequence = ++previewSequence;
    try {
      const html = await api("/api/preview", {text: editor.value});
      if (sequence !== previewSequence) return;
      $("#resume-preview").innerHTML = html;
      if (!editor.value) $("#resume-preview").append(node("p", "在左侧写下简历，预览会显示在这里。", "preview-placeholder"));
    } catch (err) { notice(err.message, true); }
  }
  async function save() {
    if (frozen) return;
    for (const field of [$("#company"), $("#position")]) {
      if (!field.value.trim()) throw new Error("请填写公司和岗位名称。");
    }
    workspace = await api(`/api/workspaces/${id}`, {
      company: $("#company").value, position: $("#position").value, jd_text: $("#jd-text").value,
      resume_markdown: editor.value,
      experience_ids: $$('[name=experience_ids]:checked').map(el => Number(el.value)),
      expected_updated_at: workspace.updated_at,
    }, "PUT");
    setDirty(false);
    showReferences();
  }
  if (!frozen) {
    $$("input,textarea", $("#studio")).forEach(el => el.addEventListener("input", () => setDirty(true)));
    editor.addEventListener("input", () => {
      clearTimeout(previewTimer);
      previewSequence++;
      previewTimer = setTimeout(updatePreview, 250);
      $("#word-count").textContent = `${editor.value.length} 字符`;
    });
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
        action(async () => { await save(); notice("草稿已保存。"); });
      }
    });
  }
  $("#export-pdf").addEventListener("click", () => action(async () => {
    if (!frozen) await save();
    const response = await fetch(`/api/workspaces/${id}/pdf`);
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || "PDF 导出失败。");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = `resume-${id}.pdf`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    notice("PDF 已生成，请查看浏览器下载。");
  }));
}
