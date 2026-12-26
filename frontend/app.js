"use strict";

// Rendering and exports share the same verified result. UI-only state (copy
// numbers, locks, selection, timers) stays outside the competition payload.
const $ = id => document.getElementById(id);
const previewOnly = location.protocol === "file:";
const sizes = ["S", "M", "L", "XL"];
const tints = { S: "#8cc4ba", M: "#f3bb86", L: "#9fb5dc", XL: "#c7aedb" };
const limitKeys = ["max_layers", "max_sets", "max_length_mm"];
const rotationLabels = Object.fromEntries([...$("rotation").options].map(o => [o.value, o.text]));
const paths = {
  upload: "M4 15v5h16v-5M12 16V3M6 9l6-6 6 6",
  download: "M4 15v5h16v-5M12 3v13M6 10l6 6 6-6",
  folder: "M2.5 5h7l2 2h10v12h-19zM3 10h18",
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
  lock: "M5 10h14v11H5zM8 10V6a4 4 0 1 1 8 0v4M12 14v3"
};
const icon = name => `<svg class="glyph" aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
const esc = value => String(value).replace(/[&<>"']/g, ch => `&#${ch.charCodeAt(0)};`);
const chip = size => `<span class="chip"><i class="swatch" style="background:${tints[size]}"></i>${size}</span>`;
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
function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("theme").innerHTML = icon(dark ? "sun" : "moon");
}
setTheme(false);
$("theme").onclick = () => setTheme(document.documentElement.dataset.theme !== "dark");
$("help").onclick = () => $("guide").showModal();
$("closeHelp").onclick = () => $("guide").close();
for (const button of document.querySelectorAll(".menus [popovertarget]")) {
  const menu = button.popoverTargetElement;
  function position() {
    const rect = button.getBoundingClientRect();
    menu.style.setProperty("--left", rect.left + "px");
    menu.style.setProperty("--top", rect.bottom + 5 + "px");
  }
  menu.onbeforetoggle = e => { if (e.newState === "open") position(); };
  window.addEventListener("resize", () => { if (menu.matches(":popover-open")) position(); });
}
$("fileActions").onclick = e => { if (e.target.closest("button")) $("fileActions").hidePopover(); };
$("options").addEventListener("invalid", () => $("options").showPopover(), true);

const files = new Map();
let current = null, serial = 0, editor = null;
let info = { max_parallel: 1, max_seconds: 3600, gpu: false };
const selectedFiles = () => [...files.values()].filter(f => f.checked);
const active = f => Boolean(f?.job);
const sheetMode = () => !!current?.sheet;
const sameType = f => !!f.sheet === sheetMode();
const task = () => $("options").elements.task.value;
const getCandidate = f => f.choice === -1 ? f.custom : f.plan?.candidates[f.choice];

