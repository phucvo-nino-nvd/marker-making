"""Compare solver/cuda/compress.cu::field and a standalone Triton implementation."""

import argparse
import ctypes as ct
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CUDA = ROOT / "solver/cuda"
CELL = 0.5
ATOL, RTOL = 1e-4, 1e-5
OUTLINE = struct.Struct("<7i4f")
VERTEX = struct.Struct("<2f")


def f32(x):
    return ct.c_float(x).value


def pack(pieces):
    """Mirror Batch::shape's field inputs. Omit separate unused boundary samples."""
    shapes, vertices = bytearray(), bytearray()
    cells, biggest, counts = 0, 0, []
    for piece in pieces:
        polygon = piece["vertices"]
        if not 3 <= len(polygon) <= 2048 or not all(
            len(v) == 2 and all(map(math.isfinite, v)) for v in polygon
        ):
            raise ValueError(f"Invalid polygon {piece['id']}")
        x0, y0 = polygon[0]
        if max(abs(x0), abs(y0)) >= 65536:
            polygon = [(x - x0, y - y0) for x, y in polygon]
        bounds = [(min(axis), max(axis)) for axis in zip(*polygon)]
        cx, cy = ((lo + hi) * 0.5 for lo, hi in bounds)
        dx, dy = (f32(hi - lo) for lo, hi in bounds)
        if max(dx, dy) > 10000:
            raise ValueError("Outline exceeds solver size limit")
        nx, ny = (math.ceil(f32(d + 6.0) / CELL) + 1 for d in (dx, dy))
        first = len(vertices) // VERTEX.size
        shapes.extend(OUTLINE.pack(first, len(polygon), 0, 0, cells, nx, ny,
                                   -0.5 * dx - 3.0, -0.5 * dy - 3.0, 0.0, 0.0))
        for x, y in polygon:
            vertices.extend(VERTEX.pack(x - cx, y - cy))
        counts.append(len(polygon))
        cells += nx * ny
        biggest = max(biggest, nx * ny)
    if not 0 < cells <= 32_000_000 or len(vertices) > 8_000_000:
        raise ValueError("Field inputs outside solver limits")
    return shapes, vertices, dict(kinds=len(pieces), cells=cells, biggest=biggest,
                                  vertex_counts=counts, ids=[p["id"] for p in pieces],
                                  packed_sha256=sha256(shapes + vertices).hexdigest())


def datasets(ids):
    for index in ids.split(","):
        if not index.isdecimal() or not 0 <= int(index) <= 999:
            raise ValueError(f"Invalid train set number {index!r}")
        stem = f"set_{int(index):06d}"
        raw = (ROOT / "data/train" / (stem + ".json")).read_bytes()
        pieces = [p for p in json.loads(raw)["pieces"] if p["quantity"] > 0 and p.get("vertices")]
        if not pieces:
            raise ValueError(f"No polygons in {stem}")
        for mode, subset in (("small", pieces[:1]), ("mixed", pieces)):
            shapes, vertices, meta = pack(subset)
            meta.update(dataset=stem, mode=mode, source_sha256=sha256(raw).hexdigest())
            yield shapes, vertices, meta


def check_packing():
    # Square and triangle check axis centering, nonzero offsets and ceil rounding.
    shapes, verts, meta = pack([
        dict(id="square", vertices=[[1, 2], [5, 2], [5, 6], [1, 6]]),
        dict(id="tri", vertices=[[0, 0], [2.1, 0], [0, 3]]),
    ])
    first, second = OUTLINE.iter_unpack(shapes)
    if (OUTLINE.size != 44 or first[:9] != (0, 4, 0, 0, 0, 21, 21, -5, -5)
            or second[:7] != (4, 3, 0, 0, 441, 18, 19)
            or VERTEX.unpack_from(verts) != (-2, -2) or meta["cells"] != 783):
        raise RuntimeError("Invalid packed geometry")


def compile_reference(directory, arch):
    path = Path(directory) / "reference.so"
    subprocess.run(["nvcc", "--std=c++17", "-O3", f"-arch={arch}", "--shared",
                    "-Xcompiler", "-fPIC", "-I", str(CUDA), str(HERE / "reference.cu"),
                    "-o", str(path)], check=True)
    func = ct.CDLL(str(path)).launch_reference
    func.argtypes = [ct.c_void_p] * 3 + [ct.c_int, ct.c_int, ct.c_float, ct.c_void_p]
    func.restype = ct.c_int
    return func


