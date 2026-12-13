"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const TYPES = {
  photo: { icon: "🖼️" },
  video: { icon: "🎬" },
  sticker: { icon: "😊" },
  other: { icon: "📄" },
};
// Output folder names are the same in every UI language.
const TYPE_FOLDERS = { photo: "Photos", video: "Videos", sticker: "Stickers", other: "Others" };

const state = {
  step: 1,
  maxStep: 1,
  scan: null,
  running: false,
  options: { mode: "type_date", grouping: "monthly", duplicates: "review" },
  lastStatus: null,
  pollTimer: null,
  checkTimer: null,
};

const fmtN = (n) => new Intl.NumberFormat(LOCALES[currentLang]).format(n);
const fmtCompact = (n) => new Intl.NumberFormat(LOCALES[currentLang], { notation: "compact" }).format(n);
const sum = (obj) => Object.values(obj || {}).reduce((a, b) => a + b, 0);

function fmtBytes(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let i = 0;
  while (value >= 1000 && i < units.length - 1) {
    value /= 1000;
    i++;
  }
  return `${value.toLocaleString(LOCALES[currentLang], { maximumFractionDigits: i >= 3 ? 1 : 0 })} ${units[i]}`;
}

function fmtDuration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v);
  }
  for (const child of children) if (child != null) node.append(child);
  return node;
}

let toastTimer;
function toast(message, kind = "error") {
  const node = $("#toast");
  node.textContent = message;
  node.dataset.kind = kind;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 6000);
}

class ApiError extends Error {
  constructor(message, code, params) {
    super(message);
    this.code = code;
    this.params = params || {};
  }

  // Translated message when the server sent a known error code.
  get text() {
    const key = `err.${this.code}`;
    return MESSAGES.en[key] ? t(key, this.params) : this.message;
  }
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, options);
  let data = {};
  try { data = await res.json(); } catch { /* no JSON body */ }
  if (!res.ok) throw new ApiError(data.error || t("err.http", { status: res.status }), data.code, data.params);
  return data;
}

const errorText = (e) => (e instanceof ApiError ? e.text : e.message);

function setBusy(btn, busy, text) {
  if (busy) {
    btn.dataset.html = btn.innerHTML;
    btn.disabled = true;
    btn.replaceChildren(el("span", { class: "spinner" }), text);
  } else {
    btn.disabled = false;
    if (btn.dataset.html) btn.innerHTML = btn.dataset.html;
  }
}

function setScanButton(key) {
  const btn = $("#btn-scan");
  btn.dataset.i18n = key;
  btn.textContent = t(key);
}

/* ---------- Navigation ---------- */

function updateStepper() {
  $$("#stepper li").forEach((li) => {
    const n = Number(li.dataset.step);
    li.classList.toggle("active", n === state.step);
    li.classList.toggle("done", n < state.step);
    $("button", li).disabled = state.running || n === 4 || n === state.step || n > state.maxStep;
  });
}