// Reject malformed previews early. /api/plan and /api/check apply the full
// independent checks, including polygon validity, rigid transforms and inventory.
function validatePreview(input) {
  if (!input || !Number.isFinite(input.W) || input.W <= 0 || !Array.isArray(input.pieces) ||
      !input.pieces.length || !input.order || typeof input.order !== "object") {
    throw Error("Tệp cần có khổ vải W, đơn hàng order và danh sách mảnh rập pieces.");
  }
  for (const [s, n] of Object.entries(input.order)) {
    if (!sizes.includes(s) || !Number.isSafeInteger(n) || n < 0) throw Error("Kiểm tra số lượng từng cỡ trong order.");
  }
  if (count(input.order) < 1) throw Error("Đơn hàng chưa có sản phẩm.");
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

function addFile(name, input) {
  if (input && input.order === undefined && Number.isFinite(input.L) && input.L > 0 &&
      Number.isFinite(input.W) && input.W > 0 && Array.isArray(input.pieces) && input.pieces.length) {
    const previous = [...files.values()].find(f => f.sheet && f.name === name);
    if (active(previous)) throw Error("Tệp đang chạy.");
    if (previous) throw Error("Đã mở tệp cùng tên. Hãy bỏ tệp cũ trước.");
    const { L, W, pieces } = input;
    const file = { key: ++serial, name, input: { L, W, pieces }, sheet: true, checked: false };
    files.set(file.key, file);
    return file;
  }
  validatePreview(input);
  // Forward only fields needed to solve the order. A drawing file can carry
  // additional factory notes or names, which do not belong in a solver job.
  const { W, order } = input;
  const pieces = input.pieces.map(({ id, size, quantity, vertices }) => ({ id, size, quantity, vertices }));
  const file = { key: ++serial, name, input: { W, order, pieces }, choice: 0, marker: 0, checked: false };
  files.set(file.key, file);
  return file;
}

function chooseFile(f, single = true) {
  if (single) for (const entry of files.values()) entry.checked = entry === f;
  const changed = !!f?.sheet !== sheetMode();
  current = f || null;
  if (changed) configureSolver();
  $("welcome").hidden = !!f;
  $("work").hidden = !f;
  $("order").hidden = !f || sheetMode();
  $("orderMode").hidden = $("orderLimits").hidden = $("orderLimits").disabled = sheetMode();
  $("threadField").hidden = $("threads").disabled = !sheetMode();
  $("sheetResult").hidden = !sheetMode();
  if (f && !f.sheet) {
    $("order").innerHTML = `<div class="sizes">${sizes.map(size =>
      `<div class="${f.input.order[size] ? "" : "absent"}">${chip(size)}<strong>${fmt(f.input.order[size] || 0)}</strong></div>`
    ).join("")}</div>`;
    $("mix").innerHTML = sizes.map(size => {
      const available = f.input.pieces.some(p => p.size === size);
      return `<label>${size}<input type="number" min="0" step="1" id="mix${size}" value="${f.input.order[size] ? 1 : 0}" ${available ? "" : "disabled"}></label>`;
    }).join("");
    $("previewSize").replaceChildren(...sizes.filter(s => f.input.pieces.some(p => p.size === s)).map(s => new Option(s, s)));
    $("previewSize").value = sizes.find(s => f.input.order[s]);
  } else $("mix").replaceChildren();
  if (f) renderContent();
  renderFiles();
  renderOptions();
}

function renderFiles() {
  $("fileCount").textContent = files.size;
  if (!files.size) {
    $("fileList").replaceChildren();
    return;
  }
  const total = selectedFiles().length;
  const available = [...files.values()].filter(sameType).length;
  const previousTop = $("fileList").querySelector(".file-list")?.scrollTop || 0;
  const header = files.size > 1 ?
    `<div class="row file-row"><label class="check"><input id="selectAll" type="checkbox" ${total === available ? "checked" : ""}>Chọn tất cả ${sheetMode() ? "tấm" : "đơn"}</label>
     <div class="spacer"></div><span class="note">${total} / ${available}</span></div>` : "";
  $("fileList").innerHTML = header + `<div class="file-list">${[...files.values()].map(f => {
    const score = f.plan?.candidates[f.plan.best]?.score;
    const stat = active(f) ? (f.job.state === "queued" ? "Đang chờ" : "Đang tính") :
      f.error ? "Lỗi" : f.sheet ? sheetStatus(f) : score?.valid ? pct(score.utilization_pct) : "";
    return `<div class="file row${f === current ? " active" : ""}" data-key="${f.key}">
      <input type="checkbox" aria-label="Chọn ${esc(f.name)}" ${f.checked ? "checked" : ""} ${sameType(f) ? "" : "disabled"}>
      <button type="button" class="select-file" title="${esc(f.name)}"><span>${esc(f.name)}</span>
      <span class="${f.error ? "failed" : score ? "done" : ""}">${stat}</span></button>
      <button type="button" class="plain remove" aria-label="Bỏ ${esc(f.name)}" title="Bỏ tệp" ${active(f) ? "disabled" : ""}>${icon("close")}</button>
    </div>`;
  }).join("")}</div>`;
  $("fileList").querySelector(".file-list").scrollTop = previousTop;
  if ($("selectAll")) $("selectAll").indeterminate = total > 0 && total < available;
}

$("fileList").onclick = event => {
  if (event.target.id === "selectAll") {
    for (const f of files.values()) f.checked = sameType(f) && event.target.checked;
  } else {
    const el = event.target.closest(".file");
    if (!el) return;
    const f = files.get(Number(el.dataset.key));
    if (event.target.type === "checkbox") f.checked = event.target.checked;
    else if (event.target.closest(".remove")) {
      if (active(f)) return;
      files.delete(f.key);
      if (f === current) {
        const next = selectedFiles()[0];
        return chooseFile(next || files.values().next().value, !next);
      }
    } else if (event.target.closest(".select-file")) return chooseFile(f);
  }
  const only = selectedFiles();
  if (only.length === 1 && only[0] !== current) return chooseFile(only[0], false);
  renderFiles();
  renderOptions();
};

async function openFiles(list) {
  const errors = [], loaded = [];
  for (const file of [...list].filter(p => /\.json$/i.test(p.name))) {
    try { loaded.push(addFile(file.name, JSON.parse(await file.text()))); }
    catch (e) { errors.push(`${file.name} · ${e instanceof SyntaxError ? "Tệp JSON lỗi cú pháp." : e.message}`); }
  }
  if (loaded.length) chooseFile(loaded[0]);
  else if (!errors.length) errors.push("Chưa tìm thấy tệp .json.");
  message("fileError", errors.slice(0, 3).join("\n"));
}
$("openWelcome").onclick = $("openFiles").onclick = () => $("pick").click();
$("openFolder").onclick = () => $("folder").click();
for (const id of ["pick", "folder"]) $(id).onchange = e => {
  openFiles(e.target.files);
  e.target.value = "";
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

function readOptions() {
  const limits = {};
  for (const key of limitKeys) {
    const input = $(key);
    if (!input.value) continue;
    if (!(input.valueAsNumber > 0)) throw Error("Giới hạn nhập tay phải lớn hơn 0.");
    limits[key] = input.valueAsNumber;
  }
  const options = {
    task: task(), rotation: $("rotation").value, limits, device: $("device").value,
    seconds: $("seconds").valueAsNumber, seed: 223
  };
  if (options.task === "marker" && $("manualMix").checked) {
    const mix = Object.fromEntries(sizes.map(s => [s, $("mix" + s).valueAsNumber || 0]));
    if (!count(mix)) throw Error("Nhập ít nhất một bộ trên sơ đồ.");
    if (count(mix) > limits.max_sets) throw Error("Tổng số bộ vượt giới hạn trên một sơ đồ.");
    options.mix = mix;
  }
  return options;
}

function renderOptions() {
  if (sheetMode()) return renderSheet();
  $("download").disabled = !current?.plan;
  $("downloadLabel").textContent = "Xuất JSON";
  const marker = task() === "marker";
  const selected = selectedFiles();
  const busy = selected.filter(active);
  const manual = marker && $("manualMix").checked;
  $("mixOptions").hidden = !marker;
  $("mix").hidden = !manual;
  for (const input of $("mix").querySelectorAll("input")) {
    input.disabled = !manual || !current?.input.pieces.some(p => p.size === input.id.slice(3));
  }
  $("mixHelp").textContent = manual ? "Nhập số bộ từng cỡ trên một lớp vải." : "Máy tự chọn số bộ từng cỡ trên một lớp vải.";
  $("run").disabled = previewOnly || !selected.length;
  $("run").hidden = !!busy.length;
  $("runLabel").textContent = marker ? "Giác sơ đồ" : selected.length > 1 ? `Chạy ${selected.length} đơn` : "Lập kế hoạch";
  $("stop").hidden = !busy.length;
  $("stop").disabled = busy.every(f => f.job.stopping);
  message("optionError", marker && selected.length > 1 ? "Chọn một tệp để giác một sơ đồ." : "");
  if (marker && selected.length > 1) $("run").disabled = true;
  showRecommendations();
  renderProgress();
}
function showRecommendations() {
  const f = current;
  let suggested = false;
  for (const key of limitKeys) {
    const applicable = f?.plan && f.config.task === task() && f.config.rotation === $("rotation").value &&
      f.config.limits[key] == null;
    $(key).placeholder = applicable ? String((getCandidate(f).limits || f.plan.limits)[key]) : "Tự động";
    suggested ||= applicable && !$(key).value;
  }
  $("limitNote").textContent = suggested ? "Số mờ trong ô trống là mức đề xuất từ kết quả vừa tính." : "Để trống nếu không cần đặt giới hạn.";
}
$("options").onchange = renderOptions;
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
    !running.length ? "Đang chờ…" : `Đang tối ưu · ${fmt(busy[0].job.elapsed, 1)} / ${fmt(busy[0].job.seconds)} giây` :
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
    f.state = await runJob(job, { input: f.input, ...options }, plan => {
      f.plan = plan;
      f.previous = false;
      f.config = options;
      f.first = job.first;
      f.elapsed = clock() - job.start;
      f.custom = null;
      f.choice = plan.candidates[job.picked] ? job.picked : plan.best;
      f.marker = Math.min(f.marker, getCandidate(f).score.markers.length - 1);
      batchEntry.score = plan.candidates[plan.best].score;
      batchEntry.result = plan.candidates[plan.best].result;
      if (f === current) renderContent();
      renderFiles();
    }, () => {
      if (f === current) renderState();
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
    batchEntry.state = f.state;
    renderFiles();
    renderOptions();
    if (f === current) renderContent();
    else renderBatch();
  }
}

$("options").onsubmit = async e => {
  e.preventDefault();
  $("options").hidePopover();
  if (previewOnly) return;
  const selected = selectedFiles();
  if (!selected.length || selected.some(active)) return;
  if (sheetMode()) return runSheets(selected);
  let options;
  try { options = readOptions(); } catch (err) { return message("optionError", err.message); }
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
  }
  renderFiles();
  renderOptions();
  renderContent();
  $("work").scrollIntoView({ block: "start" });
  // Keep back pressure local. The server has an independent queue for other users.
  let next = 0;
  async function worker() {
    while (next < selected.length) {
      const i = next++;
      await solveFile(selected[i], options, batch[i]);
    }
  }
  await Promise.all(Array.from({ length: Math.min(+$("parallel").value, info.max_parallel, selected.length) }, worker));
};

$("stop").onclick = async () => {
  if (sheetMode()) return stopSheets();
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
function renderBatch() {
  if (sheetMode()) return;
  const list = current?.batch;
  if (!list || list.length < 2) { $("batch").hidden = true; return; }
  const valid = list.filter(entry => entry.score?.valid);
  const failed = list.filter(entry => !entry.score && ["failed", "stopped"].includes(entry.state));
  const remaining = list.filter(entry => !["done", "failed", "stopped"].includes(entry.state));
  const utilization = 100 * sum(valid.map(v => v.score.area_mm2)) / sum(valid.map(v => v.score.fabric_mm2));
  $("batch").hidden = false;
  const html = `<strong>Đợt chạy ${list.length} đơn</strong><span>${valid.length} hợp lệ</span>
    <span>${failed.length} chưa đạt</span>${remaining.length ? `<span>${remaining.length} chưa xong</span>` : ""}
    ${valid.length ? `<span>Hiệu suất gộp <strong>${pct(utilization)}</strong></span>
    <span>Tổng vải ${meters(sum(valid.map(v => v.score.length_mm)))}</span>
    <div class="spacer"></div><button class="compact" id="archive">${icon("download")}Tải ${valid.length} đơn (.zip)</button>` : ""}`;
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
  const size = $("previewSize").value;
  const list = current.input.pieces.filter(p => p.size === size);
  $("pieces").innerHTML = list.map(piece => {
    const { x, y, w, h } = bounds(piece.vertices);
    const title = `${esc(piece.id)} · ${fmt(w, 2)} × ${fmt(h, 2)} mm`;
    return `<figure title="${title}">
      <svg viewBox="${x} ${y} ${w || 1} ${h || 1}" role="img" aria-label="${title}">
        <polygon transform="translate(0 ${2*y+h}) scale(1 -1)" points="${polygon(piece.vertices)}"
          fill="${tints[size]}" fill-opacity=".65" stroke="currentColor" stroke-opacity=".72" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
      </svg>
      <figcaption><span>${esc(piece.id)}</span><small>× ${piece.quantity}</small></figcaption>
    </figure>`;
  }).join("");
  $("pieceCaption").textContent = `Mỗi bộ cỡ ${size} gồm ${sum(list.map(p => p.quantity))} mảnh thuộc ${list.length} loại rập. Từng hình được thu phóng cho vừa ô xem trước.`;
}
$("previewSize").onchange = preview;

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
    status.textContent = f.config.task === "order" ? "Đủ số lượng" : "Hoàn tất";
  } else {
    status.className = "status";
    status.textContent = "";
  }
}

