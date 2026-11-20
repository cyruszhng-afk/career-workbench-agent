"use strict";

function mountResumePreview(url, getDraft, hasSavedText) {
  const view = $("#pdf-preview-view");
  const stage = $("#pdf-preview-stage");
  const paper = $("#pdf-preview-page");
  const status = $("#pdf-preview-status");
  const message = $("#pdf-preview-message");
  const retry = $("#pdf-preview-retry");
  const zoom = $("#pdf-zoom");
  const prev = $("#pdf-prev-page");
  const next = $("#pdf-next-page");
  let library;
  let timer;
  let current;
  let pageNumber = 1;
  let paintSequence = 0;
  let canvasRender;
  let textRender;

  function setStatus(text, tone = "") {
    status.textContent = text;
    status.dataset.tone = tone;
  }

  function showMessage(text, canRetry = false) {
    $("#pdf-preview-error").textContent = text;
    retry.hidden = !canRetry;
    message.hidden = !text;
    view.hidden = true;
    paper.replaceChildren();
  }

  function cancelPaint() {
    paintSequence++;
    canvasRender?.cancel();
    textRender?.cancel();
    canvasRender = textRender = null;
    return paintSequence;
  }

  async function paint() {
    const state = current;
    if (!state?.pdf) return;
    const {pdf, TextLayer} = state;
    const sequence = cancelPaint();
    view.hidden = false;
    $("#pdf-page-controls").hidden = pdf.numPages === 1;
    $("#pdf-current-page").textContent = `${pageNumber} / ${pdf.numPages}`;
    prev.disabled = pageNumber === 1;
    next.disabled = pageNumber === pdf.numPages;
    try {
      const page = await pdf.getPage(pageNumber);
      if (sequence !== paintSequence) return;
      const padding = Number.parseFloat(getComputedStyle(stage).paddingInlineStart);
      const fitWidth = Math.min(794, Math.max(1, stage.clientWidth - 2 * padding));
      const scale = zoom.value === "fit"
        ? fitWidth / page.getViewport({scale: 1}).width
        : Number(zoom.value) * (96 / 72);
      const viewport = page.getViewport({scale});
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(viewport.width * pixelRatio);
      canvas.height = Math.ceil(viewport.height * pixelRatio);
      canvas.setAttribute("aria-hidden", "true");
      const layer = node("div", "", "pdf-text-layer");
      layer.style.setProperty("--total-scale-factor", scale);
      layer.style.setProperty("--scale-round-x", "1px");
      layer.style.setProperty("--scale-round-y", "1px");
      canvasRender = page.render({
        canvas, viewport, transform: [pixelRatio, 0, 0, pixelRatio, 0, 0],
      });
      textRender = new TextLayer({textContentSource: page.streamTextContent(), container: layer, viewport});
      await Promise.all([canvasRender.promise, textRender.render()]);
      if (sequence !== paintSequence) return;
      canvasRender = textRender = null;
      paper.style.width = `${viewport.width}px`;
      paper.style.height = `${viewport.height}px`;
      paper.replaceChildren(canvas, layer);
      const count = pdf.numPages;
      setStatus(`共 ${count} 页`, count > 1 ? "overflow" : "ok");
    } catch {
      if (sequence !== paintSequence) return;
      cancelPaint();
      setStatus("预览失败");
      showMessage("无法显示 PDF 预览，可以重试或直接导出。", true);
    }
  }

  async function openPdf(state) {
    try {
      const blob = await state.file;
      if (current !== state) return;
      library ??= import("/static/vendor/pdfjs/pdf.min.mjs").then(pdfjs => {
        pdfjs.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.mjs";
        return {...pdfjs, worker: pdfjs.PDFWorker.create({})};
      }).catch(error => {
        library = null;
        throw error;
      });
      const [{getDocument, TextLayer, worker}, buffer] = await Promise.all([library, blob.arrayBuffer()]);
      if (current !== state) return;
      state.task = getDocument({
        data: new Uint8Array(buffer), worker, useWasm: false, disableWorkerRendering: true,
      });
      const pdf = await state.task.promise;
      if (current !== state) return;
      state.pdf = pdf;
      state.TextLayer = TextLayer;
      pageNumber = Math.min(pageNumber, pdf.numPages);
      await paint();
    } catch (error) {
      if (current !== state) return;
      setStatus("预览失败");
      showMessage(state.hasFile ? "无法打开 PDF 预览，可以重试或直接导出。" : error.message, true);
    }
  }

  async function fetchPdf(draft, signal) {
    const response = await fetch(
      draft ? url : `${url}?allow_multiple_pages=true`,
      draft ? {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(draft), signal,
      } : {signal},
    );
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new Error(error?.detail || "PDF 生成失败，请稍后重试。");
    }
    return response.blob();
  }

  function load() {
    clearTimeout(timer);
    if (current) return current.file;
    const draft = getDraft();
    if (!(draft ? draft.text.trim() : hasSavedText)) {
      return Promise.reject(new Error("请填写简历正文。"));
    }
    const controller = new AbortController();
    const state = {controller};
    state.file = fetchPdf(draft, controller.signal).then(blob => {
      state.hasFile = true;
      return blob;
    });
    current = state;
    void openPdf(state);
    return state.file;
  }

  function schedule(delay = 450) {
    clearTimeout(timer);
    cancelPaint();
    if (current) {
      current.controller.abort();
      if (current.task) void current.task.destroy().catch(() => {});
      current = null;
    }
    const draft = getDraft();
    if (!(draft ? draft.text.trim() : hasSavedText)) {
      setStatus("待填写");
      showMessage("输入简历正文后将在此预览。");
      return;
    }
    setStatus(view.hidden ? "正在排版…" : "正在更新…");
    message.hidden = true;
    timer = setTimeout(() => void load().catch(() => {}), delay);
  }

  function turnPage(step) {
    const count = current?.pdf?.numPages;
    const target = pageNumber + step;
    if (!count || target < 1 || target > count) return;
    pageNumber = target;
    stage.scrollTop = 0;
    void paint();
  }
  prev.addEventListener("click", () => turnPage(-1));
  next.addEventListener("click", () => turnPage(1));
  zoom.addEventListener("change", () => void paint());
  retry.addEventListener("click", () => schedule(0));
  let lastWidth = 0;
  new ResizeObserver(() => {
    if (stage.clientWidth === lastWidth) return;
    lastWidth = stage.clientWidth;
    if (lastWidth && zoom.value === "fit") void paint();
  }).observe(stage);
  schedule(0);
  return {schedule, download: load};
}
