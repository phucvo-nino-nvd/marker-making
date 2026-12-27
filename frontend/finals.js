"use strict";

// Rendering and exports share the same verified result. UI-only state (copy
// numbers, locks, selection, timers) stays outside the competition payload.
const $ = id => document.getElementById(id);
const sizes = ["S", "M", "L", "XL"];
const tints = { S: "#4cc7b1", M: "#ffbe55", L: "#7ba4ff", XL: "#cb97f5" };
const limitKeys = ["max_layers", "max_sets", "max_length_mm"];
const rotationLabels = {
  fixed: "Tất cả một chiều",
  set: "Mỗi bộ một chiều",
  free: "Tự do · 0° hoặc 180°",
  any: "Xoay mọi góc · ngoài đề"
};
// A hand edit can use any angle while the plans beside it stay within the brief,
// so the mode is read from the plan on screen.
const rotationOf = (f, candidate = getCandidate(f)) => candidate?.rotation || f.config?.rotation;
const isAny = f => !!f?.plan && rotationOf(f) === "any";
const paths = {
  upload: "M4 15v5h16v-5M12 16V3M6 9l6-6 6 6",
  download: "M4 15v5h16v-5M12 3v13M6 10l6 6 6-6",
  folder: "M2.5 5h7l2 2h10v12h-19zM3 10h18",
  external: "M10 5H5v14h14v-5M13 4h7v7M20 4 10 14",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1 1M18 6l1-1M5 19l1-1M18 18l1 1",
  moon: "M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z",
  close: "M6 6l12 12M6 18 18 6",
  check: "M4 12l5 5L20 6",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M9 9a3 3 0 1 1 4 2.8q-1 .5-1 2.2M12 17v.1",
  play: "M6 4v16l13-8z",
  stop: "M5 5h14v14H5z",
  report: "M5 3h10l4 4v14H5zM14 3v5h5M8 12h8M8 16h6",
  drawing: "M3 5h18v14H3zM7 9h4v6H7zM14 9h3v3h-3zM14 15h3",
  edit: "M4 16 17 3l4 4L8 20l-5 1zM14 6l4 4M13 20h8",
  minus: "M5 12h14",
  plus: "M5 12h14M12 5v14",
  undo: "M9 5l-6 6 6 6M3 11h11a6 6 0 0 1 6 6v2",
  lock: "M5 10h14v11H5zM8 10V6a4 4 0 1 1 8 0v4M12 14v3",
  shield: "M12 3l8 3v6c0 5-3.4 7.8-8 9-4.6-1.2-8-4-8-9V6zM8.5 12l2.5 2.5L15.5 9.500",
  layers: "M12 3l9 5-9 5-9-5zM3 12.500l9 5 9-5M3 17l9 5 9-5",
  compare: "M5 20V10M12 20V4M19 20v-7M3 20h18",
  shape: "M8 3l-5 4 2.500 3.500L7 9.500V21h10V9.500l1.500 1L21 7l-5-4c-1 2-2.300 3-4 3S9 5 8 3z",
  left: "M4.500 9.500h9a5.500 5.500 0 0 1 0 11H8M8.500 5l-4.500 4.500L8.500 14",
  right: "M19.500 9.500h-9a5.500 5.500 0 0 0 0 11H16M15.500 5l4.500 4.500L15.500 14",
  replay: "M4 12a8 8 0 1 0 2.600-5.900M4 4v5h5",
  waste: "M3 6h18v12H3zM7 18 13 6M12 18l6-12M3 15l4.500-9",
  tag: "M4 4h8l8.500 8.500-8 8L4 12zM8 8v.1",
  expand: "M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5",
  fabric: "M4 5h16v11a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3zM4 10h16M9 5v14",
  ruler: "M3 8h18v8H3zM7 8v3M11 8v4M15 8v3M19 8v4",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  table: "M3 5h18v14H3zM3 10h18M9 10v9",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2",
  alert: "M12 3l10 18H2zM12 10v5M12 18v.1",
  bench: "M2 7h20v7H2zM5 14v6M19 14v6M14 7v7"
};
const icon = name => `<svg class="glyph" aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
const esc = value => String(value).replace(/[&<>"']/g, ch => `&#${ch.charCodeAt(0)};`);
const chip = size => `<span class="chip"><i class="swatch" style="background:${tints[size]}"></i>${size}</span>`;
const tinted = (option, size) => { option.dataset.tint = tints[size]; return option; };
const label = name => name.replace(/\.json$/i, "");
const sum = list => list.reduce((total, n) => total + n, 0);
const count = order => sum(sizes.map(size => order[size] || 0));
const formatters = new Map();
function fmt(value, digits = 0) {
  if (!Number.isFinite(value)) return "–";
  if (!formatters.has(digits)) formatters.set(digits, new Intl.NumberFormat("vi-VN", {
    minimumFractionDigits: digits, maximumFractionDigits: digits
  }));
  return formatters.get(digits).format(value);
}
const mmText = mm => mm.toLocaleString("vi-VN", { maximumFractionDigits: 6 });
const meters = mm => `${fmt(mm / 1000, 3)} m`;
const pct = p => `${fmt(p, 2)}%`;
const clock = () => performance.now() / 1000;
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

function message(id, text = "") {
  const node = $(id);
  node.textContent = text;
  node.hidden = !text;
}

async function api(url, body) {
  const response = await fetch("/api/" + url, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  const value = await response.json().catch(() => null);
  if (!response.ok || value === null) throw Error(value?.error || `Máy chủ trả về lỗi ${response.status}.`);
  return value;
}

document.querySelectorAll("[data-icon]").forEach(el => el.innerHTML = icon(el.dataset.icon));
const isDark = () => document.documentElement.dataset.theme === "dark";
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("theme").innerHTML = icon(dark ? "sun" : "moon");
  $("theme").title = dark ? "Chuyển sang giao diện sáng" : "Chuyển sang giao diện tối";
  $("theme").setAttribute("aria-label", $("theme").title);
}
setTheme(isDark());
$("theme").onclick = () => {
  const dark = !isDark();
  try { localStorage.setItem("resonance-theme", dark ? "dark" : "light"); } catch { /* private window */ }
  if (!document.startViewTransition || calm()) return setTheme(dark);
  // A resize can skip the crossfade. The theme still changes.
  const change = document.startViewTransition(() => setTheme(dark));
  for (const step of [change.ready, change.finished]) step.catch(() => {});
};
function toast(text, name = "check") {
  const node = document.createElement("div");
  node.className = "toast" + (name === "alert" ? " bad" : "");
  node.innerHTML = icon(name) + `<span>${esc(text)}</span>`;
  $("toasts").append(node);
  while ($("toasts").children.length > 3) $("toasts").firstChild.remove();
  setTimeout(() => { node.classList.add("leaving"); setTimeout(() => node.remove(), 300); }, 3600);
}
$("aboutOpen").onclick = $("privacyMore").onclick = () => $("about").showModal();
$("closeAbout").onclick = () => $("about").close();
$("closeVerify").onclick = () => $("verify").close();
for (const id of ["about", "guide", "verify"]) $(id).onclick = e => { if (e.target === $(id)) $(id).close(); };
$("help").onclick = () => $("guide").showModal();
$("closeHelp").onclick = () => $("guide").close();

const files = new Map();
let current = null, serial = 0, editor = null;
let info = { samples: [], sample_info: [], max_parallel: 1, max_seconds: 600, gpu: false, large_sets: false };
const selectedFiles = () => [...files.values()].filter(f => f.checked);
const active = f => Boolean(f?.job);
const task = () => $("options").elements.task.value;
const getCandidate = f => f.choice === -1 ? f.custom : f.plan?.candidates[f.choice];

// Reject malformed previews early. /api/plan and /api/check apply the full
// independent checks, including polygon validity, rigid transforms and inventory.
function validatePreview(input) {
  if (!input || !Number.isFinite(input.W) || input.W <= 0 || !Array.isArray(input.pieces) ||
      !input.pieces.length || !input.order || typeof input.order !== "object") {
    throw Error("Cần khổ vải W, đơn hàng order và danh sách pieces.");
  }
  for (const [s, n] of Object.entries(input.order)) {
    if (!sizes.includes(s) || !Number.isSafeInteger(n) || n < 0) throw Error("Kiểm tra số lượng từng cỡ trong order.");
  }
  if (count(input.order) < 1) throw Error("Đơn chưa có sản phẩm.");
  for (const p of input.pieces) {
    if (!p || !sizes.includes(p.size) || !(Number.isSafeInteger(p.id) || (typeof p.id === "string" && p.id.trim())) ||
        !Number.isSafeInteger(p.quantity) || p.quantity < 1 || !Array.isArray(p.vertices) ||
        p.vertices.length < 3 || !p.vertices.every(v => Array.isArray(v) && v.length === 2 && v.every(Number.isFinite))) {
      throw Error("Kiểm tra id, size, quantity và vertices của từng chi tiết.");
    }
  }
  for (const size of sizes) {
    if (input.order[size] && !input.pieces.some(p => p.size === size)) throw Error(`Thiếu bộ rập cỡ ${size}.`);
  }
}

function addFile(name, input, sample = false) {
  validatePreview(input);
  // Forward only fields needed to solve the order. A drawing file can carry
  // additional factory notes or names, which do not belong in a solver job.
  const { W, order } = input;
  const pieces = input.pieces.map(({ id, size, quantity, vertices }) => ({ id, size, quantity, vertices }));
  const file = { key: ++serial, name, input: { W, order, pieces }, sample, choice: 0, marker: 0, checked: false,
                 angles: { free: new Map(), any: new Map() }, spin: new Map(), trace: [], view: "result", fresh: true };
  files.set(file.key, file);
  return file;
}

function chooseFile(f, single = true) {
  if (single) for (const entry of files.values()) entry.checked = entry === f;
  current = f || null;
  $("welcome").hidden = !!f;
  $("work").hidden = !f;
  if (!f) document.title = "Resonance · Kế hoạch cắt";
  if (f) {
    $("order").innerHTML = `<div class="sizes">${sizes.map(size =>
      `<div class="${f.input.order[size] ? "" : "absent"}" style="--tint:${tints[size]}">${chip(size)}<strong>${fmt(f.input.order[size] || 0)}</strong></div>`
    ).join("")}</div>`;
    $("mix").innerHTML = sizes.map(size => {
      const available = f.input.pieces.some(p => p.size === size);
      const n = f.config?.mix?.[size] ?? (f.input.order[size] ? 1 : 0);
      return `<label>${size}<input type="number" min="0" step="1" id="mix${size}" value="${n}" ${available ? "" : "disabled"}></label>`;
    }).join("");
    f.previewSize ||= sizes.find(s => f.input.order[s]);
    renderContent();
  }
  if (!f) $("mix").replaceChildren();
  $("order").hidden = $("verifyOpen").hidden = !f;
  renderFiles();
  renderOptions();
}

function renderFiles() {
  document.body.classList.toggle("no-files", !files.size);
  if (!files.size) {
    $("fileList").replaceChildren();
    return;
  }
  const total = selectedFiles().length;
  const previousTop = $("fileList").querySelector(".file-list")?.scrollTop || 0;
  const header = files.size > 1 ?
    `<div class="row file-row"><label class="check"><input id="selectAll" type="checkbox" ${total === files.size ? "checked" : ""}>Chọn tất cả</label>
     <div class="spacer"></div><span class="note">${total} / ${files.size}</span></div>` : "";
  $("fileList").innerHTML = header + `<div class="file-list">${[...files.values()].map(f => {
    const score = f.plan?.candidates[f.plan.best]?.score;
    const stat = active(f) ? (f.job.state === "queued" ? "Chờ" : "Đang tính") :
      f.error ? "Lỗi" : score?.valid ? pct(score.utilization_pct) : f.sample ? "Mẫu" : "";
    const entering = f.fresh ? " entering" : "";
    f.fresh = false;
    return `<div class="file row${f === current ? " active" : ""}${entering}" data-key="${f.key}">
      ${files.size > 1 ? `<input type="checkbox" aria-label="Chọn ${esc(f.name)}" ${f.checked ? "checked" : ""}>` : ""}
      <button type="button" class="select-file" title="${esc(f.name)}"><span>${esc(f.name)}</span>
      <span class="${f.error ? "failed" : score ? "done" : ""}">${stat}</span></button>
      <button type="button" class="plain remove" aria-label="Bỏ ${esc(f.name)}" title="Bỏ tệp" ${active(f) ? "disabled" : ""}>${icon("trash")}</button>
    </div>`;
  }).join("")}</div>`;
  $("fileList").querySelector(".file-list").scrollTop = previousTop;
  if ($("selectAll")) $("selectAll").indeterminate = total > 0 && total < files.size;
}

$("fileList").onclick = event => {
  if (event.target.id === "selectAll") {
    for (const f of files.values()) f.checked = event.target.checked;
  } else {
    const el = event.target.closest(".file");
    if (!el) return;
    const f = files.get(Number(el.dataset.key));
    if (event.target.type === "checkbox") f.checked = event.target.checked;
    else if (event.target.closest(".remove")) {
      if (active(f)) return;
      files.delete(f.key);
      if (f === current || files.size < 2) return chooseFile(selectedFiles()[0] || files.values().next().value);
    } else if (event.target.closest(".select-file")) return chooseFile(f);
  }
  const only = selectedFiles();
  if (only.length === 1 && only[0] !== current) return chooseFile(only[0], false);
  renderFiles();
  renderOptions();
};

let loadGeneration = 0;
async function openFiles(list) {
  ++loadGeneration;
  const errors = [], loaded = [];
  for (const file of [...list].filter(p => /\.json$/i.test(p.name))) {
    try { loaded.push(addFile(file.name, JSON.parse(await file.text()))); }
    catch (e) { errors.push(`${file.name} · ${e instanceof SyntaxError ? "Tệp JSON lỗi cú pháp." : e.message}`); }
  }
  if (loaded.length) {
    chooseFile(loaded[0]);
    if (loaded.length > 1) toast(`Đã mở ${loaded.length} đơn`);
  }
  else if (!errors.length) errors.push("Chưa tìm thấy tệp .json.");
  message("fileError", errors.slice(0, 3).join("\n"));
  if (errors.length && !files.size) toast(errors[0], "alert");
}
async function sample(name) {
  const generation = ++loadGeneration;
  message("fileError");
  try {
    const found = [...files.values()].find(f => f.sample && f.name === name);
    const input = found ? null : await api("sample?name=" + encodeURIComponent(name));
    if (generation === loadGeneration) {
      chooseFile(found || addFile(name, input, true));
    }
  } catch (e) { message("fileError", e.message); }
}
$("openWelcome").onclick = $("openFiles").onclick = () => $("pick").click();
$("openFolder").onclick = $("openWelcomeFolder").onclick = () => $("folder").click();
$("sampleGrid").onclick = e => {
  const card = e.target.closest("[data-sample]");
  if (card) sample(card.dataset.sample);
};
// The logo returns to the first screen without losing opened files.
document.querySelector(".brand").onclick = e => { e.preventDefault(); chooseFile(null); };
for (const id of ["pick", "folder"]) $(id).onchange = e => {
  openFiles(e.target.files);
  e.target.value = "";
};
$("samples").onchange = e => {
  if (e.target.value) sample(e.target.value);
  e.target.value = "";
};
// Three direction modes, drawn as what they do to the pieces.
const directionCards = [
  ["free", "Tự do", "Từng chi tiết 0° hoặc 180°", [0, 1, 0]],
  ["set", "Mỗi bộ một chiều", "Cả bộ cùng xoay 0° hoặc 180°", [0, 1, 1]],
  ["fixed", "Tất cả một chiều", "Giữ nguyên chiều trong tệp rập", [0, 0, 0]],
  ["any", "Xoay mọi góc", "Góc bất kỳ, chỉ để thử nghiệm", [0, 0, 0]]
];
$("directions").innerHTML = directionCards.map(([value, name, note, turns]) => `<label data-mode="${value}" ${value === "any" ? "hidden" : ""}>
  <input type="radio" name="direction" value="${value}" ${value === "free" ? "checked" : ""}>
  <svg viewBox="0 0 58 34" aria-hidden="true">${turns.map((t, i) => `<g class="turn${t ? " flip" : ""}">
    <path d="M${4+i*17.5} 9h10l5 8-5 8h-10z" fill="${[tints.S, tints.L, tints.L][i]}" stroke="#0b1533" stroke-width="1"
      ${value === "any" ? `transform="rotate(${[-35, 62, 20][i]} ${11.5+i*17.5} 17) scale(.86) translate(${1.9 + i*2.85} 2.8)"` : t ? `transform="rotate(180 ${11.5+i*17.5} 17)"` : ""}/></g>`).join("")}</svg>
  <strong>${name}${value === "any" ? ` <em>Ngoài đề</em>` : ""}</strong><small>${note}</small></label>`).join("");
