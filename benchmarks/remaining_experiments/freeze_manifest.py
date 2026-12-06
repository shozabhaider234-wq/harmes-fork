"""Write ``frozen/``: what is needed to rerun the 4-6 December measurements and to check what they ran on.

Records commit ids, checksums of the daemon, plugin files, models and the patched original, the packages of both
environments, the machine, the commands, and copies of the raw rows. Run from this folder; it only reads and copies.

usage: python freeze_manifest.py
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = HERE / 'frozen'
BENCH = Path('E:/AI_Project_Sem3/bench-tmp')
RAW = BENCH / 'remaining'
FROZEN = BENCH / 'frozen-final'
ENVS = REPO / 'benchmarks' / 'hermes_vs_memd' / 'envs'
UPSTREAM = REPO.parent / 'hermes-baseline'
MODELS = {'fp32 (installed)': REPO / 'memd' / 'models' / 'all-MiniLM-L6-v2' / 'model.onnx',
          'int8': BENCH / 'quant-models' / 'int8' / 'model.onnx',
          'fp16': BENCH / 'quant-models' / 'fp16' / 'model.onnx',
          'uint8': BENCH / 'quant-models' / 'quint8' / 'model.onnx'}
COMMANDS = [
    'ram_agents.py run 3 1,5,10,20 upstream,upstream-lazy,fork-memd-shared,fork-memd-shared-int8   # RAM; needs MEMD_PLUGIN and MEMD_BUILT',
    'heldout.py heldout-repeat.jsonl            # token benchmark, real model',
    'prefetch_eval.py                           # prefetch against model-driven search, real model',
    'long_prefetch.py                           # 24-message conversations, real model',
    'learning_hard.py run                       # conditional procedure, real model',
    'retrieval_eval.py 1000 / threshold_eval.py / adaptive_eval.py / rank_eval.py   # local searches, no model',
    'startup_reads.py / import_profile.py / ram_profile.py daemon|agent / save_large.py after / save_stress.py 20 5',
    'cache_report.py                            # cached and uncached tokens from the real-model rows',
]


def sha(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def git(*args, cwd=REPO):
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True).stdout.strip()


def packages(env):
    code = "import importlib.metadata as m; print(*sorted(f'{d.metadata[\"Name\"]}=={d.version}' for d in m.distributions()), sep=chr(10))"
    done = subprocess.run([str(ENVS / env / 'Scripts' / 'python.exe'), '-c', code], capture_output=True, text=True)
    return sorted(done.stdout.split()) if done.returncode == 0 else ['(package list unavailable)']


def main():
    OUT.mkdir(exist_ok=True)
    (OUT / 'raw').mkdir(exist_ok=True)
    manifest = {
        'repository': {'head': git('rev-parse', 'HEAD'), 'branch': git('rev-parse', '--abbrev-ref', 'HEAD'),
                       'committed_after_head': git('status', '--short', '--', 'memd', 'tools', 'agent', 'hermes_cli')},
        'original_hermes': {'commit': git('rev-parse', 'HEAD', cwd=UPSTREAM), 'patch_applied_for_upstream-lazy':
                            'upstream-lazy.patch (tools/tool_search_catalog.py only)'},
        'daemon_frozen_copy_sha256': sha(FROZEN / 'memd.exe') if (FROZEN / 'memd.exe').is_file() else None,
        'plugin_frozen_copy_sha256': {p.name: sha(p) for p in sorted((FROZEN / 'plugin').glob('*'))},
        'models_sha256': {name: sha(path) for name, path in MODELS.items() if path.is_file()},
        'packages': {'fork-py3140': packages('fork-py3140'), 'upstream-py3140': packages('upstream-py3140')},
        'machine': {'os': platform.platform(), 'logical_cpus': os.cpu_count(),
                    'memory_gb': round(psutil.virtual_memory().total / 2 ** 30, 1), 'python': platform.python_version()},
        'commands_from_this_folder': COMMANDS,
        'notes': ['The real-model tests used the installed Hermes provider and model (openai/gpt-6-luna via nous).',
                  'Computer standby interrupted several runs; the RAM harness counts awake time only.',
                  'results/ is not tracked (git ignores it); frozen/measurements holds copies of what the report uses.',
                  'The RAM runs used the frozen daemon and plugin copies hashed here; the real-model runs of sections 20-26 used the repository at the head recorded here, with the daemon built from it (the approval fix of 66c613c6cd came after sections 20-24).',
                  'Section 23 of the report is the 48 rows of ram-agents-002939, 012115, 012536, 015135 and 125817 in frozen/measurements.'],
    }
    shutil.copy2(BENCH / 'lazy.patch', OUT / 'upstream-lazy.patch')
    for path in sorted([*RAW.glob('*.jsonl'), *RAW.glob('*.json')]):
        shutil.copy2(path, OUT / 'raw' / path.name)
    (OUT / 'measurements').mkdir(exist_ok=True)
    for path in sorted((HERE / 'results').glob('*')):
        if path.is_file() and path.stat().st_size < 3_000_000:
            shutil.copy2(path, OUT / 'measurements' / path.name)
    (OUT / 'MANIFEST.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in manifest.items() if k != 'packages'}, indent=2)[:2500])


if __name__ == '__main__':
    main()
