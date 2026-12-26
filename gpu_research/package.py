"""Bundle the measured GPU baseline with only the committed research tooling."""
import argparse
from hashlib import sha256
import io
from pathlib import Path
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
BASE = 'e0903e76c64096dc297d9a75606a34c185b51f82'
BASE_FILES = ('solver', 'LICENSE', 'bench.py', 'checker.py', 'requirements.txt', 'data/train')
TOOLS = (
    'audit.py', 'bootstrap.sh', 'build_variant.sh', 'compile.sh', 'gate_trace.py',
    'measure.py', 'report.py', 'setup_probe.cpp',
    'candidates/ampere.py', 'candidates/generate.py', 'candidates/test_candidates.py',
    'dsl/field_bench.py', 'dsl/field_triton.py', 'dsl/reference.cu',
    'harness/build.sh', 'harness/capture.h', 'harness/compare.py', 'harness/instrument.py',
    'harness/replay.cpp', 'harness/smoke.py', 'harness/solver_ab.py',
)


def tree(revision, names):
    cmd = ['git', '-C', str(ROOT), '-c', 'core.autocrlf=false',
           'archive', '--format=tar', revision, '--', *names]
    try:
        data = subprocess.check_output(cmd)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f'Cannot archive {revision}. Use a full clone and a commit containing gpu_research/.') from exc
    return tarfile.open(fileobj=io.BytesIO(data), mode='r:')


def package(dest):
    tools = ['gpu_research/' + f for f in TOOLS]
    with tree(BASE, BASE_FILES) as base, tree('HEAD', tools) as research:
        found = {p.name for p in research if p.isfile()}
        if found != set(tools):
            raise ValueError('Missing committed tools: ' + ', '.join(sorted(set(tools) - found)))
        with tarfile.open(dest, 'x:gz') as out:
            for src in (base, research):
                for item in src:
                    if item.isfile():
                        if item.name.endswith('.sh'):
                            item.mode = 0o755
                        out.addfile(item, src.extractfile(item))
    print(sha256(dest.read_bytes()).hexdigest(), dest.name, dest.stat().st_size)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    package(parser.parse_args().target)