$("directions").onchange = e => {
  $("rotation").value = e.target.value;
  if (current) renderContent();
};
function syncDirection() {
  const card = $("directions").querySelector(`[value="${$("rotation").value}"]`);
  if (card) card.checked = true;
}
$("rotation").addEventListener("change", () => { syncDirection(); if (current) renderContent(); });

// Angle rules chosen before solving. A rule fixes every copy of one piece of one size.
const angleKey = (size, id) => JSON.stringify([size, id]);
// Half turns belong to the brief's free mode. The any-angle mode keeps its own rules.
const ruleMode = () => { const mode = $("rotation").value; return mode === "free" || (mode === "any" && info.any_angles) ? mode : null; };
const ruleMap = f => f.angles[ruleMode()] || new Map();
const angleRules = f => [...ruleMap(f)].map(([key, angle]) => { const [size, piece_id] = JSON.parse(key); return { size, piece_id, angle }; })
    .sort((a, b) => sizes.indexOf(a.size) - sizes.indexOf(b.size) || String(a.piece_id).localeCompare(String(b.piece_id)));
const rulesText = rules => JSON.stringify((rules || []).map(r => [r.size, r.piece_id, r.angle]));
function renderAngleSummary() {
  const n = current ? ruleMap(current).size : 0;
  $("angleSummary").hidden = !n;
  $("angleSummary").firstElementChild.textContent = `Đã đặt góc cho ${n} chi tiết`;
}
$("clearAngles").onclick = () => {
  ruleMap(current).clear();
  current.spin.clear();
  renderOptions();
  renderContent();
};

document.ondragover = e => {
  if (!e.dataTransfer.types.includes("Files")) return;
  e.preventDefault();
  if (!editor) document.body.classList.add("dragging");
};
document.ondragleave = e => { if (!e.relatedTarget) document.body.classList.remove("dragging"); };
document.ondrop = e => {
  e.preventDefault();
  document.body.classList.remove("dragging");
  if (!editor) openFiles(e.dataTransfer.files);
};

// Say what is wrong next to the button instead of in a browser bubble.
const fieldRules = {
  max_layers: "Số lớp tối đa phải là số nguyên từ 1 trở lên.",
  max_sets: "Số bộ tối đa phải là số nguyên từ 1 trở lên.",
  max_length_mm: "Chiều dài bàn cắt phải là số lớn hơn 0."
};
function checkFields() {
  for (const id of ["seconds", ...limitKeys]) {
    const input = $(id);
    if (input.checkValidity()) continue;
    input.setAttribute("aria-invalid", "true");
    input.focus();
    throw Error(fieldRules[id] || `Thời gian phải là số nguyên từ 1 đến ${fmt(info.max_seconds)} giây.`);
  }
}
function readOptions() {
  checkFields();
  const limits = {};
  for (const key of limitKeys) {
    const input = $(key);
    if (!input.value) continue;
    if (!(input.valueAsNumber > 0)) throw Error("Giới hạn nhập tay phải lớn hơn 0.");
    limits[key] = input.valueAsNumber;
  }
  const options = {
    task: task(), rotation: $("rotation").value, limits, device: $("device").value,
    seconds: $("seconds").valueAsNumber
  };
  if (options.task === "order" && options.rotation !== "any" && info.large_sets && $("deep").checked) options.large_sets = true;
  if (options.task === "marker" && $("manualMix").checked) {
    const mix = Object.fromEntries(sizes.map(s => [s, $("mix" + s).valueAsNumber || 0]));
    if (!count(mix)) throw Error("Nhập ít nhất một bộ trên sơ đồ.");
    if (count(mix) > limits.max_sets) throw Error("Tổng số bộ vượt giới hạn trên một sơ đồ.");
    options.mix = mix;
  }
  return options;
}

function renderOptions() {
  const marker = task() === "marker";
  const selected = selectedFiles();
  const busy = selected.filter(active);
  const manual = marker && $("manualMix").checked;
  $("mixOptions").hidden = !marker;
  $("deepField").hidden = marker || !info.large_sets || $("rotation").value === "any";
  $("deepField").classList.toggle("idle", !($("seconds").valueAsNumber >= 32));
  for (const button of $("presets").children) {
    button.setAttribute("aria-pressed", button.dataset.seconds === $("seconds").value);
    button.disabled = +button.dataset.seconds > info.max_seconds;
  }
  renderAngleSummary();
  message("timeHint", $("seconds").valueAsNumber < 8 ? "Dưới 8 giây chỉ kịp tìm phương án nhanh, hiệu suất thấp." : "");
  $("mix").hidden = !manual;
  for (const input of $("mix").querySelectorAll("input")) {
    input.disabled = !manual || !current?.input.pieces.some(p => p.size === input.id.slice(3));
  }
  const suggested = marker && !manual && matchesResult(current) ? getCandidate(current).score.markers[0].mix : null;
  $("mixSuggest").hidden = !suggested;
  if (suggested) $("mixSuggested").innerHTML = sizes.map(s =>
    `<div style="--tint:${tints[s]}" class="${suggested[s] ? "" : "absent"}">${chip(s)}<strong>${fmt(suggested[s] || 0)}</strong></div>`).join("");
  $("mixHelp").textContent = suggested ? "Số bộ máy đã gợi ý cho sơ đồ này:" : manual ? "Mỗi ô là số bộ của cỡ tương ứng trên một lớp." : "Máy sẽ gợi ý số bộ từng cỡ và giác một lớp.";
  $("run").disabled = !selected.length;
  $("run").hidden = !!busy.length;
  $("runLabel").textContent = marker ? "Giác sơ đồ" : selected.length > 1 ? `Tính ${selected.length} đơn` : "Lập kế hoạch";
  $("stop").hidden = !busy.length;
  $("stop").disabled = busy.every(f => f.job.stopping);
  message("optionError", marker && selected.length > 1 ? "Chọn một tệp để giác một sơ đồ." : "");
  if (marker && selected.length > 1) $("run").disabled = true;
  showRecommendations();
  renderProgress();
}
function matchesResult(f) {
  if (!f?.plan) return false;
  const { task: mode, rotation, limits, mix } = f.config;
  if (mode !== task() || rotation !== $("rotation").value) return false;
  if (rulesText(f.config.angles) !== rulesText(angleRules(f))) return false;
  if (mode === "marker" && Boolean(mix) !== $("manualMix").checked) return false;
  if (mix && sizes.some(s => ($("mix" + s).valueAsNumber || 0) !== mix[s])) return false;
  return limitKeys.every(key => ($(key).value ? $(key).valueAsNumber : undefined) === limits[key]);
}
function showRecommendations() {
  const f = current;
  const same = matchesResult(f);
  message("pending", f?.plan && !same && !f.previous ?
    "Tính lại để áp dụng thiết lập mới. Tệp xuất vẫn theo phương án đang xem." : "");
  let suggested = false;
  for (const key of limitKeys) {
    const applicable = same && f.config.limits[key] == null;
    $(key).placeholder = applicable ? String((getCandidate(f).limits || f.plan.limits)[key]) : "Tự động";
    suggested ||= applicable && !$(key).value;
  }
  $("limitNote").textContent = suggested ? "Ô trống hiển thị mức đề xuất." : "Để trống từng ô để nhận đề xuất.";
}
$("options").onchange = renderOptions;
$("options").oninput = e => {
  e.target.removeAttribute("aria-invalid");
  // Clear the message while typing. Clearing it on blur would move the button mid-click.
  message("optionError");
  if (limitKeys.includes(e.target.id) || e.target.id.startsWith("mix")) showRecommendations();
  if (e.target.id === "seconds") renderOptions();
};
$("presets").onclick = e => {
  if (!e.target.dataset.seconds) return;
  $("seconds").value = e.target.dataset.seconds;
  renderOptions();
};
$("useSuggested").onclick = () => {
  const mix = getCandidate(current).score.markers[0].mix;
  $("manualMix").checked = true;
  for (const s of sizes) $("mix" + s).value = mix[s] || 0;
  renderOptions();
};
$("clearLimits").onclick = () => {
  for (const key of limitKeys) $(key).value = "";
  showRecommendations();
  message("optionError");
};
function renderProgress() {
  const busy = selectedFiles().filter(active);
  $("progress").hidden = !busy.length;
  if (!busy.length) return message("progressText");
  const running = busy.filter(f => f.job.state === "running");
  if (running.length) {
    $("progress").value = sum(running.map(f => Math.min(1, f.job.elapsed / f.job.seconds))) / running.length;
  } else $("progress").removeAttribute("value");
  const progress = busy.length === 1 ?
    busy[0].job.stopping ? "Đang dừng…" :
    !running.length ? "Đang xếp hàng…" : `Đang tối ưu · ${fmt(busy[0].job.elapsed, 1)} / ${fmt(busy[0].job.seconds)} giây` :
    `Đang tính ${running.length} đơn · Chờ ${busy.length - running.length} đơn`;
  message("progressText", progress);
}

function newJob(seconds) {
  return { state: "queued", elapsed: 0, seconds, start: clock(), version: 0, id: null, stopping: false };
}

async function cancel(job) {
  job.stopping = true;
  if (job.id) {
    try { await api("cancel", { id: job.id }); }
    catch (e) { job.stopping = false; message(editor ? "editError" : "optionError", e.message); }
  }
}

// The solver publishes only independently verified checkpoints. Read the
// relatively large coordinate arrays on version changes, not on every tick.
async function runJob(job, request, checkpoint, tick) {
  if (job.stopping) return "stopped";
  const { id } = await api("plan", request);
  job.id = id;
  if (job.stopping) await cancel(job);
  const query = "?id=" + encodeURIComponent(id);
  let retries = 0;
  while (true) {
    let status, plan;
    try {
      status = await api("job" + query);
      if (status.version > job.version) plan = await api("result" + query);
      retries = 0;
    } catch (e) {
      if (++retries > 3) throw e;
      await delay(400 * retries);
      continue;
    }
    job.state = status.state;
    job.elapsed = status.elapsed_s;
    if (plan) {
      if (!plan.candidates?.[plan.best]?.score.valid || plan.candidates.some(c => !c.score.valid))
        throw Error("Không thể hiển thị phương án chưa được kiểm tra.");
      job.version = status.version;
      job.first ??= clock() - job.start;
      checkpoint(plan);
    }
    tick();
    if (job.state === "failed") throw Error(status.error || "Máy chủ không tìm được phương án.");
    if (job.state === "stopped" || job.state === "done") {
      if (!job.version && job.state === "done") throw Error("Chưa có phương án hợp lệ.");
      return job.state;
    }
    await delay(job.version ? 400 : 175);
  }
}

async function solveFile(f, options, batchEntry) {
  const job = f.job;
  try {
    const rules = angleRules(f);
    const config = rules.length ? { ...options, angles: rules } : options;
    f.state = await runJob(job, { input: f.input, ...config }, plan => {
      if (!job.traced) { job.traced = true; f.trace = []; f.traceSpan = job.seconds; }
      f.trace.push({ t: clock() - job.start, u: plan.candidates[plan.best].score.utilization_pct });
      f.plan = plan;
      f.previous = false;
      f.config = config;
      f.first = job.first;
      f.elapsed = clock() - job.start;
      f.custom = null;
      f.choice = plan.candidates[job.picked] ? job.picked : plan.best;
      f.marker = Math.min(f.marker, getCandidate(f).score.markers.length - 1);
      batchEntry.score = plan.candidates[plan.best].score;
      batchEntry.result = plan.candidates[plan.best].result;
      batchEntry.elapsed = f.elapsed;
      if (f === current) renderContent();
      renderFiles();
    }, () => {
      if (f === current) { renderState(); renderLive(); }
      renderProgress();
      renderBatch();
    });
  } catch (e) {
    f.error = e.message;
    f.state = "failed";
  } finally {
    if (job.version) f.elapsed = clock() - job.start;
    f.previous = !job.version && !!f.plan;
    f.job = null;
    if (job.version) {
      f.traceSpan = f.elapsed;
      toast(`${label(f.name)}: ${pct(f.plan.candidates[f.plan.best].score.utilization_pct)}, ${meters(f.plan.candidates[f.plan.best].score.length_mm)} vải`);
    }
    batchEntry.state = f.state;
    if (job.version) batchEntry.elapsed = f.elapsed;
    batchEntry.error = f.error;
    renderFiles();
    renderOptions();
    if (f === current) {
      renderContent();
      if (job.version && f.view === "result") mainView.play();
    } else renderBatch();
  }
}

$("options").onsubmit = async e => {
  e.preventDefault();
  const selected = selectedFiles();
  if (!selected.length || selected.some(active)) return;
  let options;
  try { options = readOptions(); } catch (err) {
    message("optionError", err.message);
    $("options").querySelector("[aria-invalid]")?.scrollIntoView({ block: "center" });
    return;
  }
  if (options.task === "marker" && (selected.length !== 1 || selected[0] !== current)) {
    return message("optionError", "Mở đúng tệp cần giác bằng cách bấm vào tên tệp.");
  }
  if (!selected.includes(current)) chooseFile(selected[0], false);
  const batch = selected.map(f => ({ name: f.name, state: "queued" }));
  for (const f of selected) {
    f.job = newJob(options.seconds);
    f.state = "queued";
    f.error = "";
    f.previous = !!f.plan;
    f.batch = batch;
    f.view = "result";
  }
  renderFiles();
  renderOptions();
  renderContent();
  $("main").scrollTo?.({ top: 0, behavior: "smooth" });
  if (matchMedia("(max-width: 820px)").matches) $("work").scrollIntoView({ block: "start", behavior: "smooth" });
  // Keep back pressure local. The server has an independent queue for other users.
  let next = 0;
  async function worker() {
    while (next < selected.length) {
      const i = next++;
      await solveFile(selected[i], options, batch[i]);
    }
  }
  await Promise.all(Array.from({ length: Math.min(info.max_parallel || 1, selected.length) }, worker));
};

$("stop").onclick = async () => {
  const stopped = selectedFiles().filter(active).map(f => cancel(f.job));
  renderOptions();
  await Promise.all(stopped);
  renderOptions();
};

