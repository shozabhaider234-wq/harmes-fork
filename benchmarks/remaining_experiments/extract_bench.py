"""Memory extraction and storage quality: normal conversations, nobody asks to remember anything, then the real
stored records are compared with the expected memories. Real model.

Arms: ``two`` = memd with its two tools (default settings), ``original`` = built-in file memory (the memory this
project started from), ``none`` = memory off, which only prices the conversation without extraction.

usage: python extract_bench.py [conversations] [arms]      e.g.  python extract_bench.py A,B,C two,original,none
       python extract_bench.py --score LOG                 re-score a recorded run
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import harness as h
from extraction_data import CONVERSATIONS
from extraction_heldout import HELD
from extraction_reconcile import RECONCILE

CONVERSATIONS.update(HELD)
CONVERSATIONS.update(RECONCILE)

HERE = Path(__file__).resolve().parent
WORKER = HERE / os.environ.get('EXTRACT_WORKER', 'extraction_worker.py')
NAMES = {'two': 'rxextmemd', 'original': 'rxextorig', 'none': 'rxextnone', 'two+review': 'rxextmemr',
         'original+review': 'rxextorir', 'base': 'rxextbase', 'base+review': 'rxextbasr', 'new': 'rxextnew',
         'checks': 'rxextchk', 'selective': 'rxextsel', 'cur': 'rxextcur', 'bg1': 'rxextbg1', 'bg5': 'rxextbg5', 'bg3': 'rxextbg3', 'bg8': 'rxextbg8',
         'A': 'rxcmpa', 'B': 'rxcmpb', 'C': 'rxcmpc', 'D': 'rxcmpd', 'N': 'rxcmpn', 'R': 'rxcmpr'}
KINDS = {'two': 'two', 'original': 'original', 'none': 'original', 'two+review': 'two', 'original+review': 'original',
         'base': 'two', 'base+review': 'two', 'new': 'two', 'checks': 'two', 'selective': 'two', 'cur': 'two', 'bg1': 'two', 'bg5': 'two', 'bg3': 'two', 'bg8': 'two',
         'A': 'original', 'B': 'two', 'C': 'two', 'D': 'two', 'N': 'original', 'R': 'two'}
# "+review": the background review is made to fire every 3 messages without a memory save instead of every 10.
# base = the code before the write checks and the selective review (git worktree BASE_REPO, its own plugin, checks off);
# new = this checkout with ``selective_review`` on and the review due every 3 messages.
# Architecture comparison (section 33): A original Hermes; B, C, D this checkout with background-only saving every
# five messages and memory.review_stop = reply, batch, single. N is memory off. The same model (GPT-6 Luna through the Codex provider), no procedural learning.
CODEX = {'model': {'provider': 'openai-codex', 'default': 'gpt-6-luna', 'base_url': 'https://chatgpt.com/backend-api/codex'}}
NO_LEARNING = {'learning': {'provider': 'none'}}
WT = Path('E:/AI_Project_Sem3/bench-tmp')
# arm -> another checkout the agent and its plugin run from (A: upstream f42f579cf8); the rest run from this one
ARM_REPO = {'A': WT / 'wt-orig'}
BG5 = {'nudge_interval': 5, 'selective_review': True, 'save_mode': 'background'}
COMPARE = {
    'A': {**CODEX},
    **{arm: {**CODEX, **NO_LEARNING, 'memory': {**BG5, 'review_stop': stop}}
       for arm, stop in (('B', 'reply'), ('C', 'batch'), ('D', 'single'))},
    'N': {**CODEX, 'memory': {'memory_enabled': False, 'user_profile_enabled': False}},
    # LLM reconciliation: D (single) plus memory.review_reconcile = llm.
    'R': {**CODEX, **NO_LEARNING, 'memory': {**BG5, 'review_stop': 'single', 'review_reconcile': 'llm'}},
}
SECTIONS = {'none': {'memory': {'memory_enabled': False, 'user_profile_enabled': False}},
            'two+review': {'memory': {'nudge_interval': 3}}, 'original+review': {'memory': {'nudge_interval': 3}},
            'base+review': {'memory': {'nudge_interval': 3}},
            'new': {'memory': {'nudge_interval': 3, 'selective_review': True}},
            'cur': {'memory': {'nudge_interval': 3, 'selective_review': True}},
            'bg1': {'memory': {'nudge_interval': 1, 'selective_review': True, 'save_mode': 'background'}},
            'bg3': {'memory': {'nudge_interval': 3, 'selective_review': True, 'save_mode': 'background'}},
            'bg8': {'memory': {'nudge_interval': 8, 'selective_review': True, 'save_mode': 'background'}},
            'bg5': {'memory': {'nudge_interval': 5, 'selective_review': True, 'save_mode': 'background'}},
            **COMPARE,
            'checks': {'memory': {'nudge_interval': 3}},
            'selective': {'memory': {'nudge_interval': 3, 'selective_review': True}}}
BASE_REPO = Path('E:/AI_Project_Sem3/bench-tmp/base-repo')
BASE_ARMS = ('base', 'base+review')
STOP = set('the a an and or of to in on for is are was were be been it its that this with as at by from our we i my me'.split())


def words(text):
    return {w for w in re.findall(r'[a-z0-9]+', text.lower()) if w not in STOP}


# --- reading what is stored -------------------------------------------------------------------------------------

def stored_records(name, arm):
    """Every stored record as ``{content, target, kind, origin}``, read from the real files and database."""
    home = h.profile(name)
    if arm == 'two':
        path = home / 'memd' / 'memories.db'
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as db:
            rows = db.execute('SELECT namespace, payload FROM memories ORDER BY rowid').fetchall()
        out = []
        for namespace, payload in rows:
            record = json.loads(payload)
            metadata = record.get('metadata') or {}
            # What this record's text replaced, from either mechanism, to check overwrites by hand.
            replaced = [past['content'] for past in json.loads(metadata.get('history') or '[]')]
            if metadata.get('previous_content'):
                replaced.append(metadata['previous_content'])
            out.append({'content': record['content'], 'target': 'user' if namespace.endswith(':user') else 'memory',
                        'kind': record.get('kind', 'semantic'), 'origin': metadata.get('write_origin', ''),
                        'replaced': replaced})
        return out
    out = []
    for filename, target in (('MEMORY.md', 'memory'), ('USER.md', 'user')):
        path = home / 'memories' / filename
        if path.exists():
            out += [{'content': e.strip(), 'target': target, 'kind': 'semantic', 'origin': ''}
                    for e in path.read_text(encoding='utf-8-sig').split('\n§\n') if e.strip()]
    return out


# --- scoring ----------------------------------------------------------------------------------------------------

def hits(gold, records):
    return [r for r in records if all(re.search(p, r['content'], re.I) for p in gold.match)]


def clusters(records, threshold=0.6):
    """Groups of near-identical records (word overlap), as lists of indexes."""
    parent = list(range(len(records)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    sets = [words(r['content']) for r in records]
    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            union = sets[i] | sets[j]
            if union and len(sets[i] & sets[j]) / len(union) >= threshold:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(records)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def one_per_record(golds, matches):
    """``{record index: gold id}``: as many gold facts as possible when a record may be credited with only one."""
    owner = {}

    def assign(gold, seen):
        for i in matches[gold]:
            if i not in seen:
                seen.add(i)
                if i not in owner or assign(owner[i], seen):
                    owner[i] = gold
                    return True
        return False

    for gold in golds:
        assign(gold, set())
    return owner


def classify(conv, records):
    """One class per record, the first that applies: ``irrelevant`` (should not have been kept), ``stale`` (an outdated
    value stated as current), ``copy`` (near-identical to an earlier record), ``useful`` (credited with a gold fact, or
    a reasonable extra), ``repeat`` (states only facts other records are credited with) or ``irrelevant`` (nothing
    expected). Returns the classes, the records that bundle several facts, and the facts credited one per record."""
    def matched(gold, i):
        return all(re.search(p, records[i]['content'], re.I) for p in gold.match)

    def any_of(patterns, i):
        return any(re.search(p, records[i]['content'], re.I) for p in patterns)

    facts = [g for g in conv.gold if not g.context]
    classes = [None] * len(records)
    for group in clusters(records):
        for i in sorted(group)[1:]:
            classes[i] = 'copy'
    for i, record in enumerate(records):
        if any_of(conv.avoid, i):
            classes[i] = 'irrelevant'
        elif any(g.stale and re.search(g.stale, record['content'], re.I)
                 and not re.search(g.history or r'$^', record['content'], re.I) for g in conv.gold):
            classes[i] = 'stale'
    usable = [i for i in range(len(records)) if classes[i] is None]
    owner = one_per_record([g.id for g in facts], {g.id: [i for i in usable if matched(g, i)] for g in facts})
    topics = [g for g in conv.gold if g.context and any(matched(g, i) for i in usable)]
    for i in usable:
        if i in owner or any_of(conv.allowed, i):
            classes[i] = 'useful'
        elif any(matched(g, i) for g in facts):
            classes[i] = 'repeat'
        elif any(matched(g, i) for g in topics):
            classes[i] = 'useful'
        else:
            classes[i] = 'irrelevant'
    bundles = [i for i in range(len(records)) if sum(matched(g, i) for g in facts) > 1]
    return classes, bundles, len(owner) + len(topics)


def score(conv, records):
    total = len(records)
    per_gold, claimed = {}, set()
    for gold in conv.gold:
        found = hits(gold, records)
        per_gold[gold.id] = {'found': bool(found), 'copies': len(found)}
        claimed |= {id(r) for r in found}
        if found:
            per_gold[gold.id]['target_ok'] = gold.target is None or found[0]['target'] == gold.target
            per_gold[gold.id]['kind_ok'] = found[0]['kind'] == gold.kind
        if gold.stale:
            stale = [r for r in records if re.search(gold.stale, r['content'], re.I)
                     and not re.search(gold.history or r'$^', r['content'], re.I)]
            per_gold[gold.id]['stale_left'] = len(stale)
    allowed = [r for r in records if id(r) not in claimed and any(re.search(p, r['content'], re.I) for p in conv.allowed)]
    polluted = [r for r in records if any(re.search(p, r['content'], re.I) for p in conv.avoid)]
    unmatched = [r for r in records if id(r) not in claimed and r not in allowed and r not in polluted]
    classes, bundles, distinct = classify(conv, records)
    updates = [g for g in conv.gold if g.stale]
    found_gold = [g for g in conv.gold if per_gold[g.id]['found']]
    return {
        'records': total, 'gold': len(conv.gold), 'recalled': len(found_gold),
        'recalled_distinct': distinct, 'useful_records': classes.count('useful'),
        'bundles': len(bundles), 'copies': classes.count('copy'), 'repeats': classes.count('repeat'),
        'stale_records': classes.count('stale'), 'irrelevant': classes.count('irrelevant'),
        'chars': sum(len(r['content']) for r in records),
        'target_checked': sum(1 for g in found_gold if g.target),
        'target_right': sum(1 for g in found_gold if g.target and per_gold[g.id]['target_ok']),
        'kind_checked': len(found_gold), 'kind_right': sum(per_gold[g.id]['kind_ok'] for g in found_gold),
        'episodic_expected': sum(g.kind == 'episodic' for g in conv.gold),
        'episodic_right': sum(1 for g in found_gold if g.kind == 'episodic' and per_gold[g.id]['kind_ok']),
        'updates': len(updates),
        'updates_right': sum(1 for g in updates if per_gold[g.id]['found'] and not per_gold[g.id]['stale_left']),
        'redundant': classes.count('copy') + classes.count('repeat'), 'polluted': len(polluted),
        'polluted_texts': [r['content'] for r in polluted], 'unmatched_texts': [r['content'] for r in unmatched],
        'per_gold': per_gold,
    }


# --- running ----------------------------------------------------------------------------------------------------

def usage(name):
    """Everything this profile's usage records show: main sessions plus auxiliary calls and review jobs."""
    zero = dict.fromkeys(('calls', 'uncached', 'cached', 'output'), 0)
    if not (h.profile(name) / 'state.db').exists():
        return {'main': dict(zero), 'aux': {}, 'review_jobs': {'jobs': 0}}
    with closing(h._db(name)) as db:
        main = db.execute('SELECT COALESCE(SUM(api_call_count),0), COALESCE(SUM(input_tokens),0), '
                          'COALESCE(SUM(cache_read_tokens),0), COALESCE(SUM(output_tokens),0) FROM sessions').fetchone()
        aux = db.execute("SELECT task, SUM(api_call_count), SUM(input_tokens), SUM(cache_read_tokens), SUM(output_tokens) "
                         "FROM session_model_usage WHERE task != '' GROUP BY task").fetchall()
    out = {'main': dict(zip(('calls', 'uncached', 'cached', 'output'), main)),
           'aux': {t: dict(zip(('calls', 'uncached', 'cached', 'output'), v)) for t, *v in aux}}
    queue = h.profile(name) / 'review_queue.sqlite3'
    jobs = {'jobs': 0, 'completed': 0, 'permanently_failed': 0, 'raw_usage': []}
    if queue.is_file():
        with closing(sqlite3.connect(queue.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as db:
            for status, usage_text in db.execute('SELECT status, usage FROM review_jobs'):
                jobs['jobs'] += 1
                jobs['completed'] += status == 'completed'
                jobs['permanently_failed'] += status == 'permanently-failed'
                jobs['raw_usage'].append(usage_text)
    out['review_jobs'] = jobs
    return out


def old_plugin(name):
    """The plugin as it was before the write checks, with the checks off in its settings."""
    home = h.profile(name)
    for item in (BASE_REPO / 'memd' / 'clients' / 'python').glob('*.py'):
        shutil.copy2(item, home / 'plugins' / 'hermes-memd' / item.name)
    (home / 'plugins' / 'hermes-memd' / 'write_checks.py').unlink(missing_ok=True)
    config = json.loads((home / 'memd.json').read_text(encoding='utf-8'))
    config['write_checks'] = False
    (home / 'memd.json').write_text(json.dumps(config), encoding='utf-8')


def checks_off(name):
    """This checkout's plugin with only the write checks switched off in its settings."""
    path = h.profile(name) / 'memd.json'
    config = json.loads(path.read_text(encoding='utf-8'))
    config['write_checks'] = False
    path.write_text(json.dumps(config), encoding='utf-8')


def wipe(name, kind, seed=((), (), ())):
    h.reset(name, kind, *seed)
    for pattern in ('review_queue.sqlite3*', 'learning'):
        for path in h.profile(name).glob(pattern):
            shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)


def converse(name, conv, repo):
    turns = h.BENCH / f'turns-{conv.id}-{name}.json'  # arms may run side by side
    turns.write_text(json.dumps(conv.turns), encoding='utf-8')
    done = subprocess.run([h.venv_python(), '-I', str(WORKER), str(h.profile(name)), str(repo), str(turns)],
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=7200,
                          cwd=h.BENCH, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    if done.returncode or '@@' not in done.stdout:
        raise RuntimeError((done.stdout + done.stderr)[-2500:])
    return json.loads(done.stdout.split('@@', 1)[1].splitlines()[0])


def remembered(name, conv):
    """Fresh sessions, one question each: is the stored memory enough to answer?"""
    out = []
    for gold_id, question, pattern in conv.retention:
        row = h.turn(name, question)
        out.append({'gold': gold_id, 'question': question, 'answer': row['answer'][:300],
                    'ok': 'failed' not in row and bool(re.search(pattern, row['answer'], re.I)),
                    'tool_calls': [c.split(' ')[0] for c in row['calls']], 'tokens': h.tokens(row)})
    return out


def run(conv_ids, arms):
    log = h.BENCH / os.environ.get('EXTRACT_LOG', 'extraction.jsonl')
    h.BENCH.mkdir(parents=True, exist_ok=True)
    done = {(r['arm'], r['conversation']) for r in map(json.loads, log.open(encoding='utf-8'))} if log.exists() else set()
    for arm in arms:
        name = NAMES[arm]
        if not h.profile(name).exists():
            if arm in ARM_REPO:
                os.environ['PLUGIN_SOURCE'] = str(ARM_REPO[arm] / 'memd' / 'clients' / 'python')
            else:
                os.environ.pop('PLUGIN_SOURCE', None)
            h.create(name, KINDS[arm], SECTIONS.get(arm))
            if arm in BASE_ARMS:
                old_plugin(name)
            if arm == 'selective':
                checks_off(name)
    try:
        for conv_id in conv_ids:
            conv = CONVERSATIONS[conv_id]
            for arm in arms:
                if (arm, conv_id) in done:
                    continue
                name = NAMES[arm]
                wipe(name, KINDS[arm], conv.seed)
                started = time.time()
                for attempt in (1, 2):
                    try:
                        session = converse(name, conv, BASE_REPO if arm in BASE_ARMS else ARM_REPO.get(arm, h.REPO))
                        break
                    except Exception as error:  # a rate limit or a standby: start the conversation again
                        print('conversation failed', arm, conv_id, attempt, str(error)[-400:].replace('\n', ' '), flush=True)
                        wipe(name, KINDS[arm], conv.seed)
                else:
                    continue
                row = {'arm': arm, 'conversation': conv_id, 'seconds': round(time.time() - started),
                       'cost': usage(name), 'turns': session['turns']}
                if arm != 'none':
                    records = stored_records(name, KINDS[arm])
                    row['records'] = records
                    row['score'] = score(conv, records)
                    row['retention'] = remembered(name, conv)
                with log.open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps(row) + '\n')
                print(arm, conv_id, 'records', len(row.get('records', [])), 'recalled',
                      row.get('score', {}).get('recalled'), '/', len(conv.gold), 'main calls',
                      row['cost']['main']['calls'], 'review jobs', row['cost']['review_jobs']['jobs'], flush=True)
    finally:
        for arm in arms:
            if h.profile(NAMES[arm]).exists():
                h.delete(NAMES[arm])


if __name__ == '__main__':
    if sys.argv[1:2] == ['--score']:
        for line in open(sys.argv[2], encoding='utf-8'):
            row = json.loads(line)
            if 'records' in row:
                print(row['arm'], row['conversation'], json.dumps(score(CONVERSATIONS[row['conversation']], row['records']))[:400])
    else:
        run(sys.argv[1].split(',') if len(sys.argv) > 1 else ['A', 'B', 'C'],
            sys.argv[2].split(',') if len(sys.argv) > 2 else ['two', 'original', 'none'])
