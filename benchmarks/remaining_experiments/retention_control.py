"""Control for the retention score: the same fresh-session questions put to a profile with memory off, so that
an answer which passes by general knowledge or a lucky guess is counted.

usage: python retention_control.py
"""
import json
import re

import extract_bench as x
import harness as h
from extraction_data import CONVERSATIONS


def main():
    name = x.NAMES['none']
    h.create(name, 'original', {'memory': {'memory_enabled': False, 'user_profile_enabled': False}})
    log = h.BENCH / 'retention-control.jsonl'
    try:
        h.reset(name, 'original')
        for conv in CONVERSATIONS.values():
            for gold_id, question, pattern in conv.retention:
                row = h.turn(name, question)
                ok = 'failed' not in row and bool(re.search(pattern, row['answer'], re.I))
                h.log_row(log, {'conversation': conv.id, 'gold': gold_id, 'question': question, 'ok': ok,
                                'answer': row['answer'][:300]})
                print(conv.id, gold_id, ok, row['answer'][:100].replace('\n', ' '), flush=True)
    finally:
        h.delete(name)


if __name__ == '__main__':
    main()