$("stopCurrent").onclick = async () => {
  if (!active(current)) return;
  await cancel(current.job);
  renderOptions();
};
function batchTable(list) {
  const rows = list.map(entry => {
    const s = entry.score, failed = !s && ["failed", "stopped"].includes(entry.state);
    return `<tr><td>${esc(label(entry.name))}</td><td class="${s ? "pass" : failed ? "fail" : ""}">${s ? "Đạt" : failed ? "Không đạt" : "Đang tính"}</td>
      <td>${s ? pct(s.utilization_pct) : "–"}</td><td>${s ? fmt(s.length_mm / 1000, 3) : "–"}</td>
      <td>${s ? fmt(s.waste_m, 3) : "–"}</td><td>${entry.elapsed ? fmt(entry.elapsed / 60, 3) : "–"}</td></tr>`;
  });
  return `<div class="table-scroll batch-table"><table><thead><tr><th>Đơn</th><th>Kết quả</th><th>Hiệu suất</th><th>Tổng vải (m)</th>
    <th>Vải thừa (m)</th><th>Thời gian (phút)</th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}
function renderBatch() {
  const list = current?.batch;
  if (!list || list.length < 2) { $("batch").hidden = true; return; }
  const valid = list.filter(entry => entry.score?.valid);
  const failed = list.filter(entry => !entry.score && ["failed", "stopped"].includes(entry.state));
  const remaining = list.filter(entry => !["done", "failed", "stopped"].includes(entry.state));
  const utilization = 100 * sum(valid.map(v => v.score.area_mm2)) / sum(valid.map(v => v.score.fabric_mm2));
  $("batch").hidden = false;
  const html = `<strong>Đợt tính ${list.length} đơn</strong><span>${valid.length} hợp lệ</span>
    <span>${failed.length} chưa đạt</span>${remaining.length ? `<span>${remaining.length} chưa xong</span>` : ""}
    ${valid.length ? `<span>Hiệu suất gộp <strong>${pct(utilization)}</strong></span>
    <span>Tổng vải ${meters(sum(valid.map(v => v.score.length_mm)))}</span>
    <span>Tổng thời gian ${fmt(sum(valid.map(v => v.elapsed || 0)) / 60, 2)} phút</span>
    <div class="spacer"></div><button class="compact" id="batchDetail" aria-expanded="${!!list.open}">${icon("table")}${list.open ? "Ẩn bảng" : "Từng đơn"}</button>
    <button class="compact" id="archive">${icon("download")}Tải ${valid.length} đơn (.zip)</button>${list.open ? batchTable(list) : ""}` : ""}`;
  if ($("batch").lastRender !== html) {
    $("batch").innerHTML = html;
    $("batch").lastRender = html;
  }
}

function bounds(points) {
  let x = Infinity, y = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [px, py] of points) {
    x = Math.min(x, px); y = Math.min(y, py);
    x1 = Math.max(x1, px); y1 = Math.max(y1, py);
  }
  return { x, y, w: x1 - x, h: y1 - y };
}
const polygon = points => points.map(v => v.join(",")).join(" ");
function preview() {
  const f = current;
  const available = sizes.filter(s => f.input.pieces.some(p => p.size === s));
  const size = f.previewSize;
  const mode = ruleMode(), rules = ruleMap(f);
  const list = f.input.pieces.filter(p => p.size === size);
  $("pieceMenu").matches(":popover-open") && $("pieceMenu").hidePopover();
  $("previewSizes").innerHTML = available.map(s =>
    `<label><input type="radio" name="previewSize" value="${s}" ${s === size ? "checked" : ""}><span>${s}</span></label>`).join("");
  $("pieces").innerHTML = list.map((piece, i) => {
    const { x, y, w, h } = bounds(piece.vertices);
    const name = esc(piece.id);
    return `<figure data-piece="${i}">
      <button type="button" class="shape" aria-haspopup="true" aria-label="Xoay ${name}, ${fmt(w, 2)} × ${fmt(h, 2)} mm" data-tip="${fmt(w, 1)} × ${fmt(h, 1)} mm, bấm để xoay">
        <svg viewBox="${x} ${y} ${w || 1} ${h || 1}" aria-hidden="true">
        <polygon transform="translate(0 ${2*y+h}) scale(1 -1)" points="${polygon(piece.vertices)}"
          fill="${tints[size]}" fill-opacity=".85" stroke="currentColor" stroke-opacity=".8" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
        </svg></button>
      <figcaption><span>${name}</span><small>× ${piece.quantity}</small></figcaption>
      ${mode === "free" ? `<div class="angle-pick" role="group" aria-label="Góc của ${name} cỡ ${size}">
        ${[["", "Tự động"], ["0", "0°"], ["180", "180°"]].map(([v, text]) => `<button type="button" data-angle="${v}">${text}</button>`).join("")}</div>` :
        mode === "any" ? `<div class="angle-pick any"><button type="button" data-angle="">Tự động</button><button type="button" data-open></button></div>` : ""}
    </figure>`;
  }).join("");
  for (const figure of $("pieces").children) showPieceAngle(figure, false);
  $("angleHelp").textContent = mode === "free" ? "Bấm vào hình để xoay. Góc áp dụng cho mọi bộ của cỡ này." :
    mode === "any" ? "Bấm vào hình để đặt góc bất kỳ. Các chi tiết còn lại để máy tự chọn góc." :
    $("rotation").value === "any" ? "Máy tự chọn góc cho từng chi tiết." :
    $("rotation").value === "set" ? "Mỗi bộ một chiều: máy chọn 0° hoặc 180° cho cả bộ." : "Tất cả một chiều: mọi chi tiết giữ góc 0°.";
  $("pieceCaption").textContent = `Một bộ cỡ ${size} có ${list.length} loại rập, ${sum(list.map(p => p.quantity))} chi tiết. Từng hình được phóng vừa ô xem trước.`;
}
const pieceOf = figure => current.input.pieces.filter(p => p.size === current.previewSize)[+figure.dataset.piece];

// Turn the drawing to its rule. "spin" remembers the way round, so left and right
// both look like what they say, and the shape is scaled to stay inside its cell.
function showPieceAngle(figure, animate = true) {
  const piece = pieceOf(figure), key = angleKey(piece.size, piece.id), angle = ruleMap(current).get(key);
  let spin = current.spin.get(key) ?? 0;
  if (Math.abs(halfTurns(-spin - (angle ?? 0))) > 1e-6) spin = spin + halfTurns(-(angle ?? 0) - spin);
  current.spin.set(key, spin);
  const svg = figure.querySelector("svg"), { w, h } = bounds(piece.vertices), a = spin * Math.PI / 180;
  const W = svg.clientWidth || 160, H = svg.clientHeight || 100;
  const tw = Math.abs(w * Math.cos(a)) + Math.abs(h * Math.sin(a)), th = Math.abs(w * Math.sin(a)) + Math.abs(h * Math.cos(a));
  svg.style.transition = animate ? "" : "none";
  svg.style.transform = `rotate(${spin}deg) scale(${Math.min(W / tw, H / th) / Math.min(W / w, H / h)})`;
  figure.classList.toggle("ruled", angle !== undefined);
  for (const button of figure.querySelectorAll("[data-angle]")) button.setAttribute("aria-pressed", button.dataset.angle === String(angle ?? ""));
  const own = figure.querySelector("[data-open]");
  if (own) {
    own.textContent = angle === undefined ? "Đặt góc" : degrees(angle);
    own.setAttribute("aria-pressed", angle !== undefined);
  }
}
function setPieceAngle(figure, angle, spin) {
  const piece = pieceOf(figure), key = angleKey(piece.size, piece.id), rules = ruleMap(current);
  if (angle === null) rules.delete(key);
  else rules.set(key, ((angle % 360) + 360) % 360);
  if (spin !== undefined) current.spin.set(key, spin);
  showPieceAngle(figure);
  if ($("pieceMenu").figure === figure) fillPieceMenu();
  renderOptions();
}

/* The menu of one piece: turn left, turn right, back to automatic. */
function fillPieceMenu() {
  const menu = $("pieceMenu"), piece = pieceOf(menu.figure), mode = ruleMode();
  const angle = ruleMap(current).get(angleKey(piece.size, piece.id));
  menu.querySelector("strong").textContent = `${piece.id} · cỡ ${piece.size}`;
  $("menuTurn").hidden = !mode;
  $("menuLocked").hidden = !!mode;
  if (!mode) {
    $("menuLocked").firstElementChild.textContent = $("rotation").value === "any" ? "Máy tự chọn góc cho chi tiết này." :
      $("rotation").value === "set" ? "Chế độ Mỗi bộ một chiều tự chọn chiều cho cả bộ." : "Chế độ Tất cả một chiều giữ mọi chi tiết ở 0°.";
    return;
  }
  const step = mode === "free" ? 180 : 90;
  for (const button of menu.querySelectorAll("[data-turn]")) button.querySelector("small").textContent = `${step}°`;
  $("menuDegreesField").hidden = mode === "free";
  $("menuDegrees").value = angle === undefined ? "" : +angle.toFixed(2);
  $("menuAuto").disabled = angle === undefined;
  menu.querySelector(".menu-state").textContent = angle === undefined ? "Tự động" : `Giữ ${degrees(angle)}`;
}
function openPieceMenu(figure) {
  const menu = $("pieceMenu");
  if (menu.matches(":popover-open")) menu.hidePopover();
  if (menu.figure === figure && performance.now() - (menu.closedAt ?? -Infinity) < 180) return;
  menu.figure = figure;
  fillPieceMenu();
  menu.showPopover();
  const at = figure.querySelector(".shape").getBoundingClientRect(), { width, height } = menu.getBoundingClientRect();
  const below = at.bottom + height + 14 < innerHeight;
  menu.style.left = `${Math.max(8, Math.min(innerWidth - width - 8, at.left + at.width / 2 - width / 2))}px`;
  menu.style.top = `${below ? at.bottom + 6 : Math.max(8, at.top - height - 6)}px`;
  figure.classList.add("open");
}
function turnPiece(direction) {
  const { figure } = $("pieceMenu"), piece = pieceOf(figure), key = angleKey(piece.size, piece.id);
  const spin = (current.spin.get(key) ?? 0) + direction * (ruleMode() === "free" ? 180 : 90);
  setPieceAngle(figure, -spin, spin);
}
$("pieceMenu").addEventListener("toggle", e => {
  if (e.newState !== "closed") return;
  e.target.closedAt = performance.now();
  for (const figure of $("pieces").querySelectorAll(".open")) figure.classList.remove("open");
});
$("pieceMenu").addEventListener("click", e => {
  const turn = e.target.closest("[data-turn]");
  if (turn) turnPiece(+turn.dataset.turn);
});
$("pieceMenu").addEventListener("keydown", e => {
  if (e.target.matches("input") || !ruleMode()) return;
  const direction = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (direction) { e.preventDefault(); turnPiece(direction); }
});
$("menuAuto").onclick = () => setPieceAngle($("pieceMenu").figure, null);
$("menuDegrees").onchange = e => {
  const value = e.target.valueAsNumber;
  setPieceAngle($("pieceMenu").figure, Number.isFinite(value) ? value : null);
};
$("menuFree").onclick = () => {
  const { piece } = $("pieceMenu").figure.dataset;
  $("rotation").value = "free";
  $("rotation").dispatchEvent(new Event("change", { bubbles: true }));
  openPieceMenu($("pieces").children[+piece]);
};
$("main").addEventListener("scroll", () => $("pieceMenu").matches(":popover-open") && $("pieceMenu").hidePopover());
$("previewSizes").onchange = e => { current.previewSize = e.target.value; preview(); };
$("pieces").onclick = e => {
  const figure = e.target.closest("figure"), button = e.target.closest("[data-angle]");
  if (!figure) return;
  if (button) setPieceAngle(figure, button.dataset.angle === "" ? null : +button.dataset.angle);
  else if (e.target.closest(".shape, [data-open]")) openPieceMenu(figure);
};

// Search history of the current file: every checkpoint is a verified plan.
function renderLive() {
  const f = current, job = f?.job, node = $("live");
  const trace = job && !job.traced ? [] : f?.trace || [];
  node.hidden = !job && !trace.length;
  if (node.hidden) return;
  const span = job ? job.seconds : f.traceSpan;
  const elapsed = job ? job.elapsed : f.elapsed;
  const done = job ? Math.min(1, elapsed / span) : 1;
  node.classList.toggle("busy", !!job);
  node.classList.toggle("done", !job);
  if (!$("liveRing").firstChild) $("liveRing").innerHTML = `<svg viewBox="0 0 56 56">
    <circle cx="28" cy="28" r="24"/><circle class="arc" cx="28" cy="28" r="24" transform="rotate(-90 28 28)" stroke-dasharray="150.8"/>
    <g class="bars">${[[14,9],[20,16],[26.5,26],[33,16],[39,9]].map(([x,h]) => `<rect x="${x}" y="${28-h/2}" width="3" height="${h}" rx="1"/>`).join("")}</g></svg>`;
  $("liveRing").querySelector(".arc").style.strokeDashoffset = 150.8 * (1 - done);
  const improved = Math.max(0, trace.length - 1);
  $("liveTitle").textContent = !job ? `${f.state === "stopped" ? "Đã dừng sau" : "Tối ưu xong sau"} ${fmt(elapsed, 1)} giây` :
    job.stopping ? "Đang dừng" : job.state === "queued" ? "Đang chờ đến lượt" :
    trace.length ? `Đang tối ưu, còn ${fmt(Math.max(0, Math.ceil(span - elapsed)))} giây` : "Đang tìm phương án đầu tiên";
  $("liveNote").textContent = trace.length ? `Có phương án đầu tiên sau ${fmt(trace[0].t, 2)} giây, cải thiện ${improved} lần` :
    "Phương án chỉ hiện ra khi đã qua kiểm tra";
  const best = trace.at(-1)?.u, text = best == null ? "–" : pct(best);
  if ($("liveBest").textContent !== text) {
    $("liveBest").textContent = text;
    $("liveBest").classList.remove("bump");
    void $("liveBest").offsetWidth;
    $("liveBest").classList.add("bump");
  }
  $("liveGain").textContent = improved ? `+${fmt(best - trace[0].u, 2)} điểm` : "";
  const key = `${f.key}|${trace.length}|${Math.round(done * 200)}|${!!job}`;
  if ($("liveChart").dataset.key === key) return;
  $("liveChart").dataset.key = key;
  if (!trace.length) { $("liveChart").replaceChildren(); return; }
  const values = trace.map(p => p.u), hi = Math.max(...values), lo = Math.min(...values);
  const room = Math.max(.4, (hi - lo) * .16), top = hi + room, bottom = lo - room;
  const X = t => 100 * Math.min(1, t / span), Y = u => 100 * (top - u) / (top - bottom);
  let d = `M${X(trace[0].t)} ${Y(trace[0].u)}`;
  for (const p of trace.slice(1)) d += `H${X(p.t)}V${Y(p.u)}`;
  const end = Math.max(X(trace.at(-1).t), 100 * done);
  d += `H${end}`;
  $("liveChart").innerHTML = `${hi - lo > .05 ? `<span class="hi">${pct(hi)}</span><span class="lo">${pct(lo)}</span>` : `<span class="hi">${pct(hi)}</span>`}
    <div class="plot"><svg viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label="Hiệu suất tốt nhất theo thời gian, từ ${pct(lo)} đến ${pct(hi)}">
      <path class="base" d="M0 100H100"/><path class="area" d="${d}V100H${X(trace[0].t)}Z"/><path class="line" d="${d}"/></svg>
      <span class="dot" style="left:${end}%;top:${Y(best)}%"></span></div>`;
}

function renderState() {
  const f = current;
  const status = $("state");
  $("stopCurrent").hidden = !active(f);
  if (f.job) {
    status.className = "status warn";
    status.textContent = f.job.stopping ? "Đang dừng" : f.job.state === "queued" ? "Đang chờ" :
      f.job.version ? "Hợp lệ · Đang tối ưu" : "Đang tính";
  } else if (f.error) {
    status.className = "status bad";
    status.textContent = "Lỗi khi tính";
  } else if (f.state === "stopped") {
    status.className = "status";
    status.textContent = f.plan && !f.previous ? "Đã dừng · Hợp lệ" : "Đã dừng";
  } else if (f.plan) {
    status.className = "status good";
    status.textContent = f.config.task === "order" ? "Đúng đơn" : "Đủ bộ";
  } else {
    status.className = "status";
    status.textContent = "Sẵn sàng";
  }
}

function renderSubtitle() {
  const f = current;
  const title = [f.sample ? "Đơn mẫu" : "Đơn hàng", `${fmt(count(f.input.order))} sản phẩm`, `Khổ ${mmText(f.input.W)} mm cố định`];
  if (f.config) title.push(f.config.task === "order" ? "Toàn đơn" : "Một sơ đồ", rotationLabels[f.plan ? rotationOf(f) : f.config.rotation]);
  $("subtitle").textContent = title.join("  ·  ");
  $("outside").hidden = !isAny(f);
}
function renderContent() {
  const f = current;
  $("filename").textContent = label(f.name);
  renderSubtitle();
  renderState();
  renderBatch();
  message("jobError", f.error);
  const warnings = [...(f.plan?.warnings || [])];
  if (f.previous) warnings.unshift("Đang hiển thị phương án hợp lệ của lần tính trước.");
  message("warnings", warnings.join("\n"));
  $("exports").hidden = !f.plan;
  const best = f.plan?.candidates[f.plan.best].score.utilization_pct;
  document.title = f.job ? `Đang tính · ${label(f.name)}` : best ? `${pct(best)} · ${label(f.name)}` : `${label(f.name)} · Resonance`;
  renderLive();
  if (f.plan) renderPlan();
  showView(f.plan ? f.view : "pieces");
}
const views = { result: ["tabResult", "result"], indicators: ["tabIndicators", "indicators"], compare: ["tabCompare", "compare"], pieces: ["tabPieces", "preview"] };
function showView(name) {
  const f = current;
  $("viewTabs").hidden = !f.plan;
  for (const [key, [tab, panel]] of Object.entries(views)) {
    $(tab).setAttribute("aria-selected", key === name);
    $(tab).tabIndex = key === name ? 0 : -1;
    $(panel).hidden = key !== name;
  }
  if (name === "pieces") preview();
  if (name === "compare") renderCompare();
  if (name === "indicators") renderIndicators();
  if (name === "result") mainView.ruler();
}
$("viewTabs").onclick = e => {
  const tab = e.target.closest("[role=tab]");
  if (!tab) return;
  current.view = Object.keys(views).find(key => views[key][0] === tab.id);
  showView(current.view);
};
$("viewTabs").onkeydown = e => {
  const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
  if (!step) return;
  const keys = Object.keys(views);
  current.view = keys[(keys.indexOf(current.view) + step + keys.length) % keys.length];
  showView(current.view);
  $(views[current.view][0]).focus();
};

function choiceLabel(f, index) {
  return index === -1 ? "Chỉnh tay" + (f.custom?.rotation === "any" && f.config.rotation !== "any" ? " (ngoài đề)" : "") : f.config.task === "marker" && f.plan.candidates.length === 1 ?
    "Sơ đồ đơn" : `Phương án ${index + 1}`;
}
function renderChoices(f) {
  const options = f.plan.candidates.map((c, i) => [c, i]);
  if (f.custom) options.push([f.custom, -1]);
  // A plan outside the brief never counts as the best of plans within it.
  const comparable = f.custom && (f.custom.rotation || f.config.rotation) === f.config.rotation;
  const best = comparable && f.custom.score.utilization_pct > f.plan.candidates[f.plan.best].score.utilization_pct ? -1 : f.plan.best;
  const top = index => index === best;
  const lead = (best === -1 ? f.custom : f.plan.candidates[best]).score;
  $("choices").hidden = options.length < 2;
  $("choices").innerHTML = options.map(([c, index]) =>
    `<button class="choice${top(index) ? " top" : ""}" data-choice="${index}" aria-pressed="${f.choice === index}">
      <span class="row">${choiceLabel(f, index)}
        ${top(index) ? `<span class="best">${icon("check")}Cao nhất</span>` :
          `<small class="delta">${fmt(c.score.utilization_pct - lead.utilization_pct, 2)} điểm</small>`}
      </span>
      <span class="row"><strong>${pct(c.score.utilization_pct)}</strong><small>${meters(c.score.length_mm)}</small></span>
      <span class="meter"><i style="width:${c.score.utilization_pct}%"></i></span>
    </button>`).join("");
}
$("choices").onclick = e => {
  const button = e.target.closest("[data-choice]");
  if (!button) return;
  current.choice = Number(button.dataset.choice);
  if (active(current)) current.job.picked = current.choice;
  current.marker = 0;
  renderPlan();
};

function metrics(f, candidate) {
  const s = candidate.score;
  const elapsed = candidate.elapsed ?? f.elapsed;
  const ring = 194.8;
  return `<div class="metric main">
      <svg class="gauge" viewBox="0 0 72 72" aria-hidden="true"><circle cx="36" cy="36" r="31"/>
        <circle class="arc" cx="36" cy="36" r="31" transform="rotate(-90 36 36)" stroke-dasharray="${ring}" stroke-dashoffset="${ring * (1 - (metrics.last ?? 0) / 100)}"/></svg>
      <span>Hiệu suất sử dụng vải</span><strong data-count="${s.utilization_pct}">${fmt(s.utilization_pct, 3)} <small>%</small></strong></div>` + [
    ["fabric", "Tổng vải", fmt(s.length_mm / 1000, 3), "m"],
    ["ruler", "Định mức", fmt(s.average_m, 4), "m/sp"],
    ["waste", "Vải thừa", fmt(s.waste_m, 3), "m"],
    ["layers", "Sơ đồ", fmt(s.marker_count), "sơ đồ"],
    ["table", "Bàn trải", fmt(s.spread_count), "bàn"],
    ["clock", "Xử lý", fmt(elapsed / 60, 3), "phút"]
  ].map(([glyph, name, value, unit]) =>
    `<div class="metric"><span>${icon(glyph)}${name}</span><strong>${value} <small>${unit}</small></strong></div>`
  ).join("");
}
// Count the headline from the previous plan to this one so the change is visible.
function animateMetrics(score) {
  const from = metrics.last ?? 0, to = score.utilization_pct;
  metrics.last = to;
  const arc = $("metrics").querySelector(".arc"), node = $("metrics").querySelector("[data-count]").firstChild;
  requestAnimationFrame(() => { arc.style.strokeDashoffset = 194.8 * (1 - to / 100); });
  if (calm() || Math.abs(from - to) < .0005) return;
  const start = performance.now();
  (function step(now) {
    const k = Math.min(1, (now - start) / 650), eased = 1 - (1 - k) ** 3;
    if (!node.isConnected) return;
    node.textContent = fmt(from + (to - from) * eased, 3) + " ";
    if (k < 1) requestAnimationFrame(step);
  })(start);
}

// What the independent checker measured on this result, in the order of the brief.
function checkItems(input, result, score, { rotation, limits, manual, marker }) {
  const sets = sum(score.markers.map(m => count(m.mix)));
  const most = f => Math.max(...score.markers.map(f));
  const bound = (key, unit) => limits?.[key] == null ? "" : `, giới hạn ${fmt(limits[key], Number.isInteger(limits[key]) ? 0 : 2)}${unit}`;
  const wanted = count(input.order);
  return [
    ["Vị trí", `${fmt(result.placements.length)} chi tiết nằm trọn trong vải, không chồng nhau`],
    ["Hình dạng", "Giữ nguyên kích thước và thứ tự đỉnh, không lật"],
    rotation === "any" ? ["Chiều hướng", "Góc bất kỳ, không lật. Ngoài đề Chung kết"] : ["Chiều hướng", `Chỉ 0° hoặc 180°, đúng chế độ ${rotationLabels[rotation].split(" · ")[0].toLowerCase()}`],
    ["Đủ bộ", `${fmt(sets)}/${fmt(sets)} bộ trên ${fmt(score.marker_count)} sơ đồ có đủ chi tiết`],
    marker ? ["Đúng phối cỡ", sizes.filter(s => score.produced[s]).map(s => `${s} ${fmt(score.produced[s])}`).join(", ")] :
      ["Đúng đơn hàng", `${fmt(score.products)}/${fmt(wanted)} sản phẩm, đúng từng cỡ`],
    ["Giới hạn", `Nhiều nhất ${fmt(most(m => Math.max(...m.spreads)))} lớp${bound("max_layers", "")}; ${fmt(most(m => count(m.mix)))} bộ${bound("max_sets", "")}; dài ${fmt(most(m => m.length_mm), 2)} mm${bound("max_length_mm", " mm")}`],
    ["Chiều dài sơ đồ", "Đo từ x = 0 đến điểm xa nhất của chi tiết"]
  ];
}
const checkList = items => items.map(([name, text]) =>
  `<li>${icon("check")}<div><strong>${name}</strong><span>${text}</span></div></li>`).join("");

// The eight indicators, numbered and explained exactly as the brief lists them.
function renderIndicators() {
  const f = current, candidate = getCandidate(f), s = candidate.score, marker = f.config.task === "marker";
  const perMarker = show => `<div class="per-marker">${s.markers.map(m => `<span><small>SĐ ${m.marker_id}</small>${show(m)}</span>`).join("")}</div>`;
  const perSize = `<strong>${fmt(s.average_m, 5)}</strong><div class="per-marker">${sizes.filter(k => s.produced[k]).map(k =>
    `<span>${chip(k)}${fmt(s.per_size_m[k], 5)}</span>`).join("")}</div>`;
  const rows = [
    ["Số lượng sơ đồ", `<strong>${fmt(s.marker_count)}</strong>`, "Sơ đồ", "Số sơ đồ khác nhau trong phương án"],
    ["Số bàn trải", `<strong>${fmt(s.spread_count)}</strong>`, "Bàn", "Số lần trải vải"],
    ["Chiều dài từng sơ đồ", perMarker(m => fmt(m.length_mm / 1000, 4)), "m", "Phần chiều dài vải mà sơ đồ chiếm"],
    ["Hiệu suất giác sơ đồ", perMarker(m => fmt(m.utilization_pct, 2)), "%", "Diện tích chi tiết ÷ (chiều dài sơ đồ × khổ vải) × 100"],
    ["Tổng lượng vải sử dụng", `<strong>${fmt(s.length_mm / 1000, 3)}</strong>`, "m", "Cộng (chiều dài sơ đồ × số lớp) của mọi sơ đồ"],
    ["Định mức bình quân và từng cỡ", perSize, "m/sản phẩm", "Bình quân: tổng vải ÷ tổng sản phẩm. Từng cỡ: chia vải mỗi sơ đồ theo diện tích chi tiết của cỡ"],
    ["Lượng vải thừa", `<strong>${fmt(s.waste_m, 3)}</strong>`, "m", "Phần vải ngoài chi tiết trên mọi lớp, quy ra mét dài"],
    ["Thời gian xử lý", `<strong>${fmt((candidate.elapsed ?? f.elapsed) / 60, 3)}</strong>`, "Phút", "Từ lúc bấm tính đến khi có kết quả"]
  ];
  $("indicatorNote").textContent = `${choiceLabel(f, f.choice)}, hiệu suất toàn đơn ${pct(s.utilization_pct)}`;
  $("indicatorTable").innerHTML = `<table class="indicator-table"><thead><tr><th>#</th><th>Chỉ tiêu</th><th>Kết quả</th><th>Đơn vị</th><th>Cách tính</th></tr></thead>
    <tbody>${rows.map(([name, value, unit, how], i) => `<tr><td>${i + 1}</td><td>${name}</td><td>${value}</td><td>${unit}</td><td>${how}</td></tr>`).join("")}</tbody></table>`;
  $("checks").innerHTML = checkList(checkItems(f.input, candidate.result, s,
    { rotation: rotationOf(f), limits: candidate.limits || f.plan.limits, marker }));
  const mixes = new Set(s.markers.map(m => sizes.map(k => m.mix[k] || 0).join("/")));
  const steps = [
    ["Phối cỡ", `${fmt(mixes.size)} tỷ lệ cỡ`],
    ["Tính kế hoạch", `${fmt(s.marker_count)} sơ đồ, ${fmt(sum(s.markers.map(m => m.layers)))} lớp, ${fmt(s.spread_count)} bàn`],
    ["Giác sơ đồ", `${fmt(candidate.result.placements.length)} chi tiết đã xếp`],
    marker ? ["Đúng phối cỡ", `${fmt(s.products)} bộ`] : ["Đúng đơn hàng", `${fmt(s.products)}/${fmt(count(f.input.order))} sản phẩm`],
    ["Chọn phương án", `Cao nhất trong ${f.plan.candidates.length}: ${pct(f.plan.candidates[f.plan.best].score.utilization_pct)}`],
    ["Báo cáo", "Bản vẽ, báo cáo, JSON"]
  ];
  $("steps").innerHTML = steps.map(([name, value]) => `<li><strong>${name}</strong><span>${value}</span></li>`).join("");
}

// Check an exported result file against the open order with the current settings.
$("verifyOpen").onclick = $("verifyAgain").onclick = () => $("verifyPick").click();
$("verifyPick").onchange = async e => {
  const file = e.target.files[0], f = current;
  e.target.value = "";
  if (!file || !f) return;
  const show = (ok, text, items = []) => {
    $("verdict").className = "verdict " + (ok === null ? "" : ok ? "pass" : "fail");
    $("verdict").textContent = text;
    $("verifyChecks").innerHTML = checkList(items);
    if (!$("verify").open) $("verify").showModal();
  };
  $("verifyNote").textContent = `${file.name} so với đơn ${label(f.name)}`;
  show(null, "Đang kiểm tra…");
  try {
    let result;
    try { result = JSON.parse(await file.text()); } catch { throw Error("Tệp JSON lỗi cú pháp."); }
    const { rotation, limits } = readOptions(), angles = angleRules(f);
    const score = await api("check", { task: "order", input: f.input, result, rotation, limits, ...(angles.length ? { angles } : {}) });
    if (!score.valid) return show(false, "Không đạt. " + score.errors.slice(0, 3).join(" "));
    show(true, `Đạt. Hiệu suất ${pct(score.utilization_pct)}, tổng vải ${meters(score.length_mm)}`,
      checkItems(f.input, result, score, { rotation, limits }));
  } catch (error) { show(false, error.message); }
};

// Every plan side by side, with the eight indicators the brief asks for.
function renderCompare() {
  const f = current;
  const plans = f.plan.candidates.map((c, i) => [c, i]);
  if (f.custom) plans.push([f.custom, -1]);
  const range = (list, digits) => {
    const lo = Math.min(...list), hi = Math.max(...list);
    return fmt(hi, digits) === fmt(lo, digits) ? fmt(lo, digits) : `${fmt(lo, digits)} – ${fmt(hi, digits)}`;
  };
  const rows = [
    ["Hiệu suất toàn đơn (%)", s => s.utilization_pct, v => fmt(v, 3), Math.max],
    ["Tổng lượng vải (m)", s => s.length_mm / 1000, v => fmt(v, 3), Math.min],
    ["Lượng vải thừa (m)", s => s.waste_m, v => fmt(v, 3), Math.min, true],
    ["Định mức bình quân (m/sp)", s => s.average_m, v => fmt(v, 5), Math.min],
    ...sizes.filter(size => f.plan.candidates[0].score.produced[size]).map(size =>
      [`Định mức cỡ ${size} (m/sp)`, s => s.per_size_m[size], v => fmt(v, 5), Math.min]),
    ["Số sơ đồ", s => s.marker_count, v => fmt(v)],
    ["Số bàn trải", s => s.spread_count, v => fmt(v)],
    ["Chiều dài sơ đồ (m)", s => range(s.markers.map(m => m.length_mm / 1000), 3), v => v],
    ["Hiệu suất sơ đồ (%)", s => range(s.markers.map(m => m.utilization_pct), 2), v => v],
    ["Số lớp trên một bàn", s => range(s.markers.flatMap(m => m.spreads), 0), v => v],
    ["Số bộ trên một sơ đồ", s => range(s.markers.map(m => count(m.mix)), 0), v => v]
  ];
  $("compareNote").textContent = "Màu vàng là giá trị tốt nhất";
  $("compareTable").innerHTML = `<table><thead><tr><th>Chỉ tiêu</th>${plans.map(([, i]) =>
    `<th><button type="button" class="link" data-choice="${i}">${choiceLabel(f, i)}${f.choice === i ? " (đang xem)" : ""}</button></th>`).join("")}</tr></thead>
    <tbody>${rows.map(([name, get, show, better, bar]) => {
      const values = plans.map(([c]) => get(c.score));
      const win = better && plans.length > 1 ? better(...values) : null;
      const most = bar ? Math.max(...values) || 1 : 1;
      return `<tr><td>${name}</td>${values.map(v => `<td class="${better && v === win ? "win" : ""}">${show(v)}
        ${bar ? `<i class="bar" style="width:${100 * v / most}%"></i>` : ""}</td>`).join("")}</tr>`;
    }).join("")}</tbody></table>`;
}
$("compareTable").onclick = e => {
  const button = e.target.closest("[data-choice]");
  if (!button) return;
  current.choice = +button.dataset.choice;
  if (active(current)) current.job.picked = current.choice;
  current.marker = 0;
  current.view = "result";
  renderPlan();
  showView("result");
};

// A long order may use hundreds of tables with the same layer count.
// Group consecutive repeats only, preserving the actual spread order.
function layersOf(spreads) {
  const groups = [];
  for (let i = 0; i < spreads.length;) {
    const n = spreads[i];
    let j = i + 1;
    while (j < spreads.length && spreads[j] === n) ++j;
    groups.push(j - i > 2 ? `${fmt(j-i)} bàn × ${fmt(n)}` : j - i === 2 ? `${fmt(n)} + ${fmt(n)}` : fmt(n));
    i = j;
  }
  return groups.join(" + ");
}

function setSquares(mix) {
  if (count(mix) > 12) return sizes.filter(s => mix[s]).map(s => `<span class="chip">${chip(s)}×${fmt(mix[s])}</span>`).join(" ");
  return sizes.flatMap(s => Array.from({ length: mix[s] || 0 }, () => `<i class="set-square" title="1 bộ ${s}" style="background:${tints[s]}"></i>`)).join("");
}
function planTable(score, markerIndex = null, order = null) {
  const cell = (m, s) => !m.mix[s] ? `<td class="zero">0</td>` : !order ? `<td><b>${fmt(m.mix[s])}</b></td>` :
    `<td><small>${fmt(m.mix[s])} × ${fmt(m.layers)} =</small> <b>${fmt(m.mix[s] * m.layers)}</b></td>`;
  const rows = score.markers.map((m, i) => {
    const selected = i === markerIndex;
    return `<tr data-marker="${i}" class="${selected ? "selected" : ""}">
      <td><button class="link" aria-pressed="${selected}">SĐ ${m.marker_id}</button></td>
      <td class="squares">${setSquares(m.mix)}</td>
      <td>${fmt(m.layers)}</td>${sizes.map(s => cell(m, s)).join("")}
      <td>${m.spreads.length}</td><td class="layers">${layersOf(m.spreads)}</td><td>${fmt(m.length_mm / 1000, 4)}</td>
      <td>${pct(m.utilization_pct)}</td><td>${fmt(m.layers * m.length_mm / 1000, 3)}</td></tr>`;
  });
  rows.push(`<tr class="total"><td>Cộng lại</td><td></td><td>${fmt(sum(score.markers.map(m => m.layers)))}</td>
    ${sizes.map(s => `<td>${fmt(score.produced[s] || 0)}</td>`).join("")}
    <td>${fmt(score.spread_count)}</td><td></td><td></td><td>${pct(score.utilization_pct)}</td><td>${fmt(score.length_mm / 1000, 3)}</td></tr>`);
  if (order) rows.push(`<tr class="ordered"><td>Đơn hàng</td><td></td><td></td>${sizes.map(s => {
    const same = (order[s] || 0) === (score.produced[s] || 0);
    return `<td>${fmt(order[s] || 0)}${same ? `<span class="ok" title="Khớp đơn hàng">${icon("check")}</span>` : ""}</td>`;
  }).join("")}<td colspan="5"></td></tr>`);
  return `<table class="plan"><thead><tr><th>Sơ đồ</th><th>Số bộ</th><th>Số lớp</th>${sizes.map(s =>
    `<th class="size-head" style="--tint:${tints[s]}">Cỡ ${s}</th>`).join("")}<th>Bàn</th>
    <th>Lớp từng bàn</th><th>Dài (m)</th><th>Hiệu suất</th><th>Vải (m)</th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

function sizeTable(f, score) {
  const full = f.config.task === "order";
  const rows = sizes.filter(s => score.produced[s]).map(s =>
    `<tr><td>${chip(s)}</td>${full ? `<td>${fmt(f.input.order[s] || 0)}</td>` : ""}
     <td>${fmt(score.produced[s])}${full && score.produced[s] === f.input.order[s] ? `<span class="ok" title="Đúng số đặt hàng">${icon("check")}</span>` : ""}</td>
     <td>${fmt(score.per_size_m[s], 5)}</td></tr>`);
  return `<table><thead><tr><th>Cỡ</th>${full ? "<th>Đặt hàng</th>" : ""}
    <th>${full ? "Cắt được" : "Số bộ"}</th><th>Định mức (m/sp)</th></tr></thead>
    <tbody>${rows.join("")}
    <tr class="total"><td>Tổng / Bình quân</td>${full ? `<td>${fmt(count(f.input.order))}</td>` : ""}
    <td>${fmt(score.products)}</td><td><strong>${fmt(score.average_m, 5)}</strong></td></tr></tbody></table>`;
}

function areaDetail(score) {
  const unit = score.area_mm2 >= 1e6 ? "m²" : "mm²";
  const area = n => fmt(unit === "m²" ? n / 1e6 : n, 3) + " " + unit;
  return `Hiệu suất trên mọi lớp · ${area(score.area_mm2)} chi tiết / ${area(score.fabric_mm2)} vải · ${pct(score.utilization_pct)}`;
}

function limitsInfo(f, candidate) {
  const limits = candidate.limits || f.plan.limits;
  const names = ["lớp/bàn", "bộ/sơ đồ", "mm bàn cắt"];
  return "<strong>Giới hạn áp dụng</strong> " + limitKeys.map((key, i) => {
    const value = limits[key], manual = f.config.limits[key] != null;
    return `<span class="limit${manual ? " manual" : ""}"><b>${fmt(value, Number.isInteger(value) ? 0 : 3)}</b> ${names[i]}
      <span class="override">${manual ? "nhập tay" : "đề xuất"}</span></span>`;
  }).join(" ");
}

function renderPlan() {
  const f = current;
  const candidate = getCandidate(f);
  const score = candidate.score;
  renderChoices(f);
  renderSubtitle();
  showRecommendations();
  $("metrics").innerHTML = metrics(f, candidate);
  animateMetrics(score);
  $("tableTitle").textContent = f.config.task === "order" ? "Kế hoạch cắt" : "Phối cỡ một lớp";
  $("first").textContent = `Có kết quả đầu tiên sau ${fmt(f.first, 2)} giây`;
  $("table").innerHTML = planTable(score, f.marker, f.config.task === "order" ? f.input.order : null);
  $("sizes").innerHTML = sizeTable(f, score);
  $("areaDetail").textContent = areaDetail(score);
  $("limits").innerHTML = limitsInfo(f, candidate);
  $("marker").replaceChildren(...score.markers.map((m, i) => new Option(`Sơ đồ ${m.marker_id}`, i)));
  renderMarkerTabs(f, candidate);
  $("edit").disabled = active(f);
  $("edit").title = active(f) ? "Dừng tối ưu để chỉnh tay" : "Di chuyển, khóa hoặc giác lại";
  showMarker(f.marker);
}

// Small drawings of every marker. Skip the shapes when there are too many to read.
function renderMarkerTabs(f, { result, score }) {
  const node = $("markerTabs"), many = score.markers.length;
  node.hidden = many < 2;
  if (node.hidden) return node.replaceChildren();
  const drawn = result.placements.length <= 2500 && many <= 16;
  const longest = Math.max(...score.markers.map(m => m.length_mm));
  node.innerHTML = score.markers.map((m, i) => {
    const shapes = !drawn ? "" : `<svg viewBox="0 0 ${longest} ${f.input.W}" preserveAspectRatio="xMinYMid meet" aria-hidden="true">
      <rect width="${m.length_mm}" height="${f.input.W}" fill="var(--canvas)"/><g transform="translate(0 ${f.input.W}) scale(1 -1)">${
      result.placements.filter(pl => pl.marker_id === m.marker_id).map(pl => `<path d="M${pl.vertices.map(v => v.map(n => Math.round(n)).join(" ")).join("L")}Z" fill="${tints[pl.size]}"/>`).join("")}</g></svg>`;
    return `<button class="marker-tab" data-marker="${i}" aria-pressed="${i === f.marker}">${shapes}
      <span><b>Sơ đồ ${m.marker_id}</b>${pct(m.utilization_pct)}</span></button>`;
  }).join("");
}
$("markerTabs").onclick = e => {
  const tab = e.target.closest("[data-marker]");
  if (tab) showMarker(+tab.dataset.marker);
};

$("marker").onchange = e => showMarker(Number(e.target.value));
$("table").onclick = e => {
  const row = e.target.closest("tr[data-marker]");
  if (row) showMarker(Number(row.dataset.marker));
};

// Copy number is the occurrence within (marker, set, size, id). Never merge
// quantity copies or infer piece identity from an id shared between sizes.
function markerParts(result, angles, markerId) {
  const seen = new Map(), parts = [];
  result.placements.forEach((pl, index) => {
    if (pl.marker_id !== markerId) return;
    const base = JSON.stringify([markerId, pl.set_id, pl.size, pl.piece_id]);
    const copy = seen.get(base) || 0;
    seen.set(base, copy + 1);
    parts.push({ pl, index, copy, key: base + "#" + copy, angle: angles[index] });
  });
  return parts;
}
const degrees = angle => `${fmt(angle, Number.isInteger(angle) ? 0 : 1)}°`;
const partLabel = p => `Bộ ${p.pl.set_id} · ${p.pl.size} · ${p.pl.piece_id} #${p.copy+1} · ${degrees(p.angle)}`;

// Choose an interior horizontal chord, including for narrow concave pieces
// whose bounding box centre lies in a notch. This only positions the glyph.
function chord(points) {
  const box = bounds(points);
  let width = 0, x, y;
  for (const k of [.5, .35, .65, .2, .8]) {
    const line = box.y + k * box.h, cuts = [];
    let [u, v] = points.at(-1);
    for (const [a, b] of points) {
      if ((b > line) !== (v > line)) cuts.push(u + (a - u) * (line - v) / (b - v));
      u = a; v = b;
    }
    cuts.sort((a, b) => a - b);
    for (let i=1; i<cuts.length; i+=2) {
      const length = cuts[i] - cuts[i-1];
      if (length > width * 1.3) {
        width = length; x = (cuts[i] + cuts[i-1]) / 2; y = line;
      }
    }
  }
  return width ? { x, y, width, h: box.h } : null;
}
function arrow(points, angle) {
  const line = chord(points);
  if (!line) return "";
  const { x, y, width, h } = line, scale = Math.min(width * .56, h * .9, 92);
  const turn = angle % 180 ? `rotate(${angle}) scale(${scale * .8})` : `scale(${angle === 180 ? -scale : scale} ${scale})`;
  return `<path transform="translate(${x} ${y}) ${turn}"
    fill="#0b1533" opacity=".72" pointer-events="none" d="M-.5 -.065H.12V-.22L.5 0 .12 .22V.065H-.5Z"/>`;
}
// Name, angle and the first vertex, so a turned piece can be read from the drawing.
function nameTag({ pl, angle }) {
  const line = chord(pl.vertices) || { x: 0, y: 0, width: 0, h: 0 };
  const text = `${pl.piece_id} ${degrees(angle)}`, [vx, vy] = pl.vertices[0];
  const size = Math.min(line.h * .3, line.width / Math.max(3, text.length) * 1.4, 70);
  return `<text class="part-name" font-size="${size}" transform="translate(${line.x} ${line.y - size * 1.1}) scale(1 -1)">${esc(text)}</text><circle class="first-vertex" cx="${vx}" cy="${vy}" r="7"/>`;
}
function missingPiece({ pl, index }) {
  const box = bounds(pl.vertices), size = Math.min(70, Math.max(16, Math.min(box.h * .42, box.w * .24)));
  return `<g class="part missing" data-part="${index}" data-set="${pl.set_id}"><title>Thiếu ${esc(pl.piece_id)}</title>
    <polygon points="${polygon(pl.vertices)}" vector-effect="non-scaling-stroke"/>
    <text font-size="${size}" transform="translate(${box.x + box.w/2} ${box.y + box.h/2}) scale(1 -1)">thiếu!</text></g>`;
}
// Centre of area. It keeps its place in the piece at any angle, so turning about
// it never makes the piece wander.
function centroid(points) {
  const [ox, oy] = points[0];
  let twice = 0, x = 0, y = 0;
  points.forEach(([ax, ay], i) => {
    const [bx, by] = points[(i + 1) % points.length];
    const cross = (ax - ox) * (by - oy) - (bx - ox) * (ay - oy);
    twice += cross;
    x += (ax + bx - 2 * ox) * cross;
    y += (ay + by - 2 * oy) * cross;
  });
  if (Math.abs(twice) > 1e-9) return { x: ox + x / (3 * twice), y: oy + y / (3 * twice) };
  const box = bounds(points);
  return { x: box.x + box.w / 2, y: box.y + box.h / 2 };
}
const halfTurns = angle => angle - 360 * Math.round(angle / 360); // to (-180, 180]
function pieceMarkup(part, names) {
    if (part.removed) return missingPiece(part);
    const { pl } = part;
    return `<g class="part${part.pinned ? " pinned" : ""}" data-part="${part.index}" data-set="${pl.set_id}">
      <title>${esc(partLabel(part))}</title>
      <polygon fill="${tints[pl.size]}" stroke="#0b1533" stroke-width=".75" stroke-linejoin="round"
        vector-effect="non-scaling-stroke" points="${polygon(pl.vertices)}"/>
      ${arrow(pl.vertices, part.angle)}${names ? nameTag(part) : ""}
    </g>`;
}
function sheet(parts, length, W, physical = false, names = false, table = 0) {
  const geometry = parts.map(part => pieceMarkup(part, names)).join("");
  const dimensions = physical ? `width="${length}mm" height="${W}mm"` : "";
  const spare = table - length > 1 ? `<g class="spare"><path d="M${length} 0H${table}V${W}H${length}Z" vector-effect="non-scaling-stroke"/>
    ${table - length > W * .45 ? `<text x="${(table + length) / 2}" y="${W / 2}" font-size="${Math.min(W * .075, (table - length) * .11)}">phần bàn trống</text>` : ""}</g>` : "";
  return `<svg xmlns="http://www.w3.org/2000/svg" ${dimensions} viewBox="0 0 ${Math.max(length, table)} ${W}" role="img" aria-label="Sơ đồ giác khổ ${W} mm">${spare}
    <rect width="${length}" height="${W}" fill="#ffffff" stroke="#8d9bbb" vector-effect="non-scaling-stroke"/>
    <g class="fabric" transform="translate(0 ${W}) scale(1 -1)">${geometry}</g>
  </svg>`;
}

class SheetView {
  constructor(node, tools) {
    this.node = node;
    this.tools = tools;
    tools.innerHTML = `<button class="plain" aria-label="Thu nhỏ" data-zoom=".6666666667">${icon("minus")}</button>
      <button class="plain fit" aria-label="Vừa khung" title="Vừa khung" data-zoom="0">100%</button>
      <button class="plain" data-zoom="1.5" aria-label="Phóng to">${icon("plus")}</button>`;
    tools.onclick = event => {
      const button = event.target.closest("[data-zoom]");
      if (button) this.zoom(+button.dataset.zoom, null, true);
    };
    node.onwheel = e => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      this.zoom(e.deltaY < 0 ? 1.25 : .8, this.coords(e, this.svg), true);
    };
    node.onpointerdown = e => this.startPointer(e);
    node.onpointermove = e => this.movePointer(e);
    node.onpointerup = e => this.endPointer(e);
    node.onpointercancel = () => this.cancelPointer();
  }
  draw(parts, length, W, retain = false) {
    this.cancelPointer();
    this.drop();
    this.node.innerHTML = sheet(parts, length, W, false, this.names, this.table);
    this.parts = parts;
    this.length = Math.max(length, this.table || 0);
    this.W = W;
    this.svg = this.node.querySelector("svg");
    this.label(this.svg);
    this.fabric = this.node.querySelector(".fabric");
    if (!retain) this.x = this.y = 0;
    this.zoom(retain ? 1 : 0);
  }
  // The page shows its own labels. Exported drawings keep the SVG titles.
  label(root) {
    for (const title of root.querySelectorAll("title")) {
      title.parentNode.dataset.label = title.textContent;
      title.remove();
    }
  }
  zoom(multiplier, centre, smooth = false) {
    if (!this.svg || this.drag) return;
    const scale = this.scale || 1;
    this.scale = multiplier ? Math.max(1, Math.min(32, multiplier * scale)) : 1;
    const target = centre || { x: this.x + this.length / (2*scale), y: this.y + this.W / (2*scale) };
    this.viewport(target.x - (target.x - this.x) * scale / this.scale,
                  target.y - (target.y - this.y) * scale / this.scale, smooth);
    this.tools.querySelector(".fit").textContent = Math.round(this.scale * 100) + "%";
    this.svg.classList.toggle("zoomed", this.scale > 1);
  }
  viewport(x, y, smooth = false) {
    const width = this.length / this.scale, height = this.W / this.scale;
    this.x = Math.min(this.length - width, Math.max(0, x));
    this.y = Math.min(this.W - height, Math.max(0, y));
    const goal = [this.x, this.y, width, height], from = this.box;
    cancelAnimationFrame(this.gliding);
    const paint = box => {
      this.box = box;
      this.svg.setAttribute("viewBox", box.join(" "));
      this.ruler();
      if (this.turning && !this.lifted) this.turner(this.turning);
    };
    if (!smooth || !from || calm()) return paint(goal);
    const start = performance.now();
    const glide = now => {
      const k = Math.min(1, Math.max(0, now - start) / 210), eased = 1 - (1 - k) ** 3;
      paint(k === 1 ? goal : goal.map((v, i) => from[i] + (v - from[i]) * eased));
      if (k < 1) this.gliding = requestAnimationFrame(glide);
    };
    this.gliding = requestAnimationFrame(glide);
  }
  // Metre marks above the sheet follow zoom, pan and window size.
  ruler() {
    if (!this.rulerNode || !this.svg?.isConnected) return;
    const matrix = this.svg.getScreenCTM(), left = this.rulerNode.getBoundingClientRect().left;
    if (!matrix?.a) return;
    const step = [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000].find(mm => mm * matrix.a >= 62) || 50000;
    const marks = [];
    const [left0, , span] = this.box;
    for (let x = Math.ceil((left0 - .01) / step) * step; x <= left0 + span + .01; x += step) {
      marks.push(`<span style="left:${matrix.a * x + matrix.e - left}px">${fmt(Math.abs(x) / 1000, step < 100 ? 2 : step < 1000 ? 1 : 0)} m</span>`);
    }
    this.rulerNode.innerHTML = marks.join("");
  }
  // Lay the pieces from the start of the table to its end, in about a second.
  play(force = false) {
    if (!this.svg || (calm() && !force) || this.parts.length > 1500) return;
    clearTimeout(this.playing);
    this.svg.classList.remove("playing");
    void this.node.offsetWidth;
    this.svg.style.setProperty("--drop", `${this.W * .3}px`);
    for (const part of this.parts) {
      const group = this.svg.querySelector(`[data-part="${part.index}"]`);
      group?.style.setProperty("--d", `${(1.05 * bounds(part.pl.vertices).x / this.length).toFixed(3)}s`);
    }
    this.svg.classList.add("playing");
    this.playing = setTimeout(() => this.svg.classList.remove("playing"), 1700);
  }
  coords(event, node = this.fabric) {
    return new DOMPoint(event.clientX, event.clientY).matrixTransform(node.getScreenCTM().inverse());
  }
  startPointer(event) {
    if (event.button || this.drag || !this.svg) return;
    if (event.target.closest("[data-turner]") && this.turning && !this.frozen) {
      const part = this.turning, centre = centroid(part.pl.vertices), at = this.coords(event);
      this.node.setPointerCapture(event.pointerId);
      this.drag = { id: event.pointerId, part, centre, turn: 0, raw: 0, last: this.bearing(centre, at) };
      this.lift(part);
      return;
    }
    const group = event.target.closest("[data-part]");
    const part = group && this.parts.find(p => p.index === Number(group.dataset.part));
    const move = part && this.onMove && !part.pinned && !part.removed && !this.frozen;
    if (!move && this.scale === 1 && !part) return;
    this.node.setPointerCapture(event.pointerId);
    this.drag = { id: event.pointerId, origin: this.coords(event), part, group, move,
                  clientX: event.clientX, clientY: event.clientY };
    if (part) this.onSelect?.(part);
  }
  movePointer(event) {
    if (!this.drag) {
      const group = event.target.closest("[data-part]");
      this.onHover?.(group && this.parts.find(p => p.index === Number(group.dataset.part)));
      return;
    }
    const d = this.drag;
    if (d.id !== event.pointerId) return;
    if (d.centre) {
      // Add up small steps, so passing the half turn never spins the piece back.
      const bearing = this.bearing(d.centre, this.coords(event));
      d.raw += halfTurns(bearing - d.last);
      d.last = bearing;
      const angle = d.part.angle + d.raw, grid = event.shiftKey ? 15 : 90, near = Math.round(angle / grid) * grid;
      d.turn = (event.shiftKey || Math.abs(angle - near) < 1.5 ? near : angle) - d.part.angle;
      this.showTurn(d.turn);
      return;
    }
    if (!d.moved && Math.hypot(event.clientX - d.clientX, event.clientY - d.clientY) < 2) return;
    d.moved = true;
    const pos = this.coords(event);
    const dx = pos.x - d.origin.x, dy = pos.y - d.origin.y;
    if (d.move) {
      if (!d.delta) this.lift(d.part);
      d.delta = this.clamp(d.part, dx, dy);
      this.follow(d.delta.x, d.delta.y, 0);
      this.onMoving?.(d.part, d.delta);
    } else {
      this.viewport(this.x - dx, this.y + dy);
    }
  }
  endPointer(event) {
    const d = this.drag;
    if (!d || d.id !== event.pointerId) return;
    this.release();
    if (d.centre) {
      if (Math.abs(d.turn) > .05) this.onTurn(d.part, d.part.angle + d.turn);
      else this.land(d.part);
    } else if (d.delta) this.onMove(d.part, d.delta);
    else if (!d.moved && d.part) this.onClick?.(d.part);
  }
  bearing(centre, at) { return Math.atan2(at.y - centre.y, at.x - centre.x) * 180 / Math.PI; }

  /* Moving a piece: it rides on its own layer, which only needs compositing.
     The sheet below, often hundreds of outlines, is not painted again. */
  lift(part) {
    if (this.lifted?.part === part && !this.lifted.landing) return;
    this.drop();
    const group = this.svg.querySelector(`[data-part="${part.index}"]`);
    if (!group) return;
    const layer = this.svg.cloneNode(false), fabric = this.fabric.cloneNode(false), piece = group.cloneNode(true);
    const shade = piece.querySelector("polygon").cloneNode();
    shade.setAttribute("class", "shade");
    const px = this.fabric.getScreenCTM().a;
    shade.setAttribute("transform", `translate(${5 / px} ${-8 / px})`);
    piece.prepend(shade);
    fabric.append(piece);
    const turner = this.svg.querySelector(".turner");
    if (turner) fabric.append(turner.cloneNode(true));
    for (const node of [piece, ...fabric.querySelectorAll("[data-turner]")]) for (const name of ["part", "set", "label", "turner"]) delete node.dataset[name];
    for (const name of ["role", "aria-label"]) layer.removeAttribute(name);
    layer.setAttribute("aria-hidden", "true");
    layer.classList.add("lifted");
    layer.append(fabric);
    const matrix = this.fabric.getScreenCTM(), box = this.svg.getBoundingClientRect(), c = centroid(part.pl.vertices);
    const at = new DOMPoint(c.x, c.y).matrixTransform(matrix);
    layer.style.transformOrigin = `${at.x - box.left}px ${at.y - box.top}px`;
    this.node.append(layer);
    this.svg.classList.add("lifting");
    group.classList.add("ghost");
    this.lifted = { part, layer, centre: c, scale: matrix.a, now: [0, 0, 0], goal: [0, 0, 0], frame: 0 };
  }
  pose([x, y, turn]) { return `translate3d(${x}px, ${y}px, 0) rotate(${-turn}deg)`; }
  // Ease towards the pointer on every frame. Distances in mm, y upwards.
  follow(dx, dy, turn) {
    const l = this.lifted;
    if (!l) return;
    l.goal = [dx * l.scale, -dy * l.scale, turn];
    if (l.frame) return;
    let before = performance.now();
    const step = now => {
      const k = calm() ? 1 : 1 - Math.exp(-Math.max(1, now - before) / 26);
      before = now;
      l.now = l.now.map((v, i) => Math.abs(l.goal[i] - v) < .04 ? l.goal[i] : v + (l.goal[i] - v) * k);
      l.layer.style.transform = this.pose(l.now);
      l.frame = l.now.every((v, i) => v === l.goal[i]) ? 0 : requestAnimationFrame(step);
    };
    l.frame = requestAnimationFrame(step);
  }
  // Glide from wherever the piece is on screen into its new place on the sheet.
  land(part) {
    const l = this.lifted;
    if (!l) return;
    cancelAnimationFrame(l.frame);
    const c = centroid(part.pl.vertices), change = halfTurns(part.angle - l.part.angle);
    const turn = change + 360 * Math.round((l.goal[2] - change) / 360);
    const end = [(c.x - l.centre.x) * l.scale, -(c.y - l.centre.y) * l.scale, turn];
    const far = Math.hypot(end[0] - l.now[0], end[1] - l.now[1]) + Math.abs(end[2] - l.now[2]);
    if (far < .5 || calm()) return this.drop();
    l.landing = l.layer.animate([{ transform: this.pose(l.now) }, { transform: this.pose(end) }],
      { duration: Math.min(300, 130 + far), easing: "cubic-bezier(.2, .9, .25, 1)", fill: "forwards" });
    l.landing.onfinish = () => { if (this.lifted === l) this.drop(); };
  }
  drop() {
    const l = this.lifted;
    if (!l) return;
    this.lifted = null;
    cancelAnimationFrame(l.frame);
    l.landing?.cancel();
    l.layer.remove();
    this.svg.classList.remove("lifting");
    this.svg.querySelector(".ghost")?.classList.remove("ghost");
    this.badge?.remove();
    this.badge = null;
  }
  // Replace one outline in place instead of drawing the whole sheet again.
  patch(part, parts, length) {
    this.parts = parts;
    const old = this.svg.querySelector(`[data-part="${part.index}"]`);
    const holder = document.createElementNS("http://www.w3.org/2000/svg", "g");
    holder.innerHTML = pieceMarkup(part, this.names);
    this.label(holder);
    const next = holder.firstElementChild;
    for (const name of ["selected", "bad"]) next.classList.toggle(name, old.classList.contains(name));
    old.replaceWith(next);
    if (this.lifted) next.classList.add("ghost");
    if (Math.abs(length - this.length) < 1e-6) return;
    this.drop();
    this.length = length;
    this.svg.querySelector(":scope > rect").setAttribute("width", length);
    this.viewport(this.x, this.y, true);
  }

  // The handle points the way the piece does, so it stays under the pointer when dropped.
  turner(part) {
    let node = this.svg.querySelector(".turner");
    this.turning = part;
    if (!part) return node?.remove();
    // Screen sizes: the handle stays easy to grab on a long sheet and when zoomed in.
    const [left, top, width, height] = this.box, frame = this.svg.getBoundingClientRect();
    const px = Math.min(frame.width / width, frame.height / height) || 1, size = 9 / px;
    const c = centroid(part.pl.vertices), a = (part.angle + 90) * Math.PI / 180, ux = Math.cos(a), uy = Math.sin(a);
    let reach = Math.max(...part.pl.vertices.map(([x, y]) => (x - c.x) * ux + (y - c.y) * uy)) + size * 3;
    // Keep it inside what is on screen, which can be more than the sheet.
    const sides = (frame.width / px - width) / 2 - size * 1.4, ends = (frame.height / px - height) / 2 - size * 1.4;
    for (const [at, u, low, high] of [[c.x, ux, left - sides, left + width + sides],
      [c.y, uy, this.W - top - height - ends, this.W - top + ends]]) {
      if (u > 1e-6) reach = Math.min(reach, (high - at) / u);
      if (u < -1e-6) reach = Math.min(reach, (at - low) / -u);
    }
    reach = Math.max(size * 2.5, reach);
    const x = c.x + ux * reach, y = c.y + uy * reach;
    // Move the same handle. A new one could slip away from a press already under way.
    if (!node) {
      this.fabric.insertAdjacentHTML("beforeend", `<g class="turner"><path vector-effect="non-scaling-stroke"/><circle class="pivot"/>
        <circle data-turner data-label="Kéo để xoay, giữ Shift để bắt góc 15°" vector-effect="non-scaling-stroke"/></g>`);
      node = this.fabric.lastElementChild;
    } else if (node !== this.fabric.lastElementChild) this.fabric.append(node);
    const [line, pivot, handle] = node.children;
    line.setAttribute("d", `M${c.x} ${c.y}L${x} ${y}`);
    for (const [circle, cx, cy, radius] of [[pivot, c.x, c.y, size * .3], [handle, x, y, size]]) {
      for (const [name, value] of Object.entries({ cx, cy, r: radius })) circle.setAttribute(name, value);
    }
  }
  showTurn(turn) {
    this.lift(this.turning);
    this.follow(0, 0, turn);
    if (!this.badge) {
      const at = new DOMPoint(this.lifted.centre.x, this.lifted.centre.y).matrixTransform(this.fabric.getScreenCTM());
      const box = this.node.getBoundingClientRect(), { x: cx, y: cy } = this.lifted.centre;
      // Clear of the piece at every angle, and below it when there is no room above.
      const clear = 24 + this.lifted.scale * Math.max(...this.turning.pl.vertices.map(([x, y]) => Math.hypot(x - cx, y - cy)));
      const above = at.y - box.top - clear > 18, below = at.y - box.top + clear < box.height - 18;
      this.badge = Object.assign(document.createElement("div"), { className: "turn-badge" });
      this.badge.style.left = `${at.x - box.left}px`;
      this.badge.style.top = `${at.y - box.top + (above ? -clear : below ? clear : 0)}px`;
      this.node.append(this.badge);
    }
    const angle = this.turning.angle + turn;
    this.badge.textContent = `${fmt(((angle % 360) + 360) % 360, 1)}°`;
    this.onTurning?.(angle);
  }
  release() {
    if (this.drag && this.node.hasPointerCapture(this.drag.id)) this.node.releasePointerCapture(this.drag.id);
    this.drag = null;
  }
  cancelPointer() {
    const d = this.drag;
    this.release();
    if (d && this.lifted) this.land(d.part);
  }
}