def compare(torch, expected, actual):
    # Initialize both buffers to NaN before launch so missing stores fail validation.
    finite = torch.isfinite(expected) & torch.isfinite(actual)
    delta = (expected - actual).abs()
    bad = (~finite) | (delta > ATOL + RTOL * expected.abs())
    signs = (expected < 0) != (actual < 0)
    wrong_sign = signs & (expected.abs() > ATOL)
    invalid = (~finite).sum().item()
    index = delta.argmax().item() if not invalid else None
    failures = (bad | wrong_sign).sum().item()
    return dict(passed=failures == 0, failed_cells=failures, nonfinite_cells=invalid,
                max_abs_mm=delta[index].item() if index is not None else None,
                mean_abs_mm=delta.mean().item() if not invalid else None,
                worst_index=index, sign_differences=signs.sum().item(),
                interior_exterior_errors=wrong_sign.sum().item())


def measure(torch, stream, calls, args):
    # Batch identical launches, avoiding host dispatch gaps in graph mode.
    runners = {}
    for name, launch in calls.items():
        def batch(launch=launch):
            for _ in range(args.batch):
                launch()

        if args.eager:
            runners[name] = batch
        else:
            graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(graph, stream=stream):
                batch()
            runners[name] = graph.replay
    for runner in runners.values():
        runner()
    stream.synchronize()
    timings = {key: [] for key in calls}
    start, end = (torch.cuda.Event(enable_timing=True) for _ in range(2))
    start.record(stream)
    end.record(stream)
    end.synchronize()
    for iteration in range(args.repeat):
        order = list(runners) if iteration % 2 == 0 else list(reversed(runners))
        for key in order:
            start.record(stream)
            runners[key]()
            end.record(stream)
            end.synchronize()
            timings[key].append(1000 * start.elapsed_time(end) / args.batch)
    result = {}
    for key, samples in timings.items():
        if min(samples) <= 0:
            raise RuntimeError("Invalid CUDA event interval, increase --batch")
        result[key] = dict(median_us=median(samples), min_us=min(samples), max_us=max(samples),
                           samples_us=samples)
    result["cuda_over_triton"] = result["cuda"]["median_us"] / result["triton"]["median_us"]
    return result


def gpu_case(torch, kernel, reference, stream, args, shapes, vertices, meta):
    records = torch.frombuffer(shapes, dtype=torch.int32).cuda()
    origins = records.view(torch.float32)
    points = torch.frombuffer(vertices, dtype=torch.float32).cuda()
    expected = torch.full((meta["cells"],), float("nan"), device="cuda", dtype=torch.float32)
    actual = torch.full_like(expected, float("nan"))
    params = (records.data_ptr(), points.data_ptr(), expected.data_ptr(),
              meta["kinds"], meta["biggest"], CELL, stream.cuda_stream)
    grid = ((meta["biggest"] + 255) // 256, meta["kinds"])

    def native():
        status = reference(*params)
        if status:
            raise RuntimeError(f"field launch returned CUDA runtime error {status}")

    def candidate():
        kernel[grid](records, origins, points, actual, CELL, BLOCK=256, num_warps=8)

    native()
    candidate()
    meta["validation"] = compare(torch, expected, actual)
    if meta["validation"]["passed"]:
        for _ in range(args.warmup):
            native()
            candidate()
        stream.synchronize()
        meta["timing"] = measure(torch, stream, {"cuda": native, "triton": candidate}, args)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sets", default="000002", help="Comma-separated training set numbers")
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--repeat", type=int, default=25)
    parser.add_argument("--batch", type=int, default=20)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--eager", action="store_true", help="Time host-dispatched batches")
    parser.add_argument("--cpu-check", action="store_true", help="Check geometry packing only")
    args = parser.parse_args()
    if min(args.warmup, args.repeat, args.batch) < 1:
        parser.error("Warmup, repeat and batch must be positive")
    check_packing()
    report = dict(operation="polygon_field", cell_mm=CELL)
    if args.cpu_check:
        report.update(mode="packing_only", cases=[case[2] for case in datasets(args.sets)])
    else:
        import torch
        import triton
        from field_triton import signed_field

        if torch.version.cuda is None or not torch.cuda.is_available():
            raise RuntimeError("NVIDIA GPU with CUDA-enabled torch required")
        arch = "sm_%d%d" % torch.cuda.get_device_capability()
        report.update(mode="eager" if args.eager else "graph", device=torch.cuda.get_device_name(),
                      arch=arch, torch=torch.__version__, triton=triton.__version__,
                      torch_cuda=torch.version.cuda, nvcc=subprocess.check_output(
                          ["nvcc", "--version"], text=True).strip(),
                      warmup=args.warmup, repeat=args.repeat, batch=args.batch,
                      atol_mm=ATOL, rtol=RTOL, block=256, warps=8)
        with tempfile.TemporaryDirectory() as tmp:
            reference = compile_reference(tmp, arch)
            stream = torch.cuda.Stream()
            with torch.cuda.stream(stream):
                report["cases"] = [gpu_case(torch, signed_field, reference, stream, args, *case)
                                   for case in datasets(args.sets)]
        report["passed"] = all(case["validation"]["passed"] for case in report["cases"])
    result = json.dumps(report, indent=2, allow_nan=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