function renderContent() {
  const f = current;
  $("filename").textContent = label(f.name);
  if (f.sheet) return;
  const title = ["Đơn hàng", `${fmt(count(f.input.order))} sản phẩm`, `Khổ vải ${mmText(f.input.W)} mm`];
  if (f.config) title.push(f.config.task === "order" ? "Toàn bộ đơn hàng" : "Giác một sơ đồ", rotationLabels[f.config.rotation]);
  $("subtitle").textContent = title.join("  ·  ");
  renderState();
  renderBatch();
  message("jobError", f.error);
  const warnings = [...(f.plan?.warnings || [])];
  if (f.previous) warnings.unshift("Đang hiển thị phương án hợp lệ của lần tính trước.");
  message("warnings", warnings.join("\n"));
  $("exports").hidden = !f.plan;
  $("download").disabled = !f.plan;
  $("result").hidden = !f.plan;
  $("preview").hidden = !!f.plan;
  if (!f.plan) return preview();
  renderPlan();
}

// Fixed sheets and size-based orders share the picker, toolbar and file list.
// Keep their time and device settings separate when the selected file changes.
const settings = {
  sheet: { seconds: 110, parallel: 1, device: "cpu" },
  order: { seconds: 15, parallel: 1, device: "cpu" }
};
let machine = { gpu: false, cpus: 4 };
function configureSolver(initial = false) {
  const sheet = sheetMode();
  const previous = sheet ? settings.order : settings.sheet;
  const next = sheet ? settings.sheet : settings.order;
  if (!initial) for (const key of Object.keys(previous)) previous[key] = $(key).value;
  $("seconds").max = sheet ? 600 : info.max_seconds;
  $("parallel").max = sheet ? 64 : info.max_parallel;
  $("device").querySelector('[value="gpu"]').disabled = !(sheet ? machine.gpu : info.gpu);
  for (const key of Object.keys(next)) $(key).value = next[key];
}