const mainView = new SheetView($("view"), $("zoomButtons"));
mainView.rulerNode = $("ruler");
new ResizeObserver(() => mainView.ruler()).observe($("view"));
$("replay").onclick = () => mainView.play(true);
$("waste").onclick = () => {
  const on = $("view").classList.toggle("waste");
  $("waste").setAttribute("aria-pressed", on);
};
$("names").onclick = () => {
  mainView.names = !mainView.names;
  $("names").setAttribute("aria-pressed", mainView.names);
  showMarker(current.marker);
};
$("bench").onclick = () => {
  mainView.bench = !mainView.bench;
  $("bench").setAttribute("aria-pressed", mainView.bench);
  mainView.key = null;
  showMarker(current.marker);
};
$("fullscreen").onclick = () => document.fullscreenElement ? document.exitFullscreen() : $("markerCard").requestFullscreen?.();
if (!document.fullscreenEnabled) $("fullscreen").hidden = true;
const hint = () => isAny(current) ? "Mũi tên chỉ chiều 0° của rập" : "→ 0°    ← 180°";
mainView.onHover = p => {
  const value = p ? partLabel(p) : hint();
  if ($("hover").textContent !== value) $("hover").textContent = value;
};
$("view").onpointerleave = () => $("hover").textContent = hint();

