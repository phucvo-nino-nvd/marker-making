"""Private copies only. No changes to exported functions of the normal solver."""
from hashlib import sha256


# The outer timer is common to all builds. Save the entire RNG *after* it
# stops and serialize it from Python's caller thread, outside the search.
WATCH = r"""
#include <chrono>
#include <cstdint>
#include <random>
#include <sstream>
namespace watch4e {
using Clock=std::chrono::steady_clock;
inline thread_local std::mt19937_64 rng;
inline uint64_t ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        Clock::now().time_since_epoch()).count();
}
}
extern "C" const char* iu_e_rng() {
    static thread_local std::string result;
    std::ostringstream out;
    out<<watch4e::rng;
    result=out.str();
    return result.c_str();
}
"""

# All nested scopes charge their parent only for elapsed time outside
# their children. Do not read a clock per pair, point, or RNG sample.
SCOPES = r"""
namespace watch4e {
enum Id { @ENUM@, size };
struct Entry { uint64_t calls,exclusive_ns,inclusive_ns; };
inline thread_local Entry meters[size]{};
inline thread_local uint64_t events[@COUNT@]{};
struct Scope {
    static inline thread_local Scope* current=nullptr;
    Scope* parent;
    Id id;
    uint64_t start,children=0;
    explicit Scope(Id i):parent(current),id(i),start(ns()) { current=this; }
    ~Scope() {
        const auto elapsed=ns()-start;
        auto& m=meters[id];
        m.calls++;
        m.exclusive_ns+=elapsed-children;
        m.inclusive_ns+=elapsed;
        if (parent) parent->children+=elapsed;
        current=parent;
    }
};
}
extern "C" void iu_e_read(uint64_t* out) {
    for (auto& m:watch4e::meters) {
        *out++=m.calls;
        *out++=m.exclusive_ns;
        *out++=m.inclusive_ns;
        m={};
    }
    for (auto& e:watch4e::events) { *out++=e; e=0; }
}
"""

# Match each declaration exactly once to avoid quietly charging another
# overload after a source change. init/rollback are distinct load() sites.
FUNCTIONS = {
    "place.hpp": {"feasible": "bool feasible(", "insert": "Placed place(",
                  "fill": "void fill(", "prepare": "void prepare("},
    "improve.hpp": {"neighborhood": "Layout run(", "choose": "int choose(",
                    "relocate": "void relocate(", "exchange": "void exchange(",
                    "patch": "void patch(", "record": "bool record(",
                    "extract": "bool extract("},
    "escape4d.hpp": {"pivot": "inline bool pivot("},
    "assign.hpp": {"assignment": "bool operator()(", "hungarian": "void assign("},
    "relax.hpp": {"energy_solve": "double solve(", "energy_eval": "double operator()(",
                  "rebuild": "void rebuild(", "compress": "inline bool compress_axis("},
}
LOAD = {"load_reset": "score=load(working);", "load_trial": "double val=load(trial);",
        "rollback": "                load(working);"}
METERS = ["search", *(k for group in FUNCTIONS.values() for k in group), *LOAD]
EVENTS = {
    "iterations": ("improve.hpp", "if (working.empty() || stall>=6)", "1"),
    "load_boxes": ("improve.hpp", "std::fill(stress.begin(),stress.end(),0.);", "uint64_t(n)*(n-1)/2"),
    "load_projection": ("improve.hpp", "Projection pr;", "1"),
    "pivots": ("improve.hpp", "if (s.expired()) break;", "pivot"),
    "energy_boxes": ("relax.hpp", "#if defined(IU_ENERGY_HINT) || defined(IU_ENERGY_AVX2) || defined(IU_ENERGY_CONTROL)\n        // The matched scalar control", "near.size()"),
    "energy_projection": ("relax.hpp", "Projection proj;", "1"),
    "energy_penetration": ("relax.hpp", "V diff=proj.d*factor;", "1"),
    "assignment_scores": ("assign.hpp", "Choice ans{INF,p,id};", "1"),
}


def one(src, anchor, replacement):
    if src.count(anchor) != 1:
        raise ValueError(f"Expected one private probe anchor {anchor!r}, saw {src.count(anchor)}")
    return src.replace(anchor, replacement)


def scope(name):
    return f"watch4e::Scope watch_{name}(watch4e::{name});"


def instrument(files):
    for file, declarations in FUNCTIONS.items():
        for name, anchor in declarations.items():
            src = files[file]
            start = src.index(anchor)
            decl = src[start:src.index("{", start)+1]
            files[file] = one(src, decl, decl+"\n        "+scope(name))
    for name, anchor in LOAD.items():
        action = anchor.strip()
        insert = ""
        if name == "load_trial":
            insert, action = "double val; ", action.removeprefix("double ")
        files["improve.hpp"] = one(files["improve.hpp"], anchor,
                                   insert+"{ "+scope(name)+" "+action+" }")
    for i, (file, anchor, value) in enumerate(EVENTS.values()):
        files[file] = one(files[file], anchor,
                          f"watch4e::events[{i}]+={value};\n        "+anchor)


def generate(source, dest, profile):
    files = {p.name: p.read_text(encoding="utf-8")
             for p in [source/"kernel.cpp", *sorted(source.glob("*.hpp"))]}
    hashes = {k: sha256(v.encode()).hexdigest() for k, v in files.items()}
    prelude = WATCH
    timer = "const auto iu_start=watch4e::ns();"
    if profile:
        instrument(files)
        prelude += SCOPES.replace("@ENUM@", ",".join(METERS)).replace("@COUNT@", str(len(EVENTS)))
        timer += scope("search")
    kernel = one(files["kernel.cpp"], "auto& table=*static_cast<Tables*>(ptr);",
                 timer+"\n        auto& table=*static_cast<Tables*>(ptr);")
    mark = "stats[3]=double(s.evals);"
    files["kernel.cpp"] = prelude + one(kernel, mark, mark+r"""
        stats[4]=double(watch4e::ns()-iu_start);
        stats[5]=s.expired()?1.:0.;
        watch4e::rng=s.rng;""")
    for name, src in files.items():
        (dest/name).write_text(src, encoding="utf-8")
    return hashes
