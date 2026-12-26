"""Generate isolated style-14 replay libraries. Never use with Population."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from phase4c.build import validate as cpu_validate
from phase4c.gpu.build import inject, linkage
from phase4e.cpu.probe import WATCH
from phase4e.gpu.build import digest, private_sources, validate

ARMS = ("immediate", "deferred")
CPU = Path("pairs4c/next")
GPU = Path("pairs4e/cuda")


def defer(files):
    """Keep disjoint history spans and parallel arrays in the original stream."""
    interface = files["device.hpp"]
    files["device.hpp"] = inject(interface, "    uint64_t pairs(", """
    bool full(int n,int count) const;
    uint64_t flush(uint64_t* stats);
    uint64_t pairs(""")
    files["placement.inc"] = inject(files["placement.inc"], "auto* packet=device.prepare(",
        """if (device.full(n,m*turns)) search.pairs+=device.flush(stats);
        auto* packet=device.prepare(""")
    source = files["backend.cu"]
    for before, after in (
        ("double* history,int* counts) {", "double* history,int* counts,int* starts,int base) {"),
        ("counts[q]=pairs;", "counts[q]=pairs; starts[q]=base+q*n;"),
        ("const double* cutoff,int n,int m)", "const double* cutoff,const int* starts,int m)"),
        ("history[i*n+k]", "history[starts[i]+k]"),
        ("Buffer<int> counts;", """Buffer<int> counts,starts;
    static constexpr int words=4*1024*1024, slots=65536;
    int used=0,rows=0;"""),
        ("Dual* Device::prepare(", """bool Device::full(int n,int count) const {
    const auto& b=*storage;
    if (n<=0 || count<=0 || count>b.slots || n>b.words/count)
        throw std::runtime_error("oversized deferred placement");
    return b.rows>b.slots-count || b.used>b.words-n*count;
}

Dual* Device::prepare("""),
        ("""    b.cutoffs.grow(m*turns,true);
    b.counts.grow(m*turns,true);
    b.history.grow(n*m*turns);
    cutoffs=b.cutoffs.host;""",
         """    b.cutoffs.grow(b.slots,true);
    b.counts.grow(b.slots,true);
    b.starts.grow(b.slots);
    b.history.grow(b.words);
    cutoffs=b.cutoffs.host+b.rows;"""),
        ("b.values.gpu,b.history.gpu,b.counts.gpu);",
         """b.values.gpu,b.history.gpu+b.used,
        b.counts.gpu+b.rows,b.starts.gpu+b.rows,b.used);"""),
        ("""uint64_t Device::pairs(int n,int count,uint64_t* stats) {
    auto& b=*storage;
    b.cutoffs.send(count,stats);""",
         """uint64_t Device::pairs(int n,int count,uint64_t*) {
    auto& b=*storage;
    b.used+=n*count;
    b.rows+=count;
    peak_words=std::max(peak_words,b.used);
    peak_rows=std::max(peak_rows,b.rows);
    return 0;
}

uint64_t Device::flush(uint64_t* stats) {
    auto& b=*storage;
    const int count=b.rows;
    if (!count) return 0;
    b.cutoffs.send(count,stats);"""),
        ("b.cutoffs.gpu,n,count);", "b.cutoffs.gpu,b.starts.gpu,count);"),
        ("    return total;", "    b.rows=0; b.used=0;\n    return total;"),
    ):
        source = inject(source, before, after)
    files["backend.cu"] = source


def sources(arm):
    if arm not in ARMS:
        raise ValueError(arm)
    files = {k:v for k,v in private_sources().items() if not k.startswith("population/")}
    if arm == "deferred":
        defer(files)
    files["device.hpp"] = inject(files["device.hpp"], "    Storage* storage;", """
    Storage* storage;
    int launches=0,peak_words=0,peak_rows=0;""")
    files["backend.cu"] = inject(files["backend.cu"], "    count_until<<<",
                                 "    ++launches;\n    count_until<<<")
    # No further uses of pairs except publication. The private harness
    # invalidates the whole sample after any error, including a failed flush.
    finish = ""
    if arm == "deferred":
        finish = """
                auto begin=Clock::now();
                s.pairs+=dev.flush(table.gpu_stats.data());
                table.gpu_stats[7]+=std::chrono::duration_cast<std::chrono::microseconds>(
                    Clock::now()-begin).count();"""
    call = "a=Neighborhood(s).run(s.input,levels,true);"
    kernel = inject(files["kernel.cpp"], call, call+"""
            if (table.gpu_failed) return -1;
            if (table.gpu) {
                auto& dev=table.gpu->device;"""+finish+"""
                stats[6]=dev.launches;
                stats[7]=dev.peak_words;
                stats[8]=dev.peak_rows;
            }""")
    mark = "stats[3]=double(s.evals);"
    files["kernel.cpp"] = WATCH+inject(kernel, mark, mark+"""
        stats[5]=s.expired()?1.:0.;
        watch4e::rng=s.rng;""")
    return files


def fingerprints(files):
    return {k:digest(v.encode()) for k,v in files.items()}


def controls():
    cpu = cpu_validate(CPU)
    gpu = validate(GPU)
    return dict(cpu=cpu["binaries"], gpu=gpu["binaries"], min_items=gpu["min_items"],
                compiler=gpu["pair"]["cpu"], nvcc=gpu["pair"]["cuda"])


def build(out):
    config = controls()
    out.mkdir(parents=True, exist_ok=False)

    def compile_one(arm):
        files = sources(arm)
        target = out/(arm+".so")
        with TemporaryDirectory(dir=out) as folder:
            for name, code in files.items():
                (Path(folder)/name).write_text(code, encoding="utf-8")
            subprocess.run(config["compiler"], check=True, cwd=folder)
            subprocess.run(config["nvcc"], check=True, cwd=folder)
            binary = Path(folder)/"libcutting.so"
            linkage(binary, {"iu_gpu_stats", "iu_4e_grant", "iu_search", "iu_e_rng"})
            binary.replace(target)
        return dict(sha256=digest(target.read_bytes()), sources=fingerprints(files))

    with ThreadPoolExecutor(2) as pool:
        builds = dict(zip(ARMS, pool.map(compile_one, ARMS)))
    (out/"build.json").write_text(json.dumps(dict(controls=config, arms=builds), indent=2)+"\n")
    return builds


def verify(out):
    meta = json.loads((out/"build.json").read_bytes())
    if meta["controls"] != controls():
        raise ValueError("Reference CPU PACK or 4E CUDA changed")
    for arm in ARMS:
        entry = meta["arms"][arm]
        if (entry["sha256"] != digest((out/(arm+".so")).read_bytes())
                or entry["sources"] != fingerprints(sources(arm))):
            raise ValueError("Replay source or library changed: "+arm)
    return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    build(args.out)
    print({a:v["sha256"] for a,v in verify(args.out)["arms"].items()})