function goTo(step) {
  state.step = step;
  if (step < 4) state.maxStep = Math.max(state.maxStep, step);
  $$(".panel").forEach((p) => { p.hidden = Number(p.dataset.panel) !== step; });
  updateStepper();
  if (step === 2) renderOrganize();
  if (step === 3) renderSummary();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

/* ---------- Step 1: source ---------- */

function statCard(label, value, sub, cls = "") {
  return el("div", { class: `stat ${cls}` },
    el("span", { class: "stat-label", text: label }),
    el("span", { class: "stat-value", text: value }),
    sub ? el("span", { class: "stat-sub", text: sub }) : null);
}

function invalidateScan() {
  if (!state.scan) return;
  state.scan = null;
  state.maxStep = 1;
  $("#scan-result").hidden = true;
  $("#scan-empty").hidden = false;
  $("#btn-to-2").disabled = true;
  setScanButton("s1.scan");
  updateStepper();
}

async function scan() {
  const source = $("#source").value.trim();
  if (!source) {
    toast(t("s1.needSource"), "warn");
    $("#source").focus();
    return;
  }
  const btn = $("#btn-scan");
  setBusy(btn, true, t("s1.scanning"));
  try {
    state.scan = await api("/api/scan", { source });
    $("#source").value = state.scan.source;
    $("#destination").value = state.scan.suggested_destination;
    renderScan();
  } catch (e) {
    toast(errorText(e));
  } finally {
    setBusy(btn, false);
  }
  if (state.scan) setScanButton("s1.rescan");
}

function renderScan() {
  const s = state.scan;
  $("#scan-empty").hidden = true;
  $("#scan-result").hidden = false;
  $("#scan-stats").replaceChildren(
    statCard(t("s1.files"), fmtN(s.total), fmtBytes(s.bytes), "size"),
    ...Object.keys(TYPES).map((type) =>
      statCard(t(`type.${type}`), fmtN(s.by_type[type]), fmtBytes(s.bytes_by_type[type]), type)),
  );
  renderChart();
  const note = $("#s-undated");
  note.hidden = !s.undated;
  note.textContent = t("s1.undated", { n: fmtN(s.undated) });
  $("#btn-to-2").disabled = s.total === 0;
  if (s.total === 0) toast(t("s1.noFiles"), "warn");
}

function byYear() {
  const years = {};
  for (const [type, months] of Object.entries(state.scan.months)) {
    for (const [ym, n] of Object.entries(months)) {
      const year = ym.slice(0, 4);
      years[year] ??= Object.fromEntries(Object.keys(TYPES).map((type) => [type, 0]));
      years[year][type] += n;
    }
  }
  return years;
}

function renderChart() {
  const years = byYear();
  const keys = Object.keys(years).sort();
  const max = Math.max(1, ...keys.map((y) => sum(years[y])));
  $("#chart").replaceChildren(...keys.map((year, i) => {
    const total = sum(years[year]);
    const stack = el("div", {
      class: "bar-stack",
      style: `height:calc((100% - 20px) * ${total / max});animation-delay:${i * 30}ms`,
    });
    for (const type of ["other", "sticker", "video", "photo"]) {
      if (years[year][type]) stack.append(el("div", { class: `seg ${type}`, style: `flex:${years[year][type]}` }));
    }
    const detail = Object.keys(TYPES).map((type) => `${t(`type.${type}`)}: ${fmtN(years[year][type])}`).join("\n");
    return el("div", { class: "bar-col", title: `${t("s1.chartTitle", { year, total: fmtN(total) })}\n${detail}` },
      el("div", { class: "bar-track" }, el("span", { class: "bar-value", text: fmtCompact(total) }), stack),
      el("span", { class: "bar-label", text: year }));
  }));
}

/* ---------- Step 2: organization ---------- */

function examplePath(mode, grouping) {
  const parts = mode === "type_date" ? ["Photos"] : [];
  parts.push("2024");
  if (grouping !== "yearly") parts.push("2024-03");
  if (grouping === "daily") parts.push("2024-03-15");
  return parts.join(" / ");
}

function renderOrganize() {
  const { grouping, duplicates } = state.options;
  $$("[data-example]").forEach((n) => { n.textContent = examplePath(n.dataset.example, grouping); });
  $("#hint-grouping").textContent = t(`s2.hint.${grouping}`);
  $("#hint-duplicates").textContent = t(`s2.dup.hint.${duplicates}`);
  renderTree();
}

function dateNodes(months, openFirst) {
  const years = {};
  for (const [ym, n] of Object.entries(months || {})) (years[ym.slice(0, 4)] ??= {})[ym] = n;
  const { grouping } = state.options;
  return Object.keys(years).sort().reverse().map((year, i) => ({
    name: year,
    n: sum(years[year]),
    open: openFirst && i === 0,
    children: grouping === "yearly" ? null : Object.keys(years[year]).sort().map((ym) => ({
      name: ym,
      n: years[year][ym],
      children: grouping === "daily" ? [{ name: `${ym}-DD`, note: t("tree.dayNote") }] : null,
    })),
  }));
}

function destinationName() {
  const destination = $("#destination").value.trim().replace(/\/+$/, "");
  return destination.split("/").pop() || "Sorted_Photos";
}

function renderTree() {
  const { mode, duplicates } = state.options;
  const months = state.scan?.months || {};
  let nodes;
  if (mode === "type_date") {
    nodes = Object.keys(TYPES).filter((type) => sum(months[type]) > 0).map((type, i) => ({
      name: TYPE_FOLDERS[type],
      icon: TYPES[type].icon,
      cls: type,
      n: sum(months[type]),
      open: i === 0,
      children: dateNodes(months[type], i === 0),
    }));
  } else {
    const all = {};
    for (const m of Object.values(months)) {
      for (const [ym, n] of Object.entries(m)) all[ym] = (all[ym] || 0) + n;
    }
    nodes = dateNodes(all, true);
  }
  if (duplicates === "review") {
    nodes.push({ name: "_REVIEW", icon: "⚠️", children: [{ name: "Duplicates", note: t("tree.dupNote") }] });
  }
  nodes.push({ name: "manifest.csv", file: true, note: t("tree.manifestNote") });
  $("#tree").replaceChildren(renderNode({ name: destinationName(), icon: "📦", open: true, children: nodes }));
}

function renderNode(n) {
  const row = el("span", { class: "node-row" },
    el("span", { "aria-hidden": "true", text: n.icon || (n.file ? "📄" : "📁") }),
    el("span", { class: "node-name", text: n.name }),
    n.n != null ? el("span", { class: "node-count", text: fmtN(n.n) }) : null,
    n.note ? el("span", { class: "node-note", text: n.note }) : null);
  if (!n.children?.length) return el("div", { class: "node leaf" }, row);
  const details = el("details", { class: `node ${n.cls || ""}` },
    el("summary", {}, row),
    el("div", { class: "children" }, ...n.children.map(renderNode)));
  details.open = Boolean(n.open);
  return details;
}

/* ---------- Step 3: destination ---------- */

function renderSummary() {
  const s = state.scan;
  const o = state.options;
  const rows = [
    [t("sum.source"), s.source, "mono"],
    [t("sum.files"), t("sum.filesValue", { n: fmtN(s.total), size: fmtBytes(s.bytes) })],
    [t("sum.structure"), t(`sum.structure.${o.mode}`)],
    [t("sum.dates"), t(`sum.dates.${o.grouping}`)],
    [t("sum.duplicates"), t(`sum.duplicates.${o.duplicates}`)],
    [t("sum.example"), `${examplePath(o.mode, o.grouping)} / IMG_20240315_101500.jpg`, "mono"],
  ];
  $("#summary").replaceChildren(...rows.flatMap(([k, v, cls]) => [
    el("dt", { text: k }),
    el("dd", { text: v, class: cls || "" }),
  ]));
  $("#callout").innerHTML = t("s3.callout", { size: fmtBytes(s.bytes) });
  checkDestination();
}

function setMsg(text, kind) {
  const msg = $("#destination-msg");
  msg.textContent = text;
  msg.dataset.kind = kind;
  msg.hidden = false;
}

async function checkDestination() {
  const destination = $("#destination").value.trim();
  const start = $("#btn-start");
  start.disabled = true;
  if (!destination) {
    setMsg(t("s3.needDestination"), "warn");
    return;
  }
  try {
    const r = await api("/api/check-destination", { source: state.scan.source, destination });
    if (destination !== $("#destination").value.trim()) return;
    const action = t(r.exists ? "s3.willUse" : "s3.willCreate");
    if (r.free < state.scan.bytes) {
      setMsg(`⚠ ${t("s3.lowSpace", { action, free: fmtBytes(r.free), needed: fmtBytes(state.scan.bytes) })}`, "warn");
    } else {
      setMsg(`✓ ${t("s3.space", { action, free: fmtBytes(r.free) })}`, "ok");
    }
    start.disabled = false;
  } catch (e) {
    if (destination === $("#destination").value.trim()) setMsg(`✕ ${errorText(e)}`, "error");
  }
}

async function start() {
  const btn = $("#btn-start");
  setBusy(btn, true, t("s3.starting"));
  try {
    await api("/api/sort", { source: state.scan.source, destination: $("#destination").value.trim(), ...state.options });
    state.running = true;
    $("#run-progress").hidden = false;
    $("#run-result").hidden = true;
    renderProgress({ phase: "preparing", current: 0, total: 0, started: 0, now: 0 });
    goTo(4);
    poll();
  } catch (e) {
    toast(errorText(e));
  } finally {
    setBusy(btn, false);
  }
}

/* ---------- Step 4: progress and result ---------- */

async function poll() {
  clearTimeout(state.pollTimer);
  let status;
  try {
    status = await api("/api/status");
  } catch {
    state.pollTimer = setTimeout(poll, 1500);
    return;
  }
  state.lastStatus = status;
  if (status.status === "running") {
    state.running = true;
    renderProgress(status);
    state.pollTimer = setTimeout(poll, 500);
  } else {
    state.running = false;
    renderResult(status);
  }
  updateStepper();
}

function renderProgress(st) {
  $("#run-progress").hidden = false;
  $("#run-result").hidden = true;
  const phase = st.phase === "copying" ? "copying" : "hashing";
  const partial = st.total ? st.current / st.total : 0;
  const overall = phase === "copying" ? 0.15 + 0.85 * partial : 0.15 * partial;
  $("#pct").textContent = Math.floor(overall * 100);
  $("#bar").style.width = `${(overall * 100).toFixed(1)}%`;
  $("#run-phase").textContent = t(`run.${st.phase}`) === `run.${st.phase}` ? t("run.working") : t(`run.${st.phase}`);
  const order = ["hashing", "copying"];
  $$(".phase").forEach((ph) => {
    const i = order.indexOf(ph.dataset.phase);
    ph.classList.toggle("active", i === order.indexOf(phase));
    ph.classList.toggle("done", i < order.indexOf(phase));
  });
  $("#count").textContent = st.total ? t("run.count", { current: fmtN(st.current), total: fmtN(st.total) }) : "";
  let time = st.started ? t("run.elapsed", { time: fmtDuration(st.now - st.started) }) : "";
  if (phase === "copying" && st.current > 25) {
    const pace = (st.now - st.phase_started) / st.current;
    time += t("run.remaining", { time: fmtDuration(pace * (st.total - st.current)) });
  }
  $("#eta").textContent = time;
  $("#current-file").textContent = st.file || "";
}

function renderResult(st) {
  if (st.status === "idle") {
    goTo(1);
    return;
  }
  $("#run-progress").hidden = true;
  $("#run-result").hidden = false;
  const icon = $("#result-icon");
  if (st.status === "error") {
    const message = st.error_code && MESSAGES.en[`err.${st.error_code}`]
      ? t(`err.${st.error_code}`, st.error_params)
      : st.error;
    icon.textContent = "!";
    icon.dataset.kind = "error";
    $("#result-title").textContent = t("result.errorTitle");
    $("#result-lead").textContent = t("result.errorLead", { error: message });
    $("#result-stats").replaceChildren();
    $("#result-path").textContent = "";
    $("#btn-open").hidden = true;
    return;
  }
  const r = st.result;
  const cancelled = st.status === "cancelled";
  icon.textContent = cancelled ? "❚❚" : "✓";
  icon.dataset.kind = cancelled ? "warn" : "ok";
  $("#result-title").textContent = t(cancelled ? "result.cancelledTitle" : "result.doneTitle");
  $("#result-lead").textContent = cancelled
    ? t("result.cancelledLead", { n: fmtN(r.copies) })
    : t("result.doneLead", { n: fmtN(r.copies), time: fmtDuration(st.finished - st.started) });
  const duplicates = r.duplicates_skipped
    ? statCard(t("result.duplicates"), fmtN(r.duplicates_skipped), t("result.skipped"), "dup")
    : statCard(t("result.duplicates"), fmtN(r.duplicates), t("result.inReview"), "dup");
  $("#result-stats").replaceChildren(
    ...Object.keys(TYPES).map((type) => statCard(t(`type.${type}`), fmtN(r.by_type[type]), null, type)),
    duplicates,
    statCard(t("result.size"), fmtBytes(r.bytes), null, "size"),
  );
  $("#result-path").textContent = r.destination;
  $("#btn-open").hidden = false;
}

/* ---------- Language ---------- */

function changeLanguage(lang) {
  setLang(lang);
  $$(".lang-switch button").forEach((b) => b.classList.toggle("active", b.dataset.lang === lang));
  if (state.scan) renderScan();
  if (state.step === 2) renderOrganize();
  if (state.step === 3) renderSummary();
  if (state.step === 4 && state.lastStatus) {
    if (state.lastStatus.status === "running") renderProgress(state.lastStatus);
    else renderResult(state.lastStatus);
  }
}

/* ---------- Events ---------- */

async function pick(field, btn) {
  setBusy(btn, true, t("common.opening"));
  try {
    const r = await api("/api/pick-folder", { field });
    if (!r.path) return;
    $(`#${field}`).value = r.path;
    if (field === "source") {
      invalidateScan();
      scan();
    } else {
      checkDestination();
    }
  } catch (e) {
    toast(errorText(e));
  } finally {
    setBusy(btn, false);
  }
}

function bind() {
  $("#btn-scan").addEventListener("click", scan);
  $("#btn-to-2").addEventListener("click", () => goTo(2));
  $("#source").addEventListener("input", invalidateScan);
  $("#source").addEventListener("keydown", (e) => { if (e.key === "Enter") scan(); });
  $("#destination").addEventListener("input", () => {
    $("#btn-start").disabled = true;
    clearTimeout(state.checkTimer);
    state.checkTimer = setTimeout(checkDestination, 350);
  });
  $("#btn-start").addEventListener("click", start);
  $$("[data-pick]").forEach((b) => b.addEventListener("click", () => pick(b.dataset.pick, b)));
  $$("[data-go]").forEach((b) => b.addEventListener("click", () => goTo(Number(b.dataset.go))));
  $$("#stepper button").forEach((b) => b.addEventListener("click", () => goTo(Number(b.closest("li").dataset.step))));
  $$('input[name="mode"], input[name="grouping"], input[name="duplicates"]').forEach((input) => {
    input.addEventListener("change", () => {
      state.options[input.name] = input.value;
      renderOrganize();
    });
  });
  $$(".lang-switch button").forEach((b) => b.addEventListener("click", () => changeLanguage(b.dataset.lang)));
  $("#btn-cancel").addEventListener("click", async () => {
    if (!confirm(t("run.confirmCancel"))) return;
    try { await api("/api/cancel", {}); } catch (e) { toast(errorText(e)); }
  });
  $("#btn-open").addEventListener("click", async () => {
    try { await api("/api/open-result", {}); } catch (e) { toast(errorText(e)); }
  });
  $("#btn-new").addEventListener("click", () => {
    invalidateScan();
    $("#destination").value = "";
    goTo(1);
    scan();
  });
}

async function init() {
  bind();
  changeLanguage(detectLang());
  try {
    const d = await api("/api/defaults");
    if (d.source) $("#source").value = d.source;
  } catch { /* no defaults */ }
  const status = await api("/api/status").catch(() => null);
  if (status?.status === "running") {
    state.running = true;
    goTo(4);
    poll();
  } else {
    goTo(1);
  }
}

init();