const sheetStates = { queued: "Đang chờ", running: "Đang tính", done: "Hoàn tất", stopped: "Đã dừng", failed: "Lỗi" };
function sheetStatus(f) {
  const j = f.score;
  return j?.valid ? `${j.n}/${j.upper} · ${pct(j.utilization * 100)}` : sheetStates[j?.state] || "Tấm";
}

function drawSheet(f, output) {
  const { L, W, pieces } = f.input;
  const palette = ["#22d3ee","#34d399","#a78bfa","#fb923c","#f472b6","#facc15","#f87171","#38bdf8",
    "#a3e635","#818cf8","#2dd4bf","#fbbf24","#e879f9","#4ade80","#60a5fa","#fda4af"];
  const index = new Map(pieces.map((p, i) => [p.id, i]));
  const shapes = output.placements.map(p => {
    const i = index.get(p.piece_id);
    const fill = palette[i % palette.length];
    if (p.center) return `<circle cx="${+p.center[0]}" cy="${+p.center[1]}" r="${+pieces[i].radius}" fill="${fill}"/>`;
    return `<polygon points="${esc(polygon(p.vertices))}" fill="${fill}"/>`;
  }).join("");
  $("best").innerHTML = `<svg viewBox="0 0 ${L} ${W}" role="img" aria-label="Sơ đồ trên tấm vải">
    <g transform="translate(0 ${W}) scale(1 -1)"><rect width="${L}" height="${W}" fill="var(--sheet)"/>${shapes}</g></svg>`;
}

function renderSheet() {
  const f = current, j = f.score;
  const selected = selectedFiles(), busy = selected.filter(active);
  const valid = selected.filter(item => item.score?.valid);
  const batch = selected.length > 1;
  $("stopCurrent").hidden = $("preview").hidden = $("result").hidden = $("exports").hidden = true;
  $("run").disabled = previewOnly || !selected.length;
  $("run").hidden = !!busy.length;
  $("runLabel").textContent = batch ? `Chạy ${selected.length} tấm` : "Chạy";
  $("stop").hidden = !busy.length;
  $("stop").disabled = false;
  $("download").disabled = !valid.length;
  $("downloadLabel").textContent = batch ? "Tải ZIP" : "Xuất JSON";
  $("state").textContent = sheetStates[j?.state] || "";
  $("state").className = "status" + (j?.valid ? " good" : j?.state === "failed" ? " bad" : "");
  $("subtitle").textContent = `Tấm vải cố định · ${f.input.L} × ${f.input.W} mm · ${f.input.pieces.length} loại rập`;
  $("sheetConfig").textContent = j ? `${j.device.toUpperCase()} · ${rotationLabels[j.rotation]}` : "";
  message("warnings");
  message("jobError", f.error);
  message("optionError");
  message("progressText", busy.length ? `Đang xử lý ${busy.length} tấm` : "");
  $("progress").hidden = !busy.length;
  const left = sum(busy.map(item => Math.max(0, item.job.seconds - item.job.elapsed)));
  if (busy.length) $("progress").value = 1 - sum(busy.map(item => 1 - Math.min(item.job.elapsed / item.job.seconds, 1))) / selected.length;
  const eta = busy.length ? ` · Còn khoảng ${Math.ceil(left / Math.max(1, +$("parallel").value))} giây` : "";
  const done = selected.filter(item => item.score && !item.job).length;
  message("batch", batch ? `${done}/${selected.length} xong · ${valid.length} hợp lệ · ${sum(valid.map(item => item.score.n))} bộ · Vải thừa ${fmt(sum(valid.map(item => item.score.WA)) / 1e6, 3)} m²${eta}` : "");
  $("batch").lastRender = null;
  $("sheetMetrics").innerHTML = [
    ["Thời gian", j?.elapsed != null ? fmt(j.elapsed, 1) + " s" : "–"],
    ["Số bộ", j?.n != null ? `${j.n} / ${j.upper}` : "–"],
    ["Hiệu suất", j?.valid ? pct(j.utilization * 100) : "–"],
    ["Vải thừa", j?.valid ? fmt(j.WA / 1e6, 3) + " m²" : "–"],
    ["Kiểm tra", j?.valid == null ? "–" : j.valid ? "Hợp lệ" : "Lỗi"]
  ].map(([name, value]) => `<div class="metric"><span>${name}</span><strong>${value}</strong></div>`).join("");
  const key = j?.valid ? f.key + ":" + j.n : null;
  const view = $("best");
  if (view.key === key) return;
  view.key = key;
  view.textContent = key ? "Đang tải sơ đồ…" : "Chưa có sơ đồ hợp lệ";
  if (!key) return;
  fetch("/output.json?name=" + encodeURIComponent(f.name))
    .then(response => response.json())
    .then(output => { if (view.key === key) drawSheet(f, output); })
    .catch(() => {
      if (view.key === key) {
        view.key = null;
        view.textContent = "Không tải được sơ đồ.";
      }
    });
}

