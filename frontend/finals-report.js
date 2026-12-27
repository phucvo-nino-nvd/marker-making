"use strict";

// A report is a snapshot of the selected, checked candidate. Keep all styles,
// images and geometry in the download so it can be printed offline.
function rpHeader(f, score) {
  const { emblem, wordmark } = window.reportImages || {};
  const logo = [emblem, wordmark].every(src => src?.startsWith("data:image/"))
    ? `<img class="emblem" src="${esc(emblem)}" alt=""><img class="wordmark" src="${esc(wordmark)}" alt="Resonance">`
    : "RESONANCE";
  const now = new Date();
  const created = `${now.toLocaleTimeString("vi-VN")} · ${now.toLocaleDateString("vi-VN")}`;
  const title = f.config.task === "order" ? "Kế hoạch cắt" : "Giác một sơ đồ";
  const highlights = [
    ["Hiệu suất toàn bộ", pct(score.utilization_pct)],
    ["Tổng lượng vải", meters(score.length_mm)],
    ["Vải thừa", `${fmt(score.waste_m, 3)} m`],
    ["Định mức bình quân", `${fmt(score.average_m, 5)} m/sp`],
    ["Sơ đồ / bàn trải", `${fmt(score.marker_count)} / ${fmt(score.spread_count)}`]
  ];
  return `<header>
    <div class="brand">${logo}</div>
    <div class="identity"><p>${title} · ${esc(choiceLabel(f, f.choice))}</p><h1>${esc(label(f.name))}</h1></div>
    <div class="stamp"><strong>${rotationOf(f) === "any" ? "Ngoài đề thi, không dùng để nộp" : "✓ Đã kiểm tra hợp lệ"}</strong><p>Lập lúc ${esc(created)}</p></div>
  </header>
  <dl>${highlights.map(([name, value]) => `<div><dt>${name}</dt><dd>${value}</dd></div>`).join("")}</dl>`;
}

function rpLimits(f, candidate) {
  const limits = candidate.limits || f.plan.limits;
  const names = ["Số lớp trên mỗi bàn", "Số bộ trên mỗi sơ đồ", "Chiều dài bàn cắt"];
  const rows = limitKeys.map((key, i) => `<tr>
    <th scope="row">${names[i]}</th>
    <td>${key === "max_length_mm" ? esc(mmText(limits[key])) + " mm" : fmt(limits[key])}</td>
    <td>${f.config.limits[key] == null ? "đề xuất" : "nhập tay"}</td>
  </tr>`);
  return `<section><h2>Giới hạn áp dụng</h2>
    <table><thead><tr><th>Thông số</th><th>Tối đa</th><th>Nguồn</th></tr></thead>
      <tbody>${rows.join("")}</tbody>
    </table>
    <p>Khổ vải <b>${esc(mmText(f.input.W))} mm</b> · ${esc(rotationLabels[rotationOf(f, candidate)])}</p>
  </section>`;
}

function rpAngles(angles) {
  if (!Array.isArray(angles) || !angles.length) return "";
  return `<p class="angles"><b>Góc xoay đã đặt</b> ${angles.map(rule =>
    `<span>Cỡ ${esc(rule.size)} · ${esc(rule.piece_id)} · ${esc(degrees(rule.angle))}</span>`
  ).join(" &nbsp; / &nbsp; ")}</p>`;
}

function rpSizes(f, score) {
  const full = f.config.task === "order";
  // A trial cuts one layer against the requested or suggested mix, not the order.
  const target = full ? f.input.order : f.config.mix || score.markers[0].mix;
  const quantities = (name, values) => `<tr><th scope="row">${name}</th>
    ${sizes.map(s => `<td>${fmt(values[s] || 0)}</td>`).join("")}<td>${fmt(count(values))}</td></tr>`;
  const difference = Object.fromEntries(sizes.map(s => [s, (score.produced[s] || 0) - (target[s] || 0)]));
  return `<section><h2>${full ? "Đối chiếu đơn hàng" : "Đối chiếu phối cỡ một lớp"}</h2>
    <table class="sizes"><thead><tr><th>Sản phẩm</th>${sizes.map(s => `<th>${chip(s)}</th>`).join("")}
      <th>Tổng</th></tr></thead><tbody>
      ${quantities("Đặt hàng", f.input.order)}
      ${full ? "" : quantities(f.config.mix ? "Phối cỡ nhập tay" : "Phối cỡ đề xuất", target)}
      ${quantities("Cắt được", score.produced)}
      ${quantities("Chênh lệch", difference)}
      <tr><th scope="row">Định mức từng cỡ (m/sp)</th>
        ${sizes.map(s => `<td>${fmt(score.per_size_m[s], 5)}</td>`).join("")}<td>–</td></tr>
    </tbody></table></section>`;
}

