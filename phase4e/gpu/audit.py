"""Verify actual CUDA work independently of the requested variant."""
from collections import defaultdict
from math import isfinite

from solver.cutting.device import UUID

MODES = ("population", "placement", "both")
FIELDS = ("attempts", "success", "fallback", "errors", "profiles", "h2d_bytes",
          "d2h_bytes", "gpu_us")


def summarize(mode, uuid, stats, placement, lease, min_items, batch):
    def metric(key):
        return stats.get("population_"+key, 0)
    pop = dict(layouts=metric("cuda_layouts"), launches=metric("cuda_launches"),
               batch_s=metric("cuda_batch_s"), cpu_layouts=metric("cpu_layouts"),
               max_overrun_s=metric("cuda_max_overrun_s"), acquired=metric("acquired"),
               released=metric("released"), busy=metric("device_busy"),
               unavailable=metric("device_unavailable"), errors=metric("cuda_failure"))
    decoded, placed = bool(pop["layouts"]), bool(placement["success"])
    actual = (("both" if placed else "population") if decoded else
              ("placement" if placed else "cpu"))
    reasons = []
    for kind, worked in (("population", decoded), ("placement", placed)):
        if mode not in (kind, "both") or worked:
            continue
        if not lease["tries_"+kind]:
            cause = "no_eligible_call"
        elif not lease[kind]:
            cause = "disabled" if lease["disabled"] else "no_lease"
        elif kind == "population" and pop["busy"]:
            cause = "external_load"
        elif kind == "population" and pop["unavailable"]:
            cause = "unavailable"
        else:
            cause = "no_completed_dispatch"
        reasons.append(kind+"."+cause)
    if pop["errors"] or placement["errors"]:
        reasons.append("cuda_error")
    return dict(mode=mode, uuid=uuid, min_items=min_items, batch=batch, actual=actual,
                population=pop, placement=placement, lease=lease, reasons=reasons,
                requested_ok=mode == actual and not reasons)


def require(condition, label):
    if not condition:
        raise ValueError("Invalid GPU evidence: "+label)


def check_windows(reports):
    """Only compare CLOCK_MONOTONIC values from a single host and boot."""
    groups = defaultdict(list)
    for report in reports:
        lease = report["lease"]
        require(len(lease["windows"]) == lease["acquired"], "window count")
        for start, end in lease["windows"]:
            require(type(start) is int and type(end) is int and 0 < start < end, "lease interval")
            groups[report["uuid"]].append((start, end))
    for windows in groups.values():
        windows.sort()
        require(all(a[1] <= b[0] for a, b in zip(windows, windows[1:])), "overlapping leases")


def verify(tr, mode, uuid, *, require_dispatch=True):
    d = tr["gpu4e"]
    stats, lease, placement, pop = tr["stats"], d["lease"], d["placement"], d["population"]
    require(mode in MODES and UUID.fullmatch(uuid) and d["uuid"] == uuid and d["mode"] == mode,
            "mode or UUID")
    require(tr["device"] == ("cpu" if mode == "placement" else "gpu"), "request backend")
    require(set(placement) == set(FIELDS) and all(type(x) is int and x >= 0
                                                  for x in placement.values()), "placement")
    require(placement["attempts"] == placement["success"]+placement["fallback"], "placements")
    require(not placement["errors"] and not pop["errors"], "CUDA errors")
    require(all(type(v) in (int, float) and isfinite(v) and v >= 0 for v in pop.values()),
            "population")
    require(stats.get("gpu_layouts", 0) == pop["layouts"] and
            bool(pop["layouts"]) == bool(pop["launches"]) == bool(pop["batch_s"])
            and pop["released"] == pop["acquired"], "population accounting")
    require(all(type(lease[k]) is int and lease[k] >= 0 for k in
                ("acquired", "shared", "busy", "skipped", "tries_population",
                 "tries_placement", "population", "placement")), "lease counts")
    require(lease["acquired"]+lease["shared"] == lease["population"]+lease["placement"]
            and lease["population"] <= lease["tries_population"]
            and lease["placement"] <= lease["tries_placement"], "lease references")
    check_windows([d])
    if lease["acquired"]:
        identity = lease["identity"]
        require(identity["uuid"] == uuid and "A100" in identity["name"]
                and identity["capability"] == "8.0"
                and identity["free_mib"]+identity["used_mib"] >= 75000, "A100 identity")
    if mode == "placement":
        require(not lease["tries_population"] and not pop["acquired"], "unexpected decoder")
    if mode == "population":
        require(not lease["tries_placement"] and not any(placement.values()), "unexpected placement")
    require(pop["acquired"] <= lease["population"] and
            (not pop["layouts"] or 0 < pop["acquired"] and pop["launches"] <= pop["layouts"]),
            "unleased decoder")
    require(not placement["attempts"] or lease["placement"], "unleased placement")
    if placement["success"]:
        require(all(placement[k] > 0 for k in ("gpu_us", "h2d_bytes", "d2h_bytes")),
                "no placement traffic")
    expected = summarize(mode, uuid, stats, placement, lease, d["min_items"], d["batch"])
    require(d == expected, "dispatch summary")
    if require_dispatch:
        require(d["requested_ok"], "missing dispatch "+str(d["reasons"]))
        require(not pop["unavailable"], "incomplete device availability")
    return d