function showMarker(index) {
  const f = current;
  f.marker = index;
  const { result, score } = getCandidate(f);
  const marker = score.markers[index];
  $("marker").value = String(index);
  $("markerInfo").innerHTML = `<span>${meters(marker.length_mm)}</span><strong>${pct(marker.utilization_pct)}</strong>
    <span>${count(marker.mix)} bộ × ${marker.layers} lớp</span>`;
  for (const tab of $("markerTabs").children) {
    const on = +tab.dataset.marker === index;
    tab.setAttribute("aria-pressed", on);
    if (on && tab.offsetParent) $("markerTabs").scrollTo({ left: tab.offsetLeft - $("markerTabs").offsetLeft - 60, behavior: "smooth" });
  }
  $("legend").innerHTML = sizes.filter(size => marker.mix[size]).map(size =>
    `<span class="chip">${chip(size)} × ${marker.mix[size]}</span>`).join("");
  $("hover").textContent = hint();
  $("table").querySelectorAll("[data-marker]").forEach(row => {
    const selected = Number(row.dataset.marker) === index;
    row.classList.toggle("selected", selected);
    row.querySelector("button").setAttribute("aria-pressed", selected);
  });
  const table = (getCandidate(f).limits || f.plan.limits).max_length_mm;
  mainView.table = mainView.bench ? table : 0;
  $("markerInfo").insertAdjacentHTML("beforeend", table - marker.length_mm > 1 ? `<span>Bàn cắt ${meters(table)}, trống ${meters(table - marker.length_mm)}</span>` : "");
  const highest = Math.max(...score.markers.flatMap(m => m.spreads)), shown = marker.spreads.slice(0, 12);
  $("spreads").innerHTML = `<span class="note">${marker.spreads.length > 1 ? `Trải ${fmt(marker.spreads.length)} bàn` : "Trải 1 bàn"}</span>` + shown.map((n, i) =>
    `<span class="spread"><i style="height:${Math.max(4, Math.round(30 * n / highest))}px"></i><span><small>Bàn ${i + 1}</small>${fmt(n)} lớp</span></span>`).join("") +
    (marker.spreads.length > 12 ? `<span class="note">và ${fmt(marker.spreads.length - 12)} bàn nữa</span>` : "");
  const parts = markerParts(result, score.angles, marker.marker_id);
  const viewKey = JSON.stringify([f.key, f.choice, marker.marker_id, sizes.map(s => marker.mix[s] || 0)]);
  const sameMarker = viewKey === mainView.key;
  const highlighted = sameMarker ? $("showSet").value : "";
  mainView.key = viewKey;
  mainView.draw(parts, marker.length_mm, f.input.W, sameMarker);
  const sets = new Map();
  for (const {pl} of parts) {
    const s = sets.get(pl.set_id) || { size: pl.size, pieces: 0 };
    s.pieces++;
    sets.set(pl.set_id, s);
  }
  const expected = Object.fromEntries(sizes.map(size =>
    [size, sum(f.input.pieces.filter(p => p.size === size).map(p => p.quantity))]));
  const options = [...sets].map(([id, s]) =>
    tinted(new Option(`Bộ ${id} · ${s.size} · ${s.pieces}/${expected[s.size]} chi tiết`, id), s.size));
  $("showSet").replaceChildren(new Option(`Tất cả ${sets.size} bộ`, ""), ...options);
  const full = [...sets.values()].filter(s => s.pieces === expected[s.size]).length;
  $("setsOk").textContent = `Đủ bộ ${full}/${sets.size}`;
  $("setsOk").className = "status " + (full === sets.size ? "good" : "bad");
  $("showSet").disabled = sets.size < 2;
  if (highlighted && sets.has(+highlighted)) {
    $("showSet").value = highlighted;
    highlightSet(highlighted);
  }
}
$("showSet").onchange = e => highlightSet(e.target.value);
function highlightSet(id) {
  for (const g of mainView.svg.querySelectorAll("[data-set]")) {
    g.classList.toggle("dim", !!id && g.dataset.set !== id);
  }
}