function rpPlan(score) {
  const rows = score.markers.map(m => `<tr>
    <th scope="row">SĐ ${esc(m.marker_id)}</th>
    ${sizes.map(s => `<td>${fmt(m.mix[s] || 0)}</td>`).join("")}
    <td>${fmt(m.spreads.length)}</td><td class="layers">${esc(layersOf(m.spreads))}</td>
    <td>${fmt(m.layers)}</td><td>${fmt(m.length_mm / 1000, 4)}</td>
    <td>${pct(m.utilization_pct)}</td><td>${fmt(m.layers * m.length_mm / 1000, 3)}</td></tr>`);
  return `<section><h2>Phối cỡ và bàn trải</h2>
    <div class="scroll"><table><thead><tr><th>Sơ đồ</th>
      ${sizes.map(s => `<th>Bộ ${s}</th>`).join("")}
      <th>Số bàn</th><th>Lớp từng bàn</th><th>Tổng lớp</th><th>Dài (m)</th><th>Hiệu suất</th><th>Vải (m)</th>
    </tr></thead><tbody>${rows.join("")}
    <tr class="total"><th scope="row">Tổng</th>
      ${sizes.map(s => `<td>${fmt(sum(score.markers.map(m => m.mix[s] || 0)))}</td>`).join("")}
      <td>${fmt(score.spread_count)}</td><td>–</td><td>${fmt(sum(score.markers.map(m => m.layers)))}</td>
      <td>${fmt(sum(score.markers.map(m => m.length_mm)) / 1000, 4)}</td>
      <td>${pct(score.utilization_pct)}</td><td>${fmt(score.length_mm / 1000, 3)}</td>
    </tr></tbody></table></div>
    <p>${esc(areaDetail(score))}</p>
  </section>`;
}

function rpComparison(f) {
  const choices = f.plan.candidates.map((c, i) => [c.score, i]);
  if (f.custom) choices.push([f.custom.score, -1]);
  const rows = choices.map(([s, i]) => `<tr${i === f.choice ? ' class="selected"' : ""}>
    <th scope="row">${esc(choiceLabel(f, i))}${i === f.choice ? ' <span class="flag">Bản xuất</span>' : ""}</th>
    <td>${fmt(s.marker_count)}</td><td>${fmt(s.spread_count)}</td><td>${fmt(s.length_mm / 1000, 3)}</td>
    <td>${fmt(s.average_m, 5)}</td><td>${fmt(s.waste_m, 3)}</td><td>${pct(s.utilization_pct)}</td></tr>`);
  return `<section class="comparison"><h2>So sánh phương án</h2>
    <div class="scroll"><table><thead><tr><th>Phương án</th><th>Sơ đồ</th><th>Bàn trải</th><th>Tổng vải (m)</th>
      <th>Bình quân (m/sp)</th><th>Vải thừa (m)</th><th>Hiệu suất</th></tr></thead>
      <tbody>${rows.join("")}</tbody></table></div></section>`;
}

