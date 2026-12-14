"""Real-model completer for the outcome evaluator: GPT-6 Luna through the existing Codex provider.

It goes through the same ``PluginLlm.complete_structured`` code path the plugin uses (``ctx.llm``); only the final
transport is replaced so the raw usage block (cached tokens included) can be read, which ``PluginLlm`` drops.
"""
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
os.environ.setdefault('HERMES_HOME', str(Path(os.environ['LOCALAPPDATA']) / 'hermes'))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'memd' / 'clients' / 'python'))

from agent.plugin_llm import PluginLlm  # noqa: E402

PROVIDER, MODEL = 'openai-codex', 'gpt-6-luna'
RAW = []  # one entry per call: raw usage and wall-clock seconds


def _num(obj, *names):
    for name in names:
        value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        if value:
            return int(value)
    return 0


def _caller(**kw):
    from agent.auxiliary_client import call_llm
    started = time.perf_counter()
    response = call_llm(task=None, provider=PROVIDER, model=MODEL, messages=kw['messages'],
                        temperature=kw['temperature'], max_tokens=kw['max_tokens'], timeout=kw['timeout'] or 180,
                        extra_body=kw['extra_body'])
    usage = getattr(response, 'usage', None)
    details = (usage.get('input_tokens_details') or usage.get('prompt_tokens_details')) if isinstance(usage, dict) else (
        getattr(usage, 'input_tokens_details', None) or getattr(usage, 'prompt_tokens_details', None))
    inp = _num(usage, 'input_tokens', 'prompt_tokens')
    out = _num(usage, 'output_tokens', 'completion_tokens')
    cached = _num(details, 'cached_tokens') if details else 0
    RAW.append({'input': inp, 'cached': cached, 'output': out, 'seconds': time.perf_counter() - started})
    shim = SimpleNamespace(choices=response.choices, model=getattr(response, 'model', MODEL),
                           usage={'prompt_tokens': inp, 'completion_tokens': out, 'cache_read_input_tokens': cached})
    return PROVIDER, MODEL, shim


def completer():
    llm = PluginLlm(plugin_id='hermes-memd', sync_caller=_caller)

    def complete(instructions, payload, schema):
        result = llm.complete_structured(
            instructions=instructions, input=[{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}],
            json_schema=schema, temperature=0, purpose='prime_outcome_detection')
        if result.content_type != 'json' or not isinstance(result.parsed, dict):
            raise ValueError('evaluator returned no structured answer: ' + result.text[:200])
        usage = RAW[-1]
        return result.parsed, {'input_tokens': usage['input'], 'cached_tokens': usage['cached'],
                               'uncached_tokens': max(0, usage['input'] - usage['cached']),
                               'output_tokens': usage['output'], 'provider': result.provider, 'model': result.model}
    return complete
