"""Run one B911 order on ten assigned Linux cores, with the original time reserve."""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
BUDGET = 60.0
RESERVE = 1.5


def validate_cpus(cpus):
    if len(cpus) != 10 or len({c % 64 for c in cpus}) != 10:
        raise ValueError("Choose ten CPUs with distinct IDs modulo 64 for the B911 scheduler.")
    if not set(cpus) <= os.sched_getaffinity(0):
        raise ValueError("Choose CPUs available to the current process.")
    topology = Path("/sys/devices/system/cpu")
    siblings = {(topology / f"cpu{c}/topology/thread_siblings_list").read_text().strip()
                for c in cpus}
    if len(siblings) != 10:
        raise ValueError("Choose ten distinct physical cores.")


def run_worker(order, out, start):
    import orjson
    from cutting.solver import Session
    validate_cpus(sorted(os.sched_getaffinity(0)))
    request = dict(input=orjson.loads(order.read_text(encoding="utf-8-sig")),
                   task="order", rotation="free", seed=911, limits={},
                   seconds=BUDGET, device="cpu")

    def write(name, data):
        temporary = out / (name + ".part")
        temporary.write_bytes(orjson.dumps(data))
        temporary.replace(out / name)

    def publish(response):
        write("report.json", response)
        write("result.json", response["candidates"][response["best"]]["result"])

    session = Session(request, start=start, publish=publish)
    session.deadline -= RESERVE
    result = session.run()
    publish(result)
    if "pool100_distinct_returned" not in session.stats:
        raise RuntimeError("The ten-core search was not selected.")
    print(f'{len(result["candidates"])} candidates, '
          f'{result["candidates"][result["best"]]["score"]["utilization_pct"]:.6f}%')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("order", type=Path)
    parser.add_argument("output", type=Path, help="New directory for result.json and report.json")
    parser.add_argument("--cpus", help="Comma-separated list of ten CPU IDs. Defaults to current affinity.")
    args = parser.parse_args()
    try:
        cpus = (list(map(int, args.cpus.split(","))) if args.cpus is not None
                else sorted(os.sched_getaffinity(0)))
        validate_cpus(cpus)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.order.is_file():
        parser.error("Order file does not exist.")
    lib = ROOT / "solver/target/release"
    if not os.access(lib / "strip", os.X_OK) or any(
            not (lib / f"lib{name}.so").is_file()
            for name in ("final", "population", "txnfp", "reduced", "dean", "guard")):
        parser.error("Run bash build.sh first.")
    if args.output.exists():
        parser.error("Choose a fresh output directory.")
    args.output.mkdir(parents=True)
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", PYTHONHASHSEED="0",
               RAYON_NUM_THREADS="2", PYTHONNOUSERSITE="1", PYTHONPATH="",
               MKL_NUM_THREADS="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               NUMEXPR_NUM_THREADS="1")
    for key in ("IU_CUDA", "IU_CUDA_UUID", "IU_CUDA_GATES", "FINAL_LIB_DIR", "FINAL_STRIP"):
        env.pop(key, None)
    command = ["taskset", "-c", ",".join(map(str, cpus)), sys.executable,
               "-B", "-u", str(Path(__file__).resolve()), "--worker",
               str(args.order.resolve()), str(args.output.resolve())]
    start = time.monotonic()
    child = subprocess.Popen([*command, repr(start)], env=env, start_new_session=True)
    try:
        code = child.wait(timeout=max(0, BUDGET - .2 - (time.monotonic() - start)))
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        if isinstance(exc, KeyboardInterrupt):
            raise
        sys.exit("Worker timed out. Any previously written incumbent is unscored.")
    elapsed = time.monotonic() - start
    print(f"Worker wall time {elapsed:.3f} s")
    if elapsed > BUDGET:
        sys.exit("Late result.")
    return code


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        run_worker(Path(sys.argv[2]), Path(sys.argv[3]), float(sys.argv[4]))
    else:
        sys.exit(main())
