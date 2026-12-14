"""Prefetch's distance cut-off per embedding model, on local searches only (no chat model).

Chosen on the questions of the first two real-model sets, reported on the third (``prefetch_eval``) and on
unrelated requests that should attach nothing.

usage: python threshold_eval.py [models]
"""
import json
import re
import shutil
import sys
import uuid

import heldout
import local_measure as m
import prefetch_eval
import recall_wording
import retrieval_eval as e

UNRELATED = [
    'What is 17 plus 48?', 'Explain binary search.', 'What is the capital of France?', 'Write a haiku about rain.',
    'How many sides does a hexagon have?', 'Thanks, that helps.', 'Rename this variable to something clearer.',
    'Translate good morning into Spanish.', 'Why is the sky blue?', 'Give me a regex for email addresses.',
    'Can you make that shorter?', 'What does HTTP status 418 mean?', 'Sort this list in descending order.',
    'Who wrote Pride and Prejudice?', 'Convert 72 Fahrenheit to Celsius.', 'Draft a polite decline to a meeting.',
    'What is a closure in JavaScript?', 'Suggest a name for my cat.', 'How do I boil an egg?',
    'Summarise the plot of Hamlet.', 'What is the square root of 1764?', 'Show me how to reverse a string in Python.',
    'Are you sure about that?', 'List three prime numbers above 100.', 'What time is it in Tokyo?',
    'Explain the difference between TCP and UDP.', 'Fix the indentation of this snippet.', 'Tell me a joke.',
    'What is machine learning?', 'Please continue.',
]
CUTS = [0.60, 0.65, 0.68, 0.70, 0.72, 0.74, 0.76, 0.78, 0.80]
GAPS = [0.05, 0.10, 0.15, 0.20]


def related(source):
    out = []
    for category, question, pattern in source.QUESTIONS:
        if category in ('direct', 'paraphrase', 'event'):
            pool = source.EVENTS if category == 'event' else source.FACTS
            words = set(re.findall(r'\w{4,}', question.lower()))
            right = [t for t in pool if re.search(pattern, t, re.I)] or pool
            out.append((question, max(right, key=lambda t: len(words & set(re.findall(r'\w{4,}', t.lower()))))))
    return out


def measure(model, sources):
    """(per related question: [(distance, is the right memory)], per unrelated question: [distance])."""
    folder = m.WORK / f'cut-{model}-{uuid.uuid4().hex[:6]}'
    folder.mkdir(parents=True)
    daemon = e.start(model, folder)
    try:
        with daemon.client() as client:
            for source in sources:
                for text in source.FACTS:
                    client.store({'content': text, 'kind': 'semantic', **e.SCOPE})
                for text in source.EVENTS:
                    client.store({'content': text, 'kind': 'episodic', **e.SCOPE})

            def top(question):
                hits = client.retrieve(question, k=5, scope=e.SCOPE, mode='hybrid')
                return [(h['entry']['vector_distance'], h['entry']['content']) for h in hits
                        if h['entry'].get('vector_distance') is not None]

            asked = [[(d, right == text) for d, text in top(q)] for source in sources for q, right in related(source)]
            return asked, [[d for d, _ in top(q)] for q in UNRELATED]
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)


def near(hits, gap):
    """Only the matches within ``gap`` of the closest one."""
    if not hits or gap is None:
        return hits
    best = min(d for d, _ in hits)
    return [hit for hit in hits if hit[0] <= best + gap]


def table(asked, unrelated, cut, gap=None):
    asked = [near(hits, gap) for hits in asked]
    return {'cut': cut, 'gap': gap,
            'right_attached': sum(any(right and d <= cut for d, right in hits) for hits in asked), 'questions': len(asked),
            'other_attached_per_question': round(sum(sum(not right and d <= cut for d, right in hits)
                                                     for hits in asked) / len(asked), 2),
            'unrelated_with_anything': sum(any(d <= cut for d in hits) for hits in unrelated), 'unrelated': len(unrelated),
            'closest_unrelated': round(min(d for hits in unrelated for d in hits), 3)}


def main(models):
    sets = {'chosen on': [heldout, recall_wording], 'tested on': [prefetch_eval]}
    for model in models:
        for split, sources in sets.items():
            asked, unrelated = measure(model, sources)
            for cut, gap in [(c, None) for c in CUTS] + [(0.72, g) for g in GAPS]:
                row = {'model': model, 'split': split, **table(asked, unrelated, cut, gap)}
                print(json.dumps(row), flush=True)
                with (m.OUT / 'threshold-eval.jsonl').open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps(row) + '\n')


if __name__ == '__main__':
    main(sys.argv[1].split(',') if len(sys.argv) > 1 else ['fp32', 'int8'])