async function runSheets(selected) {
  const query = new URLSearchParams({ time: $("seconds").value });
  for (const id of ["threads", "parallel", "device", "rotation"]) query.set(id, $(id).value);
  try {
    $("run").disabled = true;
    const body = Object.fromEntries(selected.map(f => [f.name, f.input]));
    const response = await fetch("/run?" + query, { method: "POST", body: JSON.stringify(body) });
    if (!response.ok) throw Error((await response.json()).error);
    for (const f of selected) {
      f.error = null;
      f.job = newJob(+query.get("time"));
      f.score = { state: "queued", device: query.get("device"), rotation: query.get("rotation") };
    }
    renderFiles();
    renderOptions();
    refreshSheets();
  } catch (error) {
    renderOptions();
    message("optionError", error.message);
  }
}

let pollingSheets = false, sheetTimer;
async function refreshSheets() {
  if (pollingSheets) return;
  clearTimeout(sheetTimer);
  pollingSheets = true;
  try {
    const pending = [...files.values()].filter(f => f.sheet && f.job);
    const { jobs } = await (await fetch("/status")).json();
    for (const f of pending) {
      const j = jobs[f.name];
      if (!j) { f.error = "Máy chủ không còn tác vụ này."; f.job = null; continue; }
      f.score = j;
      f.job.elapsed = j.elapsed || 0;
      if (j.state !== "queued" && j.state !== "running") f.job = null;
    }
    renderFiles();
    if (sheetMode()) renderSheet();
  } catch (error) {
    message("optionError", error.message);
  } finally {
    pollingSheets = false;
    if ([...files.values()].some(f => f.sheet && f.job)) sheetTimer = setTimeout(refreshSheets, 1000);
  }
}

async function stopSheets() {
  const q = new URLSearchParams();
  for (const f of selectedFiles().filter(active)) q.append("name", f.name);
  if (!q.size) return;
  await fetch("/stop?" + q, { method: "POST", body: "{}" });
  refreshSheets();
}

async function downloadSheets() {
  const names = selectedFiles().map(f => f.name);
  const batch = names.length > 1;
  const response = batch ? await fetch("/outputs.zip", { method: "POST", body: JSON.stringify(names) })
    : await fetch("/output.json?name=" + encodeURIComponent(names[0]));
  if (!response.ok) return message("jobError", "Không tải được kết quả.");
  saveFile(batch ? "submissions.zip" : fileStem(names[0]) + "_output.json", await response.blob(),
    batch ? "application/zip" : "application/json");
}