function fileStem(name) {
  return label(name).replace(/[/\\:*?"<>|\u0000-\u001f]/g, "_").slice(0, 110) || "don";
}
function exportName(f, extension, suffix = "") {
  const name = fileStem(f.name);
  const mode = (f.config.task === "order" ? "cutting-plan" : "so-do") + (isAny(f) ? "-ngoai-de" : "");
  const choice = f.choice === -1 ? "chinh-tay" : `pa${f.choice+1}`;
  return `${name}-${mode}-${choice}${suffix}.${extension}`;
}
function saveFile(name, data, type) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([data], { type }));
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function submission(result) {
  const markers = result.markers.map(({ marker_id, spreads }) => ({ marker_id, spreads }));
  const placements = result.placements.map(({ marker_id, set_id, size, piece_id, vertices }) =>
    ({ marker_id, set_id, size, piece_id, vertices }));
  return JSON.stringify({ markers, placements });
}
$("download").onclick = () => saveFile(exportName(current, "json"),
  submission(getCandidate(current).result), "application/json");
$("exports").addEventListener("click", e => {
  const what = { download: "Đã xuất JSON", drawing: "Đã xuất bản vẽ", report: "Đã xuất báo cáo" }[e.target.closest("button")?.id];
  if (what && isAny(current)) toast(`${what}. Tệp này ngoài đề, đừng nộp`, "alert");
  else if (what) toast(`${what} của ${label(current.name)}`, "download");
});

// A standard ZIP with stored (uncompressed) entries. Keeping it in the
// browser means we need no second upload or cross-user job list on the server.
function archive(entries) {
  const encoder = new TextEncoder(), local = [], central = [];
  const crcTable = Uint32Array.from({length:256}, (_, c) => {
    for (let i = 0; i < 8; i++) c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
    return c;
  });
  const date = new Date();
  const time = (date.getHours() << 11) | (date.getMinutes() << 5) | (date.getSeconds() >> 1);
  const day = ((date.getFullYear()-1980) << 9) | ((date.getMonth()+1) << 5) | date.getDate();
  const header = (n, fields) => {
    const view = new DataView(new ArrayBuffer(n));
    let offset = 0;
    for (const [bytes, value] of fields) {
      if (bytes === 2) view.setUint16(offset, value, true);
      else view.setUint32(offset, value, true);
      offset += bytes;
    }
    return view.buffer;
  };
  let offset = 0, directorySize = 0;
  entries.forEach((entry, index) => {
    const name = encoder.encode(`${index+1}-${fileStem(entry.name)}.json`);
    const bytes = encoder.encode(submission(entry.result));
    let crc = 0xffffffff;
    for (const byte of bytes) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8);
    const meta = [[2,20],[2,0x800],[2,0],[2,time],[2,day],[4,~crc],
                  [4,bytes.length],[4,bytes.length],[2,name.length],[2,0]];
    local.push(header(30, [[4,0x04034b50],...meta]), name, bytes);
    central.push(header(46, [[4,0x02014b50],[2,20],...meta,[2,0],[2,0],[2,0],[4,0],[4,offset]]), name);
    offset += 30 + name.length + bytes.length;
    directorySize += 46 + name.length;
  });
  if (entries.length > 65535 || offset + directorySize >= 0xffffffff) throw Error("Hãy chia nhỏ đợt xuất ZIP.");
  const end = header(22, [[4,0x06054b50],[2,0],[2,0],[2,entries.length],[2,entries.length],
    [4,directorySize],[4,offset],[2,0]]);
  return new Blob([...local, ...central, end], {type:"application/zip"});
}
$("batch").onclick = event => {
  if (event.target.closest("#batchDetail")) {
    current.batch.open = !current.batch.open;
    return renderBatch();
  }
  if (!event.target.closest("#archive")) return;
  const valid = current.batch.filter(entry => entry.score?.valid);
  try { saveFile("resonance.zip", archive(valid), "application/zip"); }
  catch (e) { message("jobError", e.message); }
};
$("drawing").onclick = () => {
  const f = current;
  const { result, score } = getCandidate(f);
  const m = score.markers[f.marker];
  const svg = sheet(markerParts(result, score.angles, m.marker_id), m.length_mm, f.input.W, true);
  saveFile(exportName(f, "svg", "-sd" + m.marker_id), svg, "image/svg+xml;charset=utf-8");
};

