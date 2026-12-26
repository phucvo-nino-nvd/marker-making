#!/usr/bin/env python3
"""Render local solver, CUDA replay and Triton results as one offline HTML file."""

import argparse
from collections import defaultdict
from html import escape
import json
import math
from pathlib import Path
from statistics import median


def esc(value):
    return "—" if value is None else escape(str(value), quote=True)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def fmt(value, decimals=0, signed=False):
    if not number(value):
        return "—"
    sign = "+" if signed and value != 0 else ""
    return format(value, f"{sign},.{decimals}f").translate(str.maketrans(",.", ".,"))


def delta(a, b, decimals=0, scale=1):
    return fmt((b - a) * scale, decimals, True) if number(a) and number(b) else "—"


def badge(label, state=None):
    color = {True: "good", False: "bad", None: "neutral"}[state]
    return f'<span class="pill {color}">{esc(label)}</span>'


def speed(ratio):
    if not number(ratio) or ratio <= 0:
        return "—"
    color = "good" if ratio > 1 else "bad" if ratio < 1 else "neutral"
    return f'<strong class="{color}">{fmt(ratio, 4)}×</strong>'


def table(columns, rows):
    if not rows:
        return ""
    head = "".join(f'<th scope="col">{esc(c)}</th>' for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return (f'<div class="scroll" tabindex="0"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def details(title, content):
    return f'<details><summary>{esc(title)}</summary>{content}</details>' if content else ""


def count(a, b):
    return f"{fmt(a)} / {fmt(b)}" if b else "—"


def read_rows(path, warnings):
    label = f"{path.parent.name}/{path.name}"
    with path.open(encoding="utf-8-sig") as source:
        for i, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    raise ValueError()
                yield obj
            except ValueError:
                warnings.append(f"{label} dòng {i} không phải đối tượng JSON hợp lệ.")


def valid(row):
    return (row.get("valid") is True and row.get("status") == "SUCCESS"
            and row.get("checker_valid") is not False)


def counts(row):
    return row.get("counts") if isinstance(row.get("counts"), dict) else {}


def solver_page(path, warnings, stats):
    name = path.parent.name
    paired = name.startswith("ab_")
    runs = list(read_rows(path, warnings))
    raw, pairs = [], defaultdict(lambda: defaultdict(list))
    keys = ("case", "round", "seed", "budget", "timeout", "cpus")
    for row in runs:
        ok = valid(row)
        stats["runs"] += 1
        stats["valid"] += int(ok)
        counter = counts(row)
        fallback = counter.get("fallback")
        variant = row.get("variant")
        binary = str(row.get("binary", "")).replace("\\", "/").split("/")[-1]
        checker = row.get("checker_valid")
        gpu = f'{fmt(counter.get("gpu_completed"))} / {fmt(counter.get("gpu_attempts"))}'
        utilization = row.get("utilization")
        raw.append([esc(row.get("case")), esc(variant) + " · " + esc(binary), fmt(row.get("round")),
                    fmt(row.get("seed")), esc(row.get("cpus")), fmt(row.get("budget"), 1),
                    fmt(row.get("timeout"), 1), fmt(row.get("elapsed"), 3),
                    badge(row.get("status"), ok), "Đạt" if checker is True else "Lỗi" if checker is False else "—",
                    fmt(row.get("n")) if ok else "—",
                    fmt(utilization * 100, 3) if ok and number(utilization) else "—",
                    fmt(row.get("WA"), 2) if ok else "—", gpu,
                    badge(fmt(fallback), False) if number(fallback) and fallback > 0 else fmt(fallback)])
        if paired:
            key = tuple(row.get(k) for k in keys)
            if variant not in ("A", "B") or not all(isinstance(x, (int, float, str)) for x in key):
                warnings.append(f"{name} có dòng thiếu khóa ghép A/B.")
                continue
            pairs[key][variant].append(row)

    summary = []
    wins = ties = losses = excluded = 0
    for key, group in pairs.items():
        if len(group["A"]) != 1 or len(group["B"]) != 1:
            excluded += 1
            continue
        a, b = group["A"][0], group["B"][0]
        if not (valid(a) and valid(b) and number(a.get("n")) and number(b.get("n"))):
            excluded += 1
            continue
        wins += b["n"] > a["n"]
        ties += b["n"] == a["n"]
        losses += b["n"] < a["n"]
        summary.append([esc(key[0]), fmt(key[1]), fmt(key[2]), fmt(key[3], 1), esc(key[5]),
                        fmt(a["n"]), fmt(b["n"]), delta(a["n"], b["n"]),
                        delta(a.get("utilization"), b.get("utilization"), 3, 100),
                        delta(a.get("WA"), b.get("WA"), 2),
                        f'{fmt(counts(a).get("fallback"))} / {fmt(counts(b).get("fallback"))}'])
    stats["pairs"] += len(summary)
    stats["pair_keys"] += len(pairs)
    body = (f'<h3>{esc(name)}</h3><p>{count(sum(map(valid, runs)), len(runs))} lượt hợp lệ.'
            if runs else f'<h3>{esc(name)}</h3><p>Chưa có lượt đo.')
    if paired:
        body += (f' Số bộ của B tăng ở {wins} cặp, bằng ở {ties} cặp và giảm ở {losses} cặp.'
                 f' Loại {excluded} nhóm thiếu, trùng hoặc không hợp lệ.')
    body += "</p>"
    body += table(["Ca", "Vòng", "Seed", "Giới hạn (s)", "CPU", "Bộ A", "Bộ B", "Δ bộ",
                   "Δ tận dụng (điểm %)", "Δ thừa (mm²)", "Fallback A / B"], summary)
    run_table = table(["Ca", "Bản chạy", "Vòng", "Seed", "CPU", "Giới hạn (s)", "Timeout (s)",
                       "Thực tế (s)", "Trạng thái", "Checker", "Bộ", "Tận dụng (%)", "Thừa (mm²)",
                       "GPU xong / thử", "Fallback"], raw)
    body += details("Chi tiết từng lượt", run_table) if summary else run_table
    return f'<article>{body}</article>'


def replay_page(path, warnings, stats):
    name = path.parent.name
    plain = defaultdict(lambda: defaultdict(list))
    profile = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(read_rows(path, warnings), 1):
        # One directory is an independent experiment. Keep the entire fixture identity.
        key = tuple(row.get(k) for k in ("stage", "kind", "steps", "case", "input_id", "block"))
        variant = row.get("variant")
        if (not all(isinstance(x, (str, int)) and x != "" for x in key)
                or not isinstance(variant, str) or not variant):
            warnings.append(f"{name} thiếu khóa ghép replay tại bản ghi {i}.")
            continue
        if row.get("plain") is True:
            value = row.get("total_ms")
            if number(value) and value > 0:
                plain[key][variant].append(value)
            else:
                warnings.append(f"{name} có total_ms không hợp lệ tại bản ghi {i}.")
        elif isinstance(row.get("kernel_ms"), dict) and row["kernel_ms"]:
            for kernel, value in row["kernel_ms"].items():
                if number(value) and value >= 0:
                    profile[key + (variant,)][kernel].append(value)
                else:
                    warnings.append(f"{name} có thời gian kernel không hợp lệ tại bản ghi {i}.")
        else:
            warnings.append(f"{name} thiếu thời gian kernel tại bản ghi {i}.")

    cases = defaultdict(list)
    matched, unmatched = [], []
    for key, variants in sorted(plain.items(), key=lambda item: str(item[0])):
        reference = variants.get("baseline", [])
        for variant, values in sorted(variants.items()):
            if variant == "baseline" and len(variants) > 1:
                continue
            labels = [esc(x) for x in key] + [esc(variant)]
            if not reference or variant == "baseline":
                unmatched.append(labels + [fmt(len(values)), fmt(median(values), 5)])
                continue
            base, test = median(reference), median(values)
            ratio = base / test
            matched.append(labels + [fmt(len(reference)), fmt(len(values)), fmt(base, 5),
                                     fmt(test, 5), speed(ratio)])
            cases[key[:-1] + (variant,)].append(ratio)
    stats["matched"] += len(matched)
    stats["unmatched"] += len(unmatched)
    groups = defaultdict(list)
    case_table = []
    for key, speeds in cases.items():
        ratio = median(speeds)
        groups[key[:3] + (key[-1],)].append(ratio)
        case_table.append([esc(x) for x in key] + [fmt(len(speeds)), speed(ratio),
                                                 speed(min(speeds)), speed(max(speeds))])
    summary = []
    for key, ratios in sorted(groups.items(), key=lambda item: str(item[0])):
        summary.append([esc(x) for x in key] + [fmt(len(ratios)), speed(median(ratios)),
                       speed(min(ratios)), speed(max(ratios)), count(sum(x > 1 for x in ratios), len(ratios))])

    profiled = []
    for key, kernels in sorted(profile.items(), key=lambda item: str(item[0])):
        for kernel, values in sorted(kernels.items(), key=lambda item: -median(item[1])):
            profiled.append([esc(x) for x in key] + [esc(kernel), fmt(len(values)), fmt(median(values), 5)])
    body = (f'<h3>{esc(name)}</h3><p>{fmt(len(matched))} cặp theo block, '
            f'{fmt(len(unmatched))} nhóm chưa ghép, {fmt(len(profile))} nhóm đo từng kernel.</p>')
    headers = ["Giai đoạn", "Tác vụ", "Bước"]
    fixture = headers + ["Ca replay", "Mã đầu vào"]
    trial = fixture + ["Block", "Bản"]
    body += table(headers + ["Bản", "Đầu vào", "Trung vị", "Thấp nhất", "Cao nhất", "Nhanh hơn / tổng"], summary)
    body += details("Tỉ số từng đầu vào", table(fixture + ["Bản", "Block ghép", "Trung vị",
                                                          "Thấp nhất", "Cao nhất"], case_table))
    body += details("Thời gian từng block", table(trial + ["Lượt gốc", "Lượt thử", "Gốc (ms)",
                                                        "Thử (ms)", "Gốc / thử"], matched))
    body += details("Nhóm thiếu đối chứng hoặc bản thử", table(trial + ["Lượt", "Trung vị (ms)"], unmatched))
    body += details("Thời gian có gắn sự kiện cho từng kernel",
                    table(trial + ["Kernel", "Lượt", "Trung vị (ms)"], profiled))
    return f'<article class="experiment" data-name="{esc(name)}">{body}</article>'


def field_page(path, warnings, stats):
    if not path.is_file():
        return '<p>Chưa có field.json.</p>'
    try:
        report = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(report, dict) or not isinstance(report.get("cases"), list):
            raise ValueError()
    except ValueError:
        warnings.append("field.json không đúng định dạng báo cáo.")
        return ""
    rows = []
    for case in report["cases"]:
        if not isinstance(case, dict):
            warnings.append("field.json có ca không đọc được.")
            continue
        validation = case.get("validation", {})
        timing = case.get("timing", {})
        if not isinstance(validation, dict) or not isinstance(timing, dict):
            warnings.append("field.json có ca thiếu cấu trúc đối chiếu hoặc thời gian.")
            continue
        ok = validation.get("passed")
        if type(ok) is bool:
            stats["field"] += 1
            stats["field_ok"] += int(ok)
        cuda, triton = [timing[v].get("median_us") if isinstance(timing.get(v), dict) else None
                        for v in ("cuda", "triton")]
        ratio = None
        if ok is True and number(cuda) and number(triton) and min(cuda, triton) > 0:
            ratio = cuda / triton
        rows.append([esc(case.get("dataset")), esc(case.get("mode")), fmt(case.get("kinds")),
                     fmt(case.get("cells")), badge("Đạt" if ok is True else "Lỗi" if ok is False else "Chưa đo",
                                                ok if type(ok) is bool else None),
                     fmt(validation.get("failed_cells")), fmt(validation.get("max_abs_mm"), 8),
                     fmt(validation.get("sign_differences")), fmt(cuda, 3), fmt(triton, 3), speed(ratio)])
    context = " · ".join(f"{label} {esc(report[key])}" for key, label in [
        ("device", "GPU"), ("mode", "Chế độ"), ("batch", "Số lần gọi mỗi lô"),
        ("repeat", "Số lô"), ("atol_mm", "Sai số tuyệt đối (mm)"), ("rtol", "Sai số tương đối")]
        if key in report)
    return f"<p>{context}</p>" + table(
        ["Bộ dữ liệu", "Ca", "Polygon", "Ô", "Đối chiếu", "Ô lỗi", "Sai số lớn nhất (mm)",
         "Ô khác dấu", "CUDA (µs)", "Triton (µs)", "CUDA / Triton"], rows)


STYLE = """
:root{--ink:#162938;--sub:#4d6472;--line:#d8e2e6;--a:#056758;--warn:#af4025}
*{box-sizing:border-box}html{scroll-padding-top:12px}
body{margin:0;background:#f1f5f6;color:var(--ink);font:15px/1.55 system-ui,sans-serif}
main,header>div{width:min(1440px,94%);margin:auto}header{background:#122b3e;color:#fff;padding:35px 0 22px}
header small{font-size:12px;text-transform:uppercase;letter-spacing:.17em;color:#86ead6;font-weight:700}
h1,h2,h3,p{margin:0}h1{font-size:clamp(29px,4vw,46px);line-height:1.18;letter-spacing:-.03em;margin:10px 0 17px}
h2{font-size:23px;letter-spacing:-.02em}h3{font-size:17px;overflow-wrap:anywhere}
nav{display:flex;gap:22px;flex-wrap:wrap}nav a{color:white;text-decoration-thickness:1px;text-underline-offset:5px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:22px 0}
.cards>div,article,.warning{background:white;border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.cards>div{color:var(--sub);font-size:14px}.cards b{display:block;font-size:28px;color:var(--ink);font-variant-numeric:tabular-nums}
section{margin:32px auto}section>p,article>p,footer{color:var(--sub);max-width:98ch;margin:5px 0 10px}
article{margin-top:13px}article:last-child{margin-bottom:5px}article>p{font-size:14px}
.scroll{overflow:auto;max-height:64vh;border:1px solid var(--line);border-radius:7px;margin-top:12px}
table{width:100%;border-spacing:0;font-size:13px;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{padding:10px 13px;text-align:right;border-bottom:1px solid #e3ebed}
th{position:sticky;top:0;background:#e7eff1;color:#28434e;font-size:12px}
th:first-child,td:first-child{text-align:left}tbody tr:last-child td{border-bottom:0}
tr:nth-child(even){background:#f8fafb}tr:hover{background:#e7f5f2}
.good{color:var(--a)}.bad{color:var(--warn)}.neutral{color:var(--sub)}
.pill{display:inline-block;padding:2px 8px;border-radius:5px;font-size:12px;font-weight:650;background:#e5edef}
.pill.good{background:#d9f6ee}.pill.bad,.warning{background:#fff1e8}.warning{border-color:#ffd2af}
details{margin-top:14px}summary{cursor:pointer;color:var(--a);font-weight:650;font-size:14px}
select{padding:8px;border:1px solid #a5bbc3;background:white;border-radius:6px;color:var(--ink);max-width:100%}
footer{padding:12px 0 35px}code{font-size:.92em}
@media(max-width:600px){.cards{grid-template-columns:1fr 1fr}.cards>div,article{padding:12px}.cards b{font-size:23px}}
@media print{body{background:white;font-size:10pt}header{background:white;color:black}nav,select,label{display:none}
.scroll{max-height:none;overflow:visible}table{font-size:7pt;white-space:normal}th,td{padding:3px;overflow-wrap:anywhere}
th{font-size:7pt;position:static}tr{break-inside:avoid}.experiment[hidden]{display:block}}
"""

SCRIPT = """
const select = document.querySelector('#experiment');
if (select) {
  select.addEventListener('change', () => {
    for (const panel of document.querySelectorAll('.experiment')) {
      panel.hidden = !!select.value && panel.dataset.name !== select.value;
    }
  });
}
"""


def render(data):
    stats, warnings = defaultdict(int), []
    solver_files = sorted(p for p in data.glob("*/results.jsonl")
                          if p.parent.name in ("cap_multi", "cap_single")
                          or p.parent.name.startswith(("ab_solo", "ab_multi")))
    replay_files = sorted(data.glob("*/timings.jsonl"))
    solver = "".join(solver_page(p, warnings, stats) for p in solver_files)
    replay = "".join(replay_page(p, warnings, stats) for p in replay_files)
    triton = field_page(data / "field.json", warnings, stats)
    selector = ""
    if len(replay_files) > 1:
        options = "".join(f'<option value="{esc(p.parent.name)}">{esc(p.parent.name)}</option>'
                          for p in replay_files)
        selector = ('<label for="experiment">Thí nghiệm </label><select id="experiment">'
                    f'<option value="">Tất cả</option>{options}</select>')
    metrics = [
        ("Lượt solver hợp lệ / tổng", count(stats["valid"], stats["runs"])),
        ("Cặp A/B hợp lệ / nhóm", count(stats["pairs"], stats["pair_keys"])),
        ("Cặp replay theo block", fmt(stats["matched"]) if replay_files else "—"),
        ("Ca Triton đạt / đã kiểm tra", count(stats["field_ok"], stats["field"])),
    ]
    cards = "".join(f"<div>{title}<b>{value}</b></div>" for title, value in metrics)
    notes = ""
    if warnings:
        items = "".join(f"<li>{esc(x)}</li>" for x in warnings[:30])
        notes = (f'<aside class="warning"><strong>Có {len(warnings)} cảnh báo khi đọc dữ liệu.</strong>'
                 f'<ul>{items}</ul>Hiển thị tối đa 30 cảnh báo. Các mục lỗi đã được bỏ qua.</aside>')
    return f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resonance · Đánh giá GPU</title><style>{STYLE}</style></head>
<body><header><div><small>Resonance · Nghiên cứu GPU</small><h1>Chất lượng và thời gian xử lý</h1>
<nav><a href="#solver">Kết quả solver</a><a href="#replay">Replay CUDA</a>
<a href="#field">Trường khoảng cách Triton</a></nav></div></header>
<main><div class="cards">{cards}</div>{notes}
<section id="solver"><h2>Chất lượng layout</h2>
<p>So sánh B trừ A khi cả hai lượt đều hợp lệ và khớp ca, vòng, seed, CPU, ngân sách và timeout trong
cùng thư mục. Nhiều bộ hơn hoặc diện tích thừa thấp hơn là tốt hơn. Tách từng đợt chạy đơn và song song.</p>
<p>Fallback đếm thông báo chuyển sang CPU trong log CUDA. GPU xong / thử gồm slot và CUDA.
Một layout có thể qua checker dù tiến trình đã quá giờ. Lượt đó bị loại khỏi so sánh.</p>
{solver or '<p>Chưa có results.jsonl của capture hoặc A/B.</p>'}</section>
<section id="replay"><h2>Thời gian replay CUDA</h2>
<p>Với <code>plain=true</code>, chia trung vị <code>total_ms</code> của baseline cho trung vị bản thử
trong cùng block và cùng đầu vào. Tỉ số trên 1× nghĩa là bản thử nhanh hơn. Lấy trung vị các tỉ số
theo block cho mỗi đầu vào, sau đó lấy trung vị giữa các đầu vào trong cùng giai đoạn, tác vụ và số bước.</p>
<p>Thời gian từng kernel đến từ lượt đo riêng có gắn sự kiện. Các số đo replay không xác nhận
độ khớp của kết quả hoặc mức tăng tốc toàn solver.</p>
{selector}{replay or '<p>Chưa có timings.jsonl.</p>'}</section>
<section id="field"><h2>Trường khoảng cách của polygon</h2>
<p>So sánh hai kernel FP32 trên cùng lưới. Thời gian là trung vị mỗi lần gọi.
Chỉ tính tỉ số khi đối chiếu từng ô đạt yêu cầu. Ô khác dấu gần biên có thể nằm trong sai số cho phép.</p>
<article>{triton}</article></section>
<footer>Dấu — biểu thị thiếu dữ liệu hoặc phép so sánh không áp dụng. Báo cáo chỉ phản ánh những
tệp đã đọc. Không ngoại suy từ mẫu thử sang toàn bộ tập train.</footer>
</main><script>{SCRIPT}</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if not args.data.is_dir():
        parser.error("--data must be a directory")
    if args.out.suffix.lower() not in {".html", ".htm"}:
        parser.error("--out must be an HTML file")
    page = render(args.data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page, encoding="utf-8")
    print(args.out)


if __name__ == "__main__":
    main()