function rpIndicators(f, candidate) {
  const s = candidate.score;
  const elapsed = candidate.elapsed ?? f.elapsed;
  const byMarker = value => s.markers.map(m =>
    `<span>SĐ ${esc(m.marker_id)} · ${value(m)}</span>`).join(" &nbsp; ");
  const rates = sizes.filter(size => s.produced[size]).map(size =>
    `<span>${size} · ${fmt(s.per_size_m[size], 5)}</span>`).join(" &nbsp; ");
  const rows = [
    ["Số lượng sơ đồ", `${fmt(s.marker_count)} sơ đồ`, "Đếm các sơ đồ khác nhau trong phương án."],
    ["Số bàn trải", `${fmt(s.spread_count)} bàn`, "Cộng số lần trải vải của mọi sơ đồ."],
    ["Chiều dài từng sơ đồ", byMarker(m => `${fmt(m.length_mm / 1000, 4)} m`),
      "Đo từ gốc bên trái đến đỉnh xa nhất theo chiều dài vải."],
    ["Hiệu suất giác từng sơ đồ", byMarker(m => pct(m.utilization_pct)),
      "Diện tích chi tiết ÷ (chiều dài sơ đồ × khổ vải) × 100."],
    ["Tổng lượng vải sử dụng", meters(s.length_mm), "Nhân chiều dài mỗi sơ đồ với số lớp rồi cộng lại."],
    ["Định mức bình quân và từng cỡ", `${fmt(s.average_m, 5)} m/sản phẩm<br>${rates}`,
      "Tổng vải ÷ số sản phẩm. Chia vải từng sơ đồ theo tỷ lệ diện tích chi tiết của mỗi cỡ, rồi lấy tổng vải mỗi cỡ chia cho số sản phẩm cùng cỡ."],
    ["Lượng vải thừa", `${fmt(s.waste_m, 3)} m`, "Diện tích ngoài chi tiết trên mọi lớp ÷ khổ vải, quy ra mét."],
    ["Thời gian xử lý", `${fmt(elapsed / 60, 3)} phút`,
      `Từ lúc bấm tính đến khi có kết quả. Kết quả hợp lệ đầu tiên sau ${fmt(f.first, 2)} giây.`]
  ];
  return `<section class="indicators">
    <p>${esc(label(f.name))} · ${esc(choiceLabel(f, f.choice))} · Khổ ${esc(mmText(f.input.W))} mm</p>
    <h2>Bảng chỉ tiêu</h2><div class="scroll">
    <table><thead><tr><th>STT</th><th>Chỉ tiêu</th><th>Giá trị</th><th>Cách tính</th></tr></thead>
    <tbody>${rows.map(([name, value, formula], i) => `<tr>
      <td>${i+1}</td><th scope="row">${name}</th><td>${value}</td><td>${formula}</td>
    </tr>`).join("")}</tbody></table></div></section>`;
}

// Major divisions use the 1, 2, 5 series so both short trials and long
// production markers have usable scales. The final label is the actual length.
function rpRuler(length, aspect) {
  const metres = length / 1000;
  const width = Math.min(1030, 205 * aspect);
  const target = metres / Math.min(12, Math.max(2, width / 45));
  const unit = 10 ** Math.floor(Math.log10(target));
  const step = [1, 2, 5, 10].find(n => n * unit >= target) * unit;
  const ticks = [];
  for (let i = 1; i * step / 5 < metres; i++) {
    const position = i * step / 5;
    const number = i % 5 === 0 && (1 - position / metres) * width > 65;
    ticks.push(`<i style="left:${100 * position / metres}%">${number ? `<span>${mmText(position)}</span>` : ""}</i>`);
  }
  return `<div class="ruler${width > 420 ? " wide" : ""}"><b>0</b>${ticks.join("")}<b>${fmt(metres, 4)} m</b></div>`;
}