// The printable report is built by finals-report.js.
$("report").onclick = () => saveFile(exportName(current, "html"), report(current), "text/html;charset=utf-8");

// Images for the standalone report, which must not request anything.
async function reportImages() {
  const load = async name => {
    const blob = await (await fetch(`/assets/${name}.webp`)).blob();
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    });
  };
  const [emblem, wordmark] = await Promise.all([load("emblem"), load("wordmark")]);
  window.reportImages = { emblem, wordmark };
}
function renderSamples() {
  const details = new Map((info.sample_info || []).map(s => [s.name, s]));
  const names = details.size ? [...details.keys()] : info.samples;
  for (const name of names) {
    const option = new Option(label(name), name);
    if (details.has(name)) option.dataset.note = `${fmt(details.get(name).products)} sản phẩm`;
    $("samples").add(option);
  }
  $("sampleCards").hidden = !names.length;
  $("sampleGrid").innerHTML = names.map(name => {
    const s = details.get(name);
    return `<button type="button" class="sample" data-sample="${esc(name)}" title="${esc(name)}"><strong>${esc(label(name))}</strong>
      ${s ? `<small>${fmt(s.products)} sản phẩm</small><span class="mixbar">${sizes.filter(k => s.sizes[k]).map(k =>
        `<i style="flex:${s.sizes[k]};background:${tints[k]}"></i>`).join("")}</span>` : ""}</button>`;
  }).join("");
}
async function initialize() {
  try {
    info = { ...info, ...await api("info") };
    $("seconds").max = info.max_seconds;
    $("seconds").value = Math.min(info.max_seconds, 60);
    $("device").querySelector('[value="gpu"]').disabled = !info.gpu;
    $("directions").querySelector('[data-mode="any"]').hidden = !info.any_rotation;
    $("rotation").querySelector('[value="any"]').disabled = !info.any_rotation;
    renderSamples();
    renderOptions();
  } catch (e) {
    message("fileError", `Không tải được cấu hình máy chủ. ${e.message}`);
    toast("Không kết nối được máy chủ tính toán", "alert");
  }
  reportImages().catch(() => { /* the report falls back to the text logo */ });
}
document.body.classList.add("no-files");
document.addEventListener("keydown", e => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !document.querySelector("dialog[open]") && !$("run").disabled && !$("run").hidden) {
    e.preventDefault();
    $("options").requestSubmit();
  }
});
window.addEventListener("beforeunload", e => {
  if ([...files.values()].some(f => f.job || f.plan)) e.preventDefault();
});
initialize();

// The editor owns a draft. Changing one piece replaces that immutable placement
// only. The unedited solver candidates stay exportable even if a repair fails.
const editView = new SheetView($("editView"), $("editZoom"));

function constraintsKey(r) {
  return JSON.stringify([r.marker_id, r.set_id, r.size, r.piece_id]) + "#" + r.copy;
}
function requires(part) {
  const { pl, angle, copy } = part;
  const { marker_id, set_id, size, piece_id } = pl;
  const rule = { marker_id, set_id, size, piece_id, copy, angle };
  if (part.pinned) {
    const { x, y } = bounds(pl.vertices);
    Object.assign(rule, { x, y });
  }
  return rule;
}
function shift(part, dx, dy) {
  const vertices = part.pl.vertices.map(([x, y]) => [x + dx, y + dy]);
  return { ...part, pl: { ...part.pl, vertices } };
}

