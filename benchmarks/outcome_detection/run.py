"""Targeted benchmark of automatic outcome detection: manual labels vs per-objective LLM vs hybrid.

usage: python run.py [arms=B,C] [out.json]     (real model calls; needs the Codex login of this machine)
"""
import json
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import model
import importlib, os
scenarios = importlib.import_module(os.environ.get("SCEN", "scenarios"))
from outcome_detection import detect_session
from prime_learning import PrimeLearner

CLASSES = ('success', 'failure', 'partial', 'unknown')


def experiences(scenario, session_of=None):
    session_of = session_of or (lambda i, t: scenario_session(scenario, i))
    out = []
    for index, t in enumerate(scenario['turns']):
        tools = [{'tool_call_id': f'c{index}{k}', 'tool': x['tool'], 'args': x['args'][:160],
                  'status': 'error' if '"exit_code": 1' in x['result'] or '"error"' in x['result'] else 'ok',
                  'exit_code': (json.loads(x['result']).get('exit_code')), 'result': _body(x['result'])}
                 for k, x in enumerate(t['tools'])]
        item = {'experience_id': f"s{scenario['id']}t{index}", 'task_id': f"s{scenario['id']}t{index}",
                'session_id': session_of(index, t), 'scope': 'global', 'task_instructions': t['user'],
                'final_response': t['reply'], 'execution_status': 'completed', 'objective_outcome': None,
                'evaluation_status': 'pending_human_label', 'evidence': {'tools': tools}}
        if t['verification']:
            item['verification'] = t['verification']
        out.append(item)
    return out


def _body(raw):
    data = json.loads(raw)
    return str(data.get('output') or data.get('content') or data.get('error') or '')[-280:]


def scenario_session(scenario, index):
    return f"sess{scenario['id']}"


def run_arm(arm, tmp):
    learner = PrimeLearner(Path(tmp) / f'{arm}.json')
    complete = model.completer()
    calls_before, rows = len(model.RAW), []
    if arm == 'A':
        for s in scenarios.S:
            for e in experiences(s):
                learner.observe(e)
        return learner, {'llm_calls': 0}
    started = time.perf_counter()
    for s in scenarios.S:
        if arm == 'C':
            for e in experiences(s):
                learner.observe(e)
            detect_session(learner, f"sess{s['id']}", complete, min_confidence=0.6)
        else:  # B: one evaluation per completed objective, no deterministic shortcut, no gate (oracle segmentation)
            for objective in sorted({t['obj'] for t in s['turns']}):
                members = [i for i, t in enumerate(s['turns']) if t['obj'] == objective]
                for e in experiences(s, lambda i, t, o=objective: f"sess{s['id']}-o{o}"):
                    if s['turns'][int(e['experience_id'].split('t')[-1])]['obj'] == objective:
                        learner.observe(e)
                detect_session(learner, f"sess{s['id']}-o{objective}", complete, min_confidence=0.6,
                               use_gate=False, use_deterministic=False)
    raw = model.RAW[calls_before:]
    return learner, {'llm_calls': len(raw), 'input': sum(r['input'] for r in raw), 'cached': sum(r['cached'] for r in raw),
                     'uncached': sum(r['input'] - r['cached'] for r in raw), 'output': sum(r['output'] for r in raw),
                     'seconds': round(sum(r['seconds'] for r in raw), 1), 'wall': round(time.perf_counter() - started, 1)}


def score(learner):
    stored = learner._read()['experiences']
    cm, rows, link_ok, link_total, link_wrong = Counter(), [], 0, 0, 0
    for s in scenarios.S:
        for i, t in enumerate(s['turns']):
            e = stored[f"s{s['id']}t{i}"]
            pred = e.get('outcome') or 'unknown'
            cm[(t['gold'], pred)] += 1
            rows.append({'id': f"{s['id']}.{i}", 'category': s['category'], 'gold': t['gold'], 'pred': pred,
                         'source': e.get('outcome_source'), 'evidence': e.get('outcome_evidence'), 'conf': e.get('outcome_confidence')})
        for later, (earlier, kind) in s['links'].items():
            link_total += 1
            fb = stored[f"s{s['id']}t{later}"].get('feedback_on') or {}
            link_ok += int(fb.get('experience_id') == f"s{s['id']}t{earlier}" and fb.get('kind') == kind)
    n = sum(cm.values())
    per = {}
    for c in CLASSES:
        tp = cm[(c, c)]
        pp = sum(v for (g, p), v in cm.items() if p == c)
        gp = sum(v for (g, p), v in cm.items() if g == c)
        per[c] = {'precision': round(tp / pp, 3) if pp else None, 'recall': round(tp / gp, 3) if gp else None, 'gold': gp, 'pred': pp}
    return {'turns': n, 'accuracy': round(sum(cm[(c, c)] for c in CLASSES) / n, 3), 'per_class': per,
            'false_success': sum(v for (g, p), v in cm.items() if p == 'success' and g != 'success'),
            'false_failure': sum(v for (g, p), v in cm.items() if p == 'failure' and g != 'failure'),
            'unknown_appropriate': f"{cm[('unknown', 'unknown')]}/{sum(v for (g, p), v in cm.items() if g == 'unknown')}",
            'known_turns_left_unknown': sum(v for (g, p), v in cm.items() if p == 'unknown' and g != 'unknown'),
            'feedback_links_correct': f'{link_ok}/{link_total}', 'matrix': {f'{g}->{p}': v for (g, p), v in sorted(cm.items())}}, rows


def main():
    arms = (sys.argv[1] if len(sys.argv) > 1 else 'A,B,C').split(',')
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name('results.json')
    result = {'model': f'{model.MODEL} via {model.PROVIDER}', 'scenarios': len(scenarios.S),
              'turns': sum(len(s['turns']) for s in scenarios.S), 'arms': {}}
    with tempfile.TemporaryDirectory() as tmp:
        for arm in arms:
            learner, cost = run_arm(arm, tmp)
            metrics, rows = score(learner)
            result['arms'][arm] = {'cost': cost, 'metrics': metrics, 'rows': rows,
                                   'ledger': learner._read()['outcome_detection_runs']}
            print(arm, json.dumps({**cost, 'acc': metrics['accuracy'], 'false_success': metrics['false_success'],
                                   'false_failure': metrics['false_failure']}), flush=True)
    out.write_text(json.dumps(result, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