// On a monochrome printer the size colours become similar shades of grey.
// Match the swatches to the SVG hatching, keeping size M as a solid fill.
function rpPatterns(width) {
  const pitch = width / 36;
  const lines = { S: 45, L: 90, XL: 135 };
  return `<svg class="patterns" aria-hidden="true" width="0" height="0"><defs>
    ${Object.entries(lines).map(([s, angle]) => `<pattern id="size-${s}" width="${pitch}" height="${pitch}"
      patternUnits="userSpaceOnUse" patternTransform="rotate(${angle})" viewBox="0 0 10 10">
      <rect width="10" height="10" fill="${tints[s]}"/>
      <path d="M5 0V10" stroke="#010515" stroke-opacity=".36"/>
    </pattern>`).join("")}
  </defs></svg>
  <style>${Object.entries(lines).map(([s, angle]) => `
    .mixed polygon[fill="${tints[s]}"] {fill:url(#size-${s})}
    .mixed .key-${s} .swatch::after {content:""; display:block; height:100%;
      background:repeating-linear-gradient(${90 - angle}deg, #01051577 0 1px, transparent 1px 4px)}
  `).join("")}</style>`;
}

function rpDrawings(f, { score, result }) {
  const width = f.input.W;
  return score.markers.map(m => {
    const parts = markerParts(result, score.angles, m.marker_id);
    const present = sizes.filter(s => m.mix[s]);
    const legend = present.map(s => `<span class="key-${s}">${chip(s)} × ${fmt(m.mix[s])}</span>`).join("");
    const aspect = m.length_mm / width;
    return `<div class="${present.length > 1 ? "mixed" : ""}" style="--ratio:${aspect}"><figure>
      <figcaption><div><strong>Sơ đồ ${esc(m.marker_id)}</strong>
        <span>${fmt(m.layers)} lớp</span><b>${pct(m.utilization_pct)}</b></div>
        <div><span class="legend">${legend}</span><span>${rotationOf(f) === "any" ? "Mũi tên chỉ chiều 0° của rập" : "→ 0° &nbsp; ← 180°"}</span></div>
      </figcaption>
      <div class="drawing">
        ${sheet(parts, m.length_mm, width)}
        ${rpRuler(m.length_mm, aspect)}
      </div>
    </figure></div>`;
  }).join("");
}

function rpStyle(f) {
  // A printed page can be separated from the cover. Encode the reference as
  // CSS escapes because HTML entities are not decoded inside a style element.
  const name = label(f.name);
  const ref = `${name.length > 60 ? name.slice(0, 60) + "…" : name} · ${choiceLabel(f, f.choice)}`;
  const pageRef = Array.from(ref, ch => "\\" + ch.codePointAt(0).toString(16)).join(" ");
  return `<style>
    * {box-sizing:border-box; print-color-adjust:exact; -webkit-print-color-adjust:exact}
    html {background:#e9eef8; color:#0b1533; font:14px/1.35 Arial,sans-serif; font-variant-numeric:tabular-nums}
    body {margin:24px auto; max-width:1180px}
    article {background:white; padding:30px; margin-bottom:20px; box-shadow:0 3px 14px #0b153314}
    header, .brand, dl, .legend, figcaption div, footer {display:flex; align-items:center; gap:1em}
    header {background:#010515; color:white; padding:1em 1.45em; gap:1.5em}
    .brand {gap:.65em; letter-spacing:.1em; font-weight:bold}
    .emblem {height:4em; mask-image:linear-gradient(90deg,black 86%,transparent)}
    .wordmark {height:1.35em}
    .identity {border-left:1px solid #495476; padding-left:1.5em; min-width:0}
    .stamp {margin-left:auto; text-align:right; flex-shrink:0}
    .stamp strong {color:#a2ecc1}
    header p {margin:0; color:#d3dced}
    h1 {font-size:1.9em; margin:0; line-height:1.14; overflow-wrap:anywhere}
    dl {background:#f3f6fc; border-bottom:1px solid #b9c5dd; margin:0; padding:1em 0; gap:0}
    dl div {padding:0 1.4em; flex:1 0 auto}
    dl div+div {border-left:1px solid #b9c5dd}
    dt, p, footer, .ruler {color:#42506b}
    dd {font-size:1.55em; font-weight:bold; margin:0; white-space:nowrap}
    dl div:first-child dd {color:#11703a}
    h2 {font-size:1.26em; margin:0 0 .45em; line-height:1.25; break-after:avoid}
    h2::before {content:""; display:inline-block; height:.8em; margin-right:.5em; border-left:3px solid #d30f2b}
    section {min-width:0; margin-top:1.5em}
    .overview {display:grid; grid-template-columns:1.42fr 1fr; gap:2em}
    .overview p {text-align:right}
    p {margin:.4em 0 0}
    .angles {margin-top:1em; overflow-wrap:anywhere}
    .angles b {margin-right:.7em}
    .angles span {display:inline-block; max-width:100%}
    .scroll {overflow:auto}
    table {border-collapse:collapse; width:100%; font-size:.98em}
    th, td {padding:.48em .68em; text-align:right; white-space:nowrap; border-bottom:1px solid #d3dced}
    th:first-child, td:first-child {text-align:left}
    thead {background:#e9eef8; color:#24305f}
    tbody th {font-weight:normal}
    .layers {max-width:14em; white-space:normal}
    .chip {white-space:nowrap}
    .swatch {display:inline-block; width:.8em; height:.8em; margin-right:.38em; border-radius:2px; border:1px solid #01051544}
    .total {background:#f3f6fc}
    .selected {background:#e3f5ea}
    .total > *, .selected > * {font-weight:bold}
    .flag {margin-left:.7em; color:#105632; border:1px solid; padding:.06em .45em; font-size:.85em; border-radius:3px}
    .indicators {margin-top:0; break-inside:avoid}
    .indicators p {float:right; max-width:70%; margin:0; overflow-wrap:anywhere}
    .indicators .scroll {clear:both}
    .indicators table {min-width:760px}
    .indicators :is(th,td) {white-space:normal; text-align:left}
    .indicators tr > :first-child {width:5%; text-align:center}
    .indicators tr > :nth-child(2) {width:20%}
    .indicators tr > :nth-child(3) {width:32%; font-weight:bold}
    .indicators tbody td:last-child {color:#354462}
    .indicators span {display:inline-block}
    .gallery {--height:480px; display:flex; justify-content:center; flex-wrap:wrap; gap:2em 2%; margin-top:2em}
    .gallery > div {flex:1 1 max(42%, 320px * var(--ratio)); max-width:100%; break-inside:avoid}
    figure {margin:0 auto; max-width:max(22em, var(--height) * var(--ratio)); border-top:2px solid #24305f}
    figcaption {padding:.65em 0}
    figcaption div {justify-content:space-between; flex-wrap:wrap; gap:.3em .8em}
    figcaption div+div {margin-top:.32em}
    figcaption strong {font-size:1.2em}
    .legend {gap:.65em; flex-wrap:wrap}
    .drawing {max-width:calc(var(--height) * var(--ratio)); margin:auto; container-type:inline-size}
    .patterns {position:absolute}
    .drawing svg {display:block; width:100%; outline:1px solid #53607f}
    .mixed .swatch {width:1.1em; height:1.1em; vertical-align:middle}
    .ruler {display:flex; justify-content:space-between; position:relative; padding-top:.65em; font-size:.88em}
    .ruler i {position:absolute; top:0; border-left:1px solid; height:.3em; font-style:normal}
    .ruler i:not(:empty) {height:.55em}
    .ruler span {position:absolute; top:.65em; transform:translateX(-50%)}
    .ruler b {white-space:nowrap}
    @container (max-width:420px) {
      .ruler.wide i:nth-last-child(-n+11) span {display:none}
    }
    @container (max-width:80px) {
      .ruler {justify-content:center}
      .ruler b:first-child {display:none}
    }
    footer {margin-top:1.7em; padding-top:.8em; border-top:1px solid #b9c5dd; justify-content:space-between; font-size:.94em}
    footer strong {color:#0b1533}
    tr, figure, header, dl, .overview, .comparison, footer {break-inside:avoid}
    .total, footer {break-before:avoid}
    @media screen and (max-width:960px) {
      body {margin:0}
      article {padding:16px}
      header, dl, footer {flex-wrap:wrap}
      dl {gap:1em 0}
      dl div+div {border:none}
      .overview {display:block}
      .overview section {overflow:auto}
      .overview p {text-align:left}
      .identity {border:none; padding:0}
      .stamp {margin:0; text-align:left}
    }
    @media screen and (max-width:600px) {
      .brand {font-size:.85em}
      .indicators p {float:none; max-width:none; margin-bottom:.5em}
      .gallery > div {flex-basis:100%}
      dl {display:grid; grid-template-columns:repeat(2,minmax(0,1fr))}
      dl div {padding:0 .7em}
      dd {font-size:1.25em; white-space:normal}
      .sizes th:first-child {white-space:normal}
    }
    @page {
      size:A4 landscape; margin:9mm 11mm 12mm;
      @bottom-left {content:"RESONANCE     /     ${esc(pageRef)}"; font:8pt Arial,sans-serif; color:#42506b}
      @bottom-right {content:"Trang " counter(page) " / " counter(pages); font:8pt Arial,sans-serif; color:#42506b}
    }
    @media print {
      html {font-size:9.5pt; background:white}
      body, article {max-width:none; padding:0; margin:0; box-shadow:none}
      article+article {margin-top:1.1em}
      header {padding:.75em 1.25em}
      dl {padding:.7em 0}
      section {margin-top:1.1em}
      .scroll {overflow:visible}
      th, td {padding:.31em .55em}
      .gallery {--height:64mm; margin-top:1.2em; row-gap:1.1em}
      .gallery > div {flex-basis:max(23%, 54mm * var(--ratio))}
      .gallery > div:only-child {--height:72mm}
      footer {margin-top:1em}
    }
  </style>`;
}

function report(f) {
  const candidate = getCandidate(f);
  const { score } = candidate;
  return `<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resonance · ${esc(label(f.name))}</title>
${rpStyle(f)}</head><body>
<article>
  ${rpHeader(f, score)}
  <div class="overview">${rpSizes(f, score)}${rpLimits(f, candidate)}</div>
  ${rpAngles(f.config.angles)}
  ${rpPlan(score)}
  ${rpComparison(f)}
</article>
<article>
  ${rpIndicators(f, candidate)}
  ${score.markers.some(m => sizes.filter(s => m.mix[s]).length > 1) ? rpPatterns(f.input.W) : ""}
  <div class="gallery">${rpDrawings(f, candidate)}</div>
  <footer><strong>Kết quả do thuật toán tối ưu tính và được kiểm tra hình học độc lập.</strong>
    <span>Tính trên số liệu chưa làm tròn. Bản vẽ thu nhỏ theo khổ giấy.</span></footer>
</article>
</body></html>`;
}