class EditSession {
  constructor(file, partIndex) {
    this.file = file;
    this.base = getCandidate(file);
    this.marker = this.base.score.markers[file.marker];
    this.id = this.marker.marker_id;
    this.W = file.input.W;
    this.limits = file.config.limits;
    this.setMode(isAny(file));
    this.lockedElsewhere = (this.base.constraints || []).filter(r => r.marker_id !== this.id);
    this.parts = this.load(this.base, this.base.constraints || []);
    this.selected = this.parts.find(p => p.index === partIndex) || this.parts[0];
    this.history = [];
    this.elapsed = this.base.elapsed ?? file.elapsed;
    this.revision = 0;
    this.score = this.base.score;
    this.job = null;
    this.dragLimit = this.limits.max_length_mm ?? Infinity;
    $("editorTitle").textContent = `Chỉnh sơ đồ ${this.id}`;
    $("editor").showModal();
    message("editError");
    this.draw(false);
    this.showScore();
  }
  load(candidate, locks) {
    const byKey = new Map(locks.map(r => [constraintsKey(r), r]));
    return markerParts(candidate.result, candidate.score.angles, this.id).map(part => {
      const rule = byKey.get(part.key);
      return { ...part, pinned: rule?.x != null, removed: false,
               fixedAngle: !!rule || (this.any && this.presets.has(angleKey(part.pl.size, part.pl.piece_id))) };
    });
  }
  setMode(any) {
    const { rotation, angles } = this.file.config;
    this.any = any;
    this.free = any || rotation === "free";
    this.presets = new Set((angles || []).map(r => angleKey(r.size, r.piece_id)));
    this.rules = any ? new Set() : this.presets;
    $("anySwitch").hidden = !info.any_rotation || rotation === "any";
    $("anyAngle").checked = any;
    $("freeAngle").hidden = !any;
    $("angleField").hidden = $("turn").hidden = any;
    $("editor").querySelector(".directions-key").textContent = any ? "Mũi tên chỉ chiều 0° của rập" : "→ 0°    ← 180°";
  }
  // Turning the switch off needs every piece back at 0° or 180°.
  allowAny(any) {
    const odd = any ? [] : this.parts.filter(p => p.angle % 180);
    if (this.job || odd.length) {
      $("anyAngle").checked = this.any;
      if (odd.length) toast(`Còn ${odd.length} chi tiết ở góc lẻ, ví dụ ${odd[0].pl.piece_id}. Đưa về 0° hoặc 180° trước`, "alert");
      return;
    }
    this.setMode(any);
    this.draw();
    this.validate();
  }
  // A piece turns freely unless the direction mode or an angle rule fixes it.
  turns(part) { return this.free && !this.rules.has(angleKey(part.pl.size, part.pl.piece_id)); }
  payload() {
    const { input, config: { large_sets, angles, ...config } } = this.file;
    if (this.any) config.rotation = "any";
    else if (angles) config.angles = angles;
    const req = {
      ...config, input,
      constraints: [...this.lockedElsewhere, ...this.parts.filter(p => p.pinned || p.fixedAngle).map(requires)]
    };
    if (req.task === "marker") req.mix = this.marker.mix;
    return req;
  }
  result() {
    const { markers, placements } = this.base.result;
    const updated = placements.slice();
    for (const part of this.parts) updated[part.index] = part.pl;
    return { markers, placements: updated };
  }
  optionText(p) { return (p.removed ? "Thiếu · " : p.pinned ? "Khóa · " : "") + partLabel(p); }
  drawnLength() {
    let length = this.marker.length_mm;
    for (const { pl } of this.parts) for (const [x] of pl.vertices) if (x > length) length = x;
    return length;
  }
  draw(retain = true) {
    const length = this.drawnLength();
    editView.draw(this.parts, length, this.W, retain);
    $("part").replaceChildren(...this.parts.map(p => tinted(new Option(this.optionText(p), p.index), p.pl.size)));
    this.renderSets();
    this.select(this.selected);
    $("lockCount").textContent = `${this.parts.filter(p => p.pinned).length} vị trí khóa`;
    $("editSummary").textContent = `${rotationLabels[this.any ? "any" : this.file.config.rotation]} · Khổ ${mmText(this.W)} mm`;
  }
  // One line per set, so a missing piece shows at once.
  renderSets() {
    const sets = new Map();
    for (const p of this.parts) {
      const s = sets.get(p.pl.set_id) || { size: p.pl.size, all: 0, missing: [] };
      s.all++;
      if (p.removed) s.missing.push(p);
      sets.set(p.pl.set_id, s);
    }
    $("setList").innerHTML = [...sets].sort((a, b) => b[1].missing.length - a[1].missing.length).map(([id, s]) =>
      `<li class="${s.missing.length ? "missing" : ""}">${icon(s.missing.length ? "alert" : "check")}<span>Bộ ${id} · ${s.size}</span>
        <span>${s.missing.length ? `Thiếu ${esc(s.missing.map(p => p.pl.piece_id).slice(0, 3).join(", "))}` : `${s.all}/${s.all}`}</span></li>`).join("");
  }
  select(part) {
    this.selected = part;
    const box = bounds(part.pl.vertices);
    $("part").value = String(part.index);
    $("posX").value = +box.x.toFixed(6);
    $("posY").value = +box.y.toFixed(6);
    $("pin").checked = part.pinned;
    $("angle").options[0].textContent = this.turns(part) ? `Tự động · ${part.angle}°` :
      this.free ? `Theo góc đã đặt · ${part.angle}°` : `Theo chế độ · ${part.angle}°`;
    $("angle").value = this.turns(part) && part.fixedAngle ? String(part.angle) : "auto";
    if (this.any) {
      this.showAngle(part.angle);
      $("keepAngle").checked = part.fixedAngle || part.pinned;
    }
    $("detach").textContent = part.removed ? "Đặt lại" : "Gỡ tạm";
    editView.svg.querySelector(".selected")?.classList.remove("selected");
    const group = editView.svg.querySelector(`[data-part="${part.index}"]`);
    if (group) {
      group.classList.add("selected");
      group.parentNode.append(group); // above its neighbours while it moves
    }
    this.buttons();
  }
  buttons() {
    const busy = !!this.job;
    const part = this.selected;
    const frozen = busy || part.pinned || part.removed;
    $("angle").disabled = $("turn").disabled = frozen || !this.turns(part);
    $("posX").disabled = $("posY").disabled = frozen;
    $("pin").disabled = busy || part.removed;
    $("detach").disabled = busy || part.pinned;
    $("undo").disabled = busy || !this.history.length;
    $("saveEdit").disabled = busy || !this.score?.valid;
    $("closeEditor").disabled = busy;
    $("repack").hidden = busy;
    $("repack").disabled = this.parts.some(p => p.removed);
    $("repack").title = `Giác lại trong ${this.file.config.seconds} giây`;
    $("cancelRepack").hidden = !busy;
    $("cancelRepack").disabled = !!this.job?.stopping;
    editView.frozen = busy;
    if (this.any) {
      for (const node of $("freeAngle").querySelectorAll("input, button")) node.disabled = frozen;
      editView.turner(frozen ? null : part);
    } else editView.turner(null);
  }
  showScore() {
    if (this.score?.valid) {
      const marker = this.score.markers.find(m => m.marker_id === this.id);
      message("editScore", `Hợp lệ · ${meters(marker.length_mm)} · ${pct(marker.utilization_pct)} · ${this.parts.length} chi tiết`);
      message("editError");
    } else {
      message("editScore");
      message("editError", this.score.errors.slice(0, 4).join("\n"));
    }
    editView.svg.querySelector(".bad")?.classList.remove("bad");
    if (!this.score?.valid) editView.svg.querySelector(`[data-part="${this.selected.index}"]`)?.classList.add("bad");
    this.buttons();
  }
  async validate() {
    const revision = ++this.revision;
    this.score = null;
    this.buttons();
    message("editError");
    const missing = this.parts.filter(p => p.removed);
    if (missing.length) {
      message("editScore");
      message("editError", `Thiếu ${missing.length} chi tiết. Chọn miếng thiếu rồi bấm Đặt lại.\n` +
        missing.slice(0, 4).map(p => partLabel(p)).join("\n"));
      return;
    }
    message("editScore", "Đang kiểm tra…");
    try {
      const score = await api("check", { ...this.payload(), result: this.result(), elapsed_s: this.elapsed });
      if (editor !== this || this.revision !== revision) return;
      this.score = score;
      this.showScore();
    } catch (e) {
      if (editor !== this || this.revision !== revision) return;
      message("editScore");
      message("editError", e.message);
    }
  }
  replace(parts, selectedKey) {
    this.parts = parts;
    this.selected = parts.find(p => p.key === selectedKey) || parts[0];
    this.draw();
    this.validate();
  }
  change(part) {
    if (this.job) return;
    this.remember();
    const before = this.selected.key === part.key ? this.selected : this.parts.find(p => p.key === part.key);
    this.parts = this.parts.map(p => p.key === part.key ? part : p);
    this.selected = part;
    // Buttons and keys turn a piece without a drag. Show that turn as well.
    if (!editView.lifted && !part.removed && Math.abs(halfTurns(part.angle - before.angle)) > .5) editView.lift(before);
    editView.patch(part, this.parts, this.drawnLength());
    [...$("part").options].find(o => +o.value === part.index).textContent = this.optionText(part);
    if (part.removed !== before.removed) this.renderSets();
    $("lockCount").textContent = `${this.parts.filter(p => p.pinned).length} vị trí khóa`;
    this.select(part);
    editView.land(part);
    this.validate();
  }
  remember() {
    this.history.push({ parts: this.parts, key: this.selected.key });
    if (this.history.length > 40) this.history.shift();
  }
  undo() {
    if (this.job || !this.history.length) return;
    const previous = this.history.pop();
    if (!this.any && previous.parts.some(p => p.angle % 180)) this.setMode(true);
    this.replace(previous.parts, previous.key);
  }
  clamp(part, dx, dy) {
    const b = bounds(part.pl.vertices);
    return {
      x: Math.max(-b.x, Math.min(dx, this.dragLimit - b.w - b.x)),
      y: Math.max(-b.y, Math.min(dy, this.W - b.h - b.y))
    };
  }
  move(part, delta) {
    if (this.job || part.removed || part.pinned || (!delta.x && !delta.y)) return editView.land(part);
    this.change(shift(part, delta.x, delta.y));
  }
  position(node) {
    const value = node.valueAsNumber;
    const p = this.selected;
    if (!Number.isFinite(value) || value < 0) {
      this.select(p);
      message("editError", "Tọa độ phải là một số không âm.");
      return;
    }
    const box = bounds(p.pl.vertices);
    this.move(p, node.id === "posX" ? { x: value - box.x, y: 0 } : { x: 0, y: value - box.y });
  }
  rotate(value) {
    const p = this.selected;
    if (this.job || !this.turns(p) || p.removed || p.pinned) return;
    if (value === "auto") return this.change({ ...p, fixedAngle: false });
    const angle = +value;
    if (p.angle === angle) return this.change({ ...p, fixedAngle: true });
    const box = bounds(p.pl.vertices);
    const vertices = p.pl.vertices.map(([x,y]) => [2 * box.x + box.w - x, 2 * box.y + box.h - y]);
    this.change({ ...p, angle, fixedAngle: true, pl: { ...p.pl, vertices } });
  }
  showAngle(angle) {
    const value = ((angle % 360) + 360) % 360;
    $("degrees").value = +value.toFixed(2);
    $("dial").value = Math.round(value) % 360;
  }
  // Turn about the centre of area. Start from the input outline every time so
  // that repeated turns cannot distort the shape.
  turnTo(value, keep) {
    const p = this.selected;
    if (this.job || !this.any || p.removed || p.pinned || !Number.isFinite(value)) return editView.drop();
    let angle = ((value % 360) + 360) % 360;
    if (Math.abs(angle - Math.round(angle)) < 1e-9) angle = Math.round(angle) % 360;
    const source = this.file.input.pieces.find(q => q.size === p.pl.size && q.id === p.pl.piece_id).vertices;
    const [cos, sin] = angle === 0 ? [1, 0] : angle === 180 ? [-1, 0] : angle === 90 ? [0, 1] : angle === 270 ? [0, -1] :
      [Math.cos(angle * Math.PI / 180), Math.sin(angle * Math.PI / 180)];
    const turned = source.map(([x, y]) => [cos * x - sin * y, sin * x + cos * y]);
    const was = centroid(p.pl.vertices), now = centroid(turned), box = bounds(turned);
    // Stay on the fabric: slide in from an edge only as far as needed.
    const dx = Math.max(-box.x, was.x - now.x);
    const dy = Math.max(-box.y, Math.min(this.W - box.h - box.y, was.y - now.y));
    const vertices = turned.map(([x, y]) => [x + dx, y + dy]);
    this.change({ ...p, angle, fixedAngle: keep ?? p.fixedAngle, pl: { ...p.pl, vertices } });
  }
  async repack() {
    if (this.job || this.parts.some(p => p.removed)) return;
    ++this.revision; // An older checker reply must not overwrite this repair.
    const request = { ...this.payload(), initial: this.result(), target_marker: this.id };
    const job = this.job = newJob(request.seconds);
    this.buttons();
    message("editError");
    let received = null, error = null;
    try {
      await runJob(job, request, plan => { received = plan.candidates[plan.best]; }, () => {
        message("editScore", `Đang giác lại · ${fmt(job.elapsed, 1)} / ${job.seconds} giây${received ? " · Đã có kết quả hợp lệ" : ""}`);
      });
    } catch (e) { error = e.message; }
    this.job = null;
    this.elapsed += clock() - job.start;
    if (received) {
      this.remember();
      this.replace(this.load(received, request.constraints), this.selected.key);
    } else {
      await this.validate();
    }
    if (error && editor === this) message("editError", error);
  }
  save() {
    if (!this.score?.valid || this.job) return;
    const maxLength = Math.ceil(Math.max(...this.score.markers.map(m => m.length_mm)));
    const limits = { ...this.file.plan.limits };
    if (this.limits.max_length_mm == null) limits.max_length_mm = Math.max(limits.max_length_mm, maxLength);
    // Back at 0° and 180° only, a free-mode edit meets the brief again.
    const { rotation, angles } = this.file.config;
    const outside = this.any && (rotation !== "free" || angles || this.score.angles.some(a => a % 180));
    this.file.custom = {
      rotation: outside ? "any" : rotation,
      name: "Chỉnh tay", score: this.score, result: this.result(), limits,
      elapsed: this.elapsed, constraints: this.payload().constraints
    };
    this.file.choice = -1;
    closeEditor();
    renderPlan();
    toast(outside && rotation !== "any" ? "Đã lưu bản chỉnh tay ngoài đề" : "Đã lưu phương án chỉnh tay", outside ? "alert" : "check");
  }
}

function openEditor(part) {
  if (!current?.plan || active(current) || editor) return;
  editor = new EditSession(current, part?.index);
}
function closeEditor() {
  if (editor?.job) return;
  editView.cancelPointer();
  $("editor").close();
  editor = null;
}
mainView.onClick = part => openEditor(part);
$("edit").onclick = () => openEditor();
$("closeEditor").onclick = closeEditor;
$("editor").oncancel = e => { e.preventDefault(); closeEditor(); };
$("undo").onclick = () => editor.undo();
$("part").onchange = e => editor.select(editor.parts.find(p => p.index === +e.target.value));
$("pin").onchange = e => editor.change({ ...editor.selected, pinned: e.target.checked });
$("detach").onclick = () => editor.change({ ...editor.selected, removed: !editor.selected.removed });
$("angle").onchange = e => editor.rotate(e.target.value);
$("degrees").onchange = e => editor.turnTo(e.target.valueAsNumber);
$("dial").oninput = e => editView.turning && editView.showTurn(+e.target.value - editor.selected.angle);
$("dial").onchange = e => editor.turnTo(+e.target.value);
$("keepAngle").onchange = e => editor.change({ ...editor.selected, fixedAngle: e.target.checked });
$("freeAngle").addEventListener("click", e => {
  if (e.target.dataset.turn) editor.turnTo(editor.selected.angle + +e.target.dataset.turn);
});
editView.onTurn = (part, angle) => editor.turnTo(angle);
editView.onTurning = angle => editor.showAngle(angle);
editView.onMoving = (p, delta) => {
  const box = bounds(p.pl.vertices);
  $("posX").value = +(box.x + delta.x).toFixed(2);
  $("posY").value = +(box.y + delta.y).toFixed(2);
};
$("anyAngle").onchange = e => editor.allowAny(e.target.checked);
$("turn").onclick = () => editor.rotate(editor.selected.angle === 180 ? "0" : "180");
$("posX").onchange = $("posY").onchange = e => editor.position(e.target);
$("repack").onclick = () => editor.repack();
$("cancelRepack").onclick = async () => {
  if (editor?.job) {
    const op = cancel(editor.job);
    editor.buttons();
    await op;
    editor?.buttons();
  }
};
$("saveEdit").onclick = () => editor.save();
editView.onSelect = part => {
  editor.select(part);
  $("editView").focus({ preventScroll: true });
};
editView.clamp = (p,x,y) => editor.clamp(p,x,y);
editView.onMove = (p, delta) => editor.move(p, delta);
$("editView").onkeydown = e => {
  const increment = e.shiftKey ? 10 : 1;
  const offset = { ArrowRight: [increment, 0], ArrowLeft: [-increment, 0],
                   ArrowUp: [0, increment], ArrowDown: [0, -increment] }[e.key];
  if (offset) {
    e.preventDefault();
    const p = editor.selected;
    editor.move(p, editor.clamp(p, ...offset));
  }
};
$("editor").addEventListener("keydown", e => {
  if (!editor || editor.job) return;
  const typing = e.target.matches("input[type=number], select");
  const p = editor.selected, key = e.key.toLowerCase();
  if ((e.ctrlKey || e.metaKey) && key === "z") {
    if (typing) return;
    e.preventDefault();
    editor.undo();
  } else if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  else if (editor.any && (e.code === "BracketLeft" || e.code === "BracketRight"))
    editor.turnTo(p.angle + (e.code === "BracketLeft" ? 1 : -1) * (e.shiftKey ? 15 : 1));
  else if (key === "r" && editor.any) editor.turnTo(p.angle + 180);
  else if (key === "r") editor.rotate(p.angle === 180 ? "0" : "180");
  else if (key === "l" && !p.removed) editor.change({ ...p, pinned: !p.pinned });
});
