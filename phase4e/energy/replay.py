"""Isolated, fixed-work Energy experiments. Never edit a shared header."""
from pathlib import Path
from unittest.mock import patch

from phase4e.cpu import build, probe, replay

HERE = Path(__file__).resolve().parent
FLOOR = "-DIU_E4_FLOOR"
MEMO = "-DIU_E4_MEMO"
ARMS = {"ref": [], "base": [], "floor": [FLOOR], "memo": [MEMO],
        "both": [FLOOR, MEMO], "proof": [FLOOR, MEMO, "-DIU_E4_PROOF"]}


def snippet(name):
    return (HERE / name).read_text(encoding="utf-8").rstrip()


def transform(profile, relax, flags):
    """Patch private files by unique anchors. Fail on unexpected source drift."""
    one = probe.one
    if FLOOR in flags:
        anchor = "    unsigned index(double y) const {"
        profile = one(profile, "            first[i] = j;\n#endif\n        }\n    }",
                      "            first[i] = j;\n#endif\n        }\n        prepare_floor();\n    }")
        profile = one(profile, anchor, snippet("floor.hpp") + "\n\n" + anchor)
        signature = "    bool inside(const Band& band,V p) {"
        relax = one(relax, signature, "    template<bool Fast=false>\n" + signature)
        relax = one(relax, "        int il=l.index(-p.y);", """        int il;
        if constexpr (Fast) {
            // The left inequality cannot reject this point. Defer the
            // index until the opposite-side projection really needs it.
            if (p.x>=0. && -p.x<l.x_floor && std::abs(p.y)<=l.half) il=-1;
            else il=l.index(-p.y);
        } else il=l.index(-p.y);""")
        relax = one(relax, "if (-p.x>=l.segments[il].x(-p.y))",
                    "if (il>=0 && -p.x>=l.segments[il].x(-p.y))")
        anchor = "            if (!l.may_improve(-p.x,best)) return true;\n#endif"
        relax = one(relax, anchor, anchor + "\n            if (il<0) il=l.index(-p.y);")
    if MEMO in flags:
        relax = one(relax, "#include <deque>", "#include <deque>\n#include <cstring>")
        relax = one(relax, "        Band band;\n        V half;", """        Band band;
        V half;
        V delta{}, correction{};
        bool known=false, hit=false;""")
    anchor = """            Projection proj;
#ifdef IU_ENERGY_HINT
            proj.hints=k.hints;
#endif
            if (proj.inside(k.band,d*(1./factor))) {
                V diff=proj.d*factor;"""
    return profile, one(relax, anchor, snippet("visit.hpp"))


def generate(source, dest, profile):
    original = probe.generate(source, dest, profile)
    flags = ARMS[dest.name]
    if flags:
        paths = dest / "profile.hpp", dest / "relax.hpp"
        changed = transform(*(p.read_text(encoding="utf-8") for p in paths), flags)
        for path, text in zip(paths, changed):
            path.write_text(text, encoding="utf-8")
    return original


_summarize = replay.summarize


def summarize(rows):
    result = _summarize(rows)
    for arm, stats in result.items():
        if "seconds" in stats and "seconds" in result["base"]:
            stats["vs_base"] = result["base"]["seconds"] / stats["seconds"]
    return result


def launch(opt):
    if not {"ref", "base"} <= set(opt.arms):
        raise ValueError("Include ref and base in --arms")
    return build.build(opt)


def main():
    # build and replay normally share one ARMS mapping. Patch the module
    # attributes in this CLI only. The worker implementation stays intact.
    with (patch.object(build, "ARMS", ARMS), patch.object(replay, "ARMS", ARMS),
          patch.object(build, "generate", generate), patch.object(replay, "build", launch),
          patch.object(replay, "summarize", summarize)):
        replay.main()


if __name__ == "__main__":
    main()