function choiceLabel(f, index) {
  return index === -1 ? "Đã chỉnh sửa" : f.config.task === "marker" && f.plan.candidates.length === 1 ?
    "Giác một sơ đồ" : `Phương án ${index + 1}`;
}
function renderChoices(f) {
  const options = f.plan.candidates.map((c, i) => [c, i]);
  if (f.custom) options.push([f.custom, -1]);
  const best = f.custom?.score.utilization_pct > f.plan.candidates[f.plan.best].score.utilization_pct ? -1 : f.plan.best;
  $("choices").hidden = options.length < 2;
  $("choices").innerHTML = options.map(([c, index]) =>
    `<button class="choice" data-choice="${index}" aria-pressed="${f.choice === index}">
      <span class="row">${choiceLabel(f, index)}
        ${index === best ? `<span class="best">${icon("check")}Tốt nhất</span>` : ""}
      </span>
      <span class="row"><strong>${pct(c.score.utilization_pct)}</strong><small>${meters(c.score.length_mm)}</small></span>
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
  return [
    ["Hiệu suất", fmt(s.utilization_pct, 3), "%"],
    ["Tổng vải", fmt(s.length_mm / 1000, 3), "m"],
    ["Vải thừa", fmt(s.waste_m, 3), "m"],
    ["Sơ đồ / bàn trải", `${s.marker_count} / ${s.spread_count}`, ""],
    ["Thời gian", fmt(elapsed / 60, 3), "phút"]
  ].map(([name, value, unit]) =>
    `<div class="metric"><span>${name}</span><strong>${value} <small>${unit}</small></strong></div>`
  ).join("");
}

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

function planTable(score, markerIndex = null) {
  const rows = score.markers.map((m, i) => {
    const selected = i === markerIndex;
    const mark = `SĐ ${m.marker_id}`;
    return `<tr ${markerIndex === null ? "" : `data-marker="${i}" class="${selected ? "selected" : ""}"`}>
      <td>${markerIndex === null ? mark : `<button class="link" aria-pressed="${selected}">${mark}</button>`}</td>
      ${sizes.map(s => `<td>${m.mix[s] || "–"}</td>`).join("")}
      <td>${m.spreads.length}</td><td class="layers">${layersOf(m.spreads)}</td>
      <td>${fmt(m.layers)}</td><td>${fmt(m.length_mm / 1000, 4)}</td>
      <td>${pct(m.utilization_pct)}</td><td>${fmt(m.layers * m.length_mm / 1000, 3)}</td></tr>`;
  });
  return `<table><thead><tr><th>Sơ đồ</th><th>S</th><th>M</th><th>L</th><th>XL</th><th>Bàn</th>
    <th>Lớp từng bàn</th><th>Số lớp</th><th>Dài (m)</th><th>Hiệu suất</th><th>Vải (m)</th>
    </tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

function sizeTable(f, score) {
  const full = f.config.task === "order";
  const rows = sizes.filter(s => score.produced[s]).map(s =>
    `<tr><td>${chip(s)}</td>${full ? `<td>${fmt(f.input.order[s] || 0)}</td>` : ""}
     <td>${fmt(score.produced[s])}</td><td>${fmt(score.per_size_m[s], 5)}</td></tr>`);
  return `<table><thead><tr><th>Cỡ</th>${full ? "<th>Đặt hàng</th>" : ""}
    <th>${full ? "Cắt được" : "Số bộ"}</th><th>Định mức (m/sản phẩm)</th></tr></thead>
    <tbody>${rows.join("")}
    <tr><td><strong>Tổng / Bình quân</strong></td>${full ? `<td>${fmt(count(f.input.order))}</td>` : ""}
    <td>${fmt(score.products)}</td><td><strong>${fmt(score.average_m, 5)}</strong></td></tr></tbody></table>`;
}

function limitsInfo(f, candidate) {
  const limits = candidate.limits || f.plan.limits;
  const names = ["lớp/bàn", "bộ/sơ đồ", "mm bàn cắt"];
  return "<strong>Giới hạn áp dụng</strong> " + limitKeys.map((key, i) => {
    const value = limits[key];
    return `<span>${fmt(value, Number.isInteger(value) ? 0 : 3)} ${names[i]}
      <span class="override">${f.config.limits[key] == null ? "(đề xuất)" : "(nhập tay)"}</span></span>`;
  }).join(" ");
}

function renderPlan() {
  const f = current;
  const candidate = getCandidate(f);
  const score = candidate.score;
  renderChoices(f);
  showRecommendations();
  $("metrics").innerHTML = metrics(f, candidate);
  $("tableTitle").textContent = f.config.task === "order" ? "Kế hoạch cắt" : "Phối cỡ một lớp";
  $("first").textContent = `Có kết quả đầu tiên sau ${fmt(f.first, 2)} giây`;
  $("table").innerHTML = planTable(score, f.marker);
  $("sizes").innerHTML = sizeTable(f, score);
  $("limits").innerHTML = limitsInfo(f, candidate);
  $("marker").replaceChildren(...score.markers.map((m, i) => new Option(`Sơ đồ ${m.marker_id}`, i)));
  $("edit").disabled = active(f);
  $("edit").title = active(f) ? "Dừng tối ưu để chỉnh tay" : "Di chuyển, khóa hoặc giác lại";
  showMarker(f.marker);
}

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
const partLabel = p => `Bộ ${p.pl.set_id} · ${p.pl.size} · ${p.pl.piece_id} #${p.copy+1} · ${p.angle}°`;

// Choose an interior horizontal chord, including for narrow concave pieces
// whose bounding box centre lies in a notch. This only positions the glyph.
function arrow(points, angle) {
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
  if (!width) return "";
  const scale = Math.min(width * .56, box.h * .9, 92);
  return `<path transform="translate(${x} ${y}) scale(${angle === 180 ? -scale : scale} ${scale})"
    fill="#332a22" opacity=".74" pointer-events="none" d="M-.5 -.065H.12V-.22L.5 0 .12 .22V.065H-.5Z"/>`;
}
function sheet(parts, length, W, physical = false) {
  const geometry = parts.map(part => {
    if (part.removed) return "";
    const { pl } = part;
    return `<g class="part${part.pinned ? " pinned" : ""}" data-part="${part.index}" data-set="${pl.set_id}">
      <title>${esc(partLabel(part))}</title>
      <polygon fill="${tints[pl.size]}" stroke="#4e4438" stroke-width=".75" stroke-linejoin="round"
        vector-effect="non-scaling-stroke" points="${polygon(pl.vertices)}"/>
      ${arrow(pl.vertices, part.angle)}
    </g>`;
  }).join("");
  const dimensions = physical ? `width="${length}mm" height="${W}mm"` : "";
  return `<svg xmlns="http://www.w3.org/2000/svg" ${dimensions} viewBox="0 0 ${length} ${W}" role="img" aria-label="Sơ đồ giác khổ ${W} mm">
    <rect width="${length}" height="${W}" fill="#fffdf9" stroke="#ab9e8b" vector-effect="non-scaling-stroke"/>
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
      if (button) this.zoom(+button.dataset.zoom);
    };
    node.onwheel = e => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      this.zoom(e.deltaY < 0 ? 1.25 : .8, this.coords(e, this.svg));
    };
    node.onpointerdown = e => this.startPointer(e);
    node.onpointermove = e => this.movePointer(e);
    node.onpointerup = e => this.endPointer(e);
    node.onpointercancel = () => this.cancelPointer();
  }
  draw(parts, length, W, retain = false) {
    this.cancelPointer();
    this.node.innerHTML = sheet(parts, length, W);
    this.parts = parts;
    this.length = length;
    this.W = W;
    this.svg = this.node.querySelector("svg");
    this.fabric = this.node.querySelector(".fabric");
    if (!retain) this.x = this.y = 0;
    this.zoom(retain ? 1 : 0);
  }
  zoom(multiplier, centre) {
    if (!this.svg || this.drag) return;
    const scale = this.scale || 1;
    this.scale = multiplier ? Math.max(1, Math.min(32, multiplier * scale)) : 1;
    const target = centre || { x: this.x + this.length / (2*scale), y: this.y + this.W / (2*scale) };
    this.viewport(target.x - (target.x - this.x) * scale / this.scale,
                  target.y - (target.y - this.y) * scale / this.scale);
    this.tools.querySelector(".fit").textContent = Math.round(this.scale * 100) + "%";
    this.svg.classList.toggle("zoomed", this.scale > 1);
  }
  viewport(x, y) {
    const width = this.length / this.scale, height = this.W / this.scale;
    this.x = Math.min(this.length - width, Math.max(0, x));
    this.y = Math.min(this.W - height, Math.max(0, y));
    this.svg.setAttribute("viewBox", `${this.x} ${this.y} ${width} ${height}`);
  }
  coords(event, node = this.fabric) {
    return new DOMPoint(event.clientX, event.clientY).matrixTransform(node.getScreenCTM().inverse());
  }
  startPointer(event) {
    if (event.button || this.drag || !this.svg) return;
    const group = event.target.closest("[data-part]");
    const part = group && this.parts.find(p => p.index === Number(group.dataset.part));
    const move = part && this.onMove && !part.pinned && !this.frozen;
    if (!move && this.scale === 1 && !part) return;
    this.node.setPointerCapture(event.pointerId);
    this.drag = { id: event.pointerId, origin: this.coords(event), part, group, move,
                  clientX: event.clientX, clientY: event.clientY };
    if (part) this.onSelect?.(part);
  }
  movePointer(event) {
    if (!this.drag) {
      const group = event.target.closest("[data-part]");
      if (group) this.onHover?.(this.parts.find(p => p.index === Number(group.dataset.part)));
      return;
    }
    const d = this.drag;
    if (d.id !== event.pointerId) return;
    if (!d.moved && Math.hypot(event.clientX - d.clientX, event.clientY - d.clientY) < 2) return;
    d.moved = true;
    const pos = this.coords(event);
    const dx = pos.x - d.origin.x, dy = pos.y - d.origin.y;
    if (d.move) {
      d.delta = this.clamp(d.part, dx, dy);
      d.group.setAttribute("transform", `translate(${d.delta.x} ${d.delta.y})`);
    } else {
      this.viewport(this.x - dx, this.y + dy);
    }
  }
  endPointer(event) {
    const d = this.drag;
    if (!d || d.id !== event.pointerId) return;
    this.cancelPointer();
    if (d.delta) this.onMove(d.part, d.delta);
    else if (!d.moved && d.part) this.onClick?.(d.part);
  }
  cancelPointer() {
    if (this.drag?.delta) this.drag.group.removeAttribute("transform");
    if (this.drag && this.node.hasPointerCapture(this.drag.id)) this.node.releasePointerCapture(this.drag.id);
    this.drag = null;
  }
}

const mainView = new SheetView($("view"), $("zoomButtons"));
mainView.onHover = p => { if (p) $("hover").textContent = partLabel(p); };
const hint = "→ 0°    ← 180°";
$("view").onpointerleave = () => $("hover").textContent = hint;

function showMarker(index) {
  const f = current;
  f.marker = index;
  const { result, score } = getCandidate(f);
  const marker = score.markers[index];
  $("marker").value = String(index);
  $("markerInfo").innerHTML = `<span>${meters(marker.length_mm)}</span><strong>${pct(marker.utilization_pct)}</strong>
    <span>${count(marker.mix)} bộ × ${marker.layers} lớp</span>`;
  $("legend").innerHTML = sizes.filter(size => marker.mix[size]).map(size =>
    `<span class="chip">${chip(size)} × ${marker.mix[size]}</span>`).join("");
  $("hover").textContent = hint;
  $("table").querySelectorAll("[data-marker]").forEach(row => {
    const selected = Number(row.dataset.marker) === index;
    row.classList.toggle("selected", selected);
    row.querySelector("button").setAttribute("aria-pressed", selected);
  });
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
    new Option(`Bộ ${id} · ${s.size} · ${s.pieces}/${expected[s.size]} mảnh`, id));
  $("showSet").replaceChildren(new Option(`Tất cả ${sets.size} bộ`, ""), ...options);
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
  return label(name).replace(/[/\\:*?"<>|\u0000-\u001f]/g, "_").slice(0, 110) || "don-hang";
}
function exportName(f, extension, suffix = "") {
  const name = fileStem(f.name);
  const mode = f.config.task === "order" ? "ke-hoach-cat" : "so-do";
  const choice = f.choice === -1 ? "chinh-sua" : `phuong-an-${f.choice+1}`;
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
$("download").onclick = () => {
  if (sheetMode()) return downloadSheets();
  saveFile(exportName(current, "json"), submission(getCandidate(current).result), "application/json");
};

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
  saveFile(exportName(f, "svg", "-so-do-" + m.marker_id), svg, "image/svg+xml;charset=utf-8");
};

function report(f) {
  const candidate = getCandidate(f);
  const { result, score } = candidate;
  const drawings = score.markers.map(m =>
    `<figure><figcaption><b>Sơ đồ ${m.marker_id}</b> · ${meters(m.length_mm)} · ${m.layers} lớp · ${pct(m.utilization_pct)}</figcaption>
      ${sheet(markerParts(result, score.angles, m.marker_id), m.length_mm, f.input.W)}
    </figure>`).join("");
  return `<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resonance · ${esc(label(f.name))}</title>
<style>
  *{box-sizing:border-box;print-color-adjust:exact;-webkit-print-color-adjust:exact}
  body{font:14px/1.5 system-ui,sans-serif;color:#30291f;margin:2em auto;max-width:1100px;padding:0 20px;font-variant-numeric:tabular-nums}
  h1{font-size:1.75em;overflow-wrap:anywhere}h2{font-size:1.2em;margin:1.5em 0 .4em;break-after:avoid}
  .metrics{display:flex;flex-wrap:wrap;background:#f6f0e6;padding:12px;gap:12px;justify-content:space-between}
  .metric{display:grid;gap:4px}.metric strong{font-size:1.35em}.metric small{font-size:.75em}
  .limits{display:flex;flex-wrap:wrap;gap:8px 16px;margin:12px 0}
  table{border-collapse:collapse;min-width:100%;font-size:.93em}th,td{padding:8px;text-align:right;border-bottom:1px solid #dad4cb}
  .layers{max-width:180px}th{background:#f6f0e6}th:first-child,td:first-child{text-align:left}
  figure,tr{break-inside:avoid}figure{margin:1.5em 0}svg{width:100%;max-height:360px}figcaption{margin:0 0 .6em}
  .chip{padding-right:8px}.swatch{display:inline-block;height:10px;width:10px;margin-right:4px;border-radius:2px}
  footer{border-top:1px solid #ddd;color:#544b41;padding:12px 0}p,footer{overflow-wrap:anywhere}
  @page{size:A4 landscape;margin:12mm}
  @media print{body{font-size:10pt;margin:0;padding:0}svg{max-height:126mm}}
</style></head><body>
<header>Resonance · ${f.config.task === "order" ? "Kế hoạch cắt" : "Giác một sơ đồ"} · ${choiceLabel(f, f.choice)}</header>
<h1>${esc(label(f.name))}</h1>
<p>${fmt(score.products)} sản phẩm · Khổ vải ${mmText(f.input.W)} mm · ${rotationLabels[f.config.rotation]} · Đã kiểm tra hợp lệ</p>
<div class="metrics">${metrics(f, candidate)}</div>
<div class="limits">${limitsInfo(f, candidate)}</div>
<h2>Phối cỡ và bàn trải</h2>
${planTable(score)}
<h2>Định mức vải theo cỡ</h2>
${sizeTable(f, score)}
<h2>Bản vẽ sơ đồ</h2>
<p>${sizes.filter(s => score.produced[s]).map(chip).join(" ")} · → 0° · ← 180° · Gốc ở dưới trái · Kích thước bản in phụ thuộc khổ giấy.</p>
${drawings}
<footer>Tổng lượng vải tính trên tất cả các lớp. Định mức vải được phân bổ theo diện tích rập từng cỡ trên mỗi sơ đồ. Có kết quả hợp lệ đầu tiên sau ${fmt(f.first, 2)} giây.</footer>
</body></html>`;
}
$("report").onclick = () => saveFile(exportName(current, "html"), report(current), "text/html;charset=utf-8");

async function initialize() {
  if (previewOnly) return;
  try {
    [info, machine] = await Promise.all([api("info"), fetch("/status").then(r => r.json())]);
    settings.sheet.parallel = Math.min(64, Math.max(1, Math.floor(machine.cpus / 4)));
    settings.sheet.device = machine.gpu ? "gpu" : "cpu";
    settings.order.parallel = info.max_parallel;
    settings.order.seconds = Math.min(info.max_seconds, 15);
    configureSolver(true);
  } catch (e) {
    message("fileError", `Không tải được cấu hình máy chủ. ${e.message}`);
  }
}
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
    this.free = file.config.rotation === "free";
    this.lockedElsewhere = (this.base.constraints || []).filter(r => r.marker_id !== this.id);
    this.parts = this.load(this.base, this.base.constraints || []);
    this.selected = this.parts.find(p => p.index === partIndex) || this.parts[0];
    this.history = [];
    this.elapsed = this.base.elapsed ?? file.elapsed;
    this.revision = 0;
    this.score = this.base.score;
    this.job = null;
    this.dragLimit = this.limits.max_length_mm ?? Infinity;
    $("editorTitle").textContent = `Chỉnh sửa sơ đồ ${this.id}`;
    $("editor").showModal();
    message("editError");
    this.draw(false);
    this.showScore();
  }
  load(candidate, locks) {
    const byKey = new Map(locks.map(r => [constraintsKey(r), r]));
    return markerParts(candidate.result, candidate.score.angles, this.id).map(part => {
      const rule = byKey.get(part.key);
      return { ...part, pinned: rule?.x != null, fixedAngle: !!rule, removed: false };
    });
  }
  payload() {
    const { input, config } = this.file;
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
  draw(retain = true) {
    let length = this.marker.length_mm;
    for (const part of this.parts) {
      const box = bounds(part.pl.vertices);
      length = Math.max(length, box.x + box.w);
    }
    editView.draw(this.parts, length, this.W, retain);
    $("part").replaceChildren(...this.parts.map(p => {
      const prefix = p.removed ? "Thiếu · " : p.pinned ? "Đã khóa · " : "";
      return new Option(prefix + partLabel(p), p.index);
    }));
    this.select(this.selected);
    $("lockCount").textContent = `Đã khóa ${this.parts.filter(p => p.pinned).length} mảnh`;
    $("editSummary").textContent = `${rotationLabels[this.file.config.rotation]} · Khổ vải ${mmText(this.W)} mm`;
  }
  select(part) {
    this.selected = part;
    const box = bounds(part.pl.vertices);
    $("part").value = String(part.index);
    $("posX").value = +box.x.toFixed(6);
    $("posY").value = +box.y.toFixed(6);
    $("pin").checked = part.pinned;
    $("angle").options[0].textContent = this.free ? `Tự động · ${part.angle}°` : `Theo chế độ · ${part.angle}°`;
    $("angle").value = this.free && part.fixedAngle ? String(part.angle) : "auto";
    $("detach").textContent = part.removed ? "Đặt lại" : "Gỡ tạm";
    editView.svg.querySelector(".selected")?.classList.remove("selected");
    editView.svg.querySelector(`[data-part="${part.index}"]`)?.classList.add("selected");
    this.buttons();
  }
  buttons() {
    const busy = !!this.job;
    const part = this.selected;
    const frozen = busy || part.pinned || part.removed;
    $("angle").disabled = frozen || !this.free;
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
  }
  showScore() {
    if (this.score?.valid) {
      const marker = this.score.markers.find(m => m.marker_id === this.id);
      message("editScore", `Hợp lệ · ${meters(marker.length_mm)} · ${pct(marker.utilization_pct)} · ${this.parts.length} mảnh`);
      message("editError");
    } else {
      message("editScore");
      message("editError", this.score.errors.slice(0, 4).join("\n"));
    }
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
      message("editError", `Thiếu ${missing.length} mảnh rập. Chọn mảnh còn thiếu rồi bấm Đặt lại.\n` +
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
    this.replace(this.parts.map(p => p.key === part.key ? part : p), part.key);
  }
  remember() {
    this.history.push({ parts: this.parts, key: this.selected.key });
    if (this.history.length > 40) this.history.shift();
  }
  undo() {
    if (this.job || !this.history.length) return;
    const previous = this.history.pop();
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
    if (this.job || part.removed || part.pinned || (!delta.x && !delta.y)) return;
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
    if (!this.free || p.removed || p.pinned) return;
    if (value === "auto") return this.change({ ...p, fixedAngle: false });
    const angle = +value;
    if (p.angle === angle) return this.change({ ...p, fixedAngle: true });
    const box = bounds(p.pl.vertices);
    const vertices = p.pl.vertices.map(([x,y]) => [2 * box.x + box.w - x, 2 * box.y + box.h - y]);
    this.change({ ...p, angle, fixedAngle: true, pl: { ...p.pl, vertices } });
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
    this.file.custom = {
      name: "Đã chỉnh sửa", score: this.score, result: this.result(), limits,
      elapsed: this.elapsed, constraints: this.payload().constraints
    };
    this.file.choice = -1;
    closeEditor();
    renderPlan();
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
