"""Development / calibration tasks. Used ONLY for runner smoke tests and difficulty calibration; never part of the scored suite."""
import random
from .base import code_task
from .answers import answer_task

TASKS = []

TASKS.append(code_task(
    id="DEV1-py-wordcount", category="dev", difficulty="medium", capabilities="python",
    prompt="Implement `top_words(text, n)` in words.py: return the n most frequent words (case-insensitive, words = runs of letters/apostrophes) as a list of (word, count), ordered by count descending then word ascending.",
    starter={"words.py": "def top_words(text, n):\n    raise NotImplementedError\n"},
    reference={"words.py": "import re\nfrom collections import Counter\n\n\ndef top_words(text, n):\n    c = Counter(w.lower() for w in re.findall(r\"[A-Za-z']+\", text))\n    return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:n]\n"},
    hidden={"hidden_test.py": "from words import top_words\nassert top_words(\"The cat; the DOG. don't stop, the cat\", 2) == [('the', 3), ('cat', 2)]\nassert top_words('b a b a c', 3) == [('a', 2), ('b', 2), ('c', 1)]\nassert top_words('', 5) == []\nprint('ALL PASSED')\n"},
    commands=[(["{py}", "hidden_test.py"], 30)],
    mutations=[("words.py", "-kv[1], kv[0]", "-kv[1], -len(kv[0])")]))


def _dev2():
    r = random.Random(1)
    rows = [(f"r{i}", r.choice("ABC"), r.randrange(1, 100)) for i in range(60)]
    csvt = "id,group,value\n" + "\n".join(f"{a},{b},{c}" for a, b, c in rows) + "\n"
    return {"data.csv": csvt}, sum(v for _, g, v in rows if g == "B")


TASKS.append(answer_task(
    id="DEV2-csv-sum", category="dev", difficulty="medium", capabilities="csv",
    prompt="data.csv has columns id,group,value. What is the sum of `value` over rows whose group is B?", build=_dev2, kind="int", wrong=["0"]))


def _dev3():
    return {"README.txt": "Create a file named hello.py that prints exactly: Hello, benchmark! and then run it.\n"}, None


from .base import Task, write_files, run, PY  # noqa: E402


def _score3(ws):
    if not (ws / "hello.py").exists():
        return False, "hello.py missing"
    rc, out = run([PY, "hello.py"], ws, timeout=20)
    return (rc == 0 and out.strip() == "Hello, benchmark!"), out[:80]


TASKS.append(Task(id="DEV3-hello-script", category="dev", difficulty="medium", capabilities="terminal",
                  prompt="Follow README.txt in the current directory.", setup=lambda ws: write_files(ws, _dev3()[0]), score=_score3,
                  reference=lambda ws: (ws / "hello.py").write_text("print('Hello, benchmark!')\n"),
                  wrong=[lambda ws: (ws / "hello.py").write_text("print('hello')\n")], budget_s=300))


from .base import code_task as _ct  # noqa: E402

TASKS.append(_ct(
    id="DEV4-py-interval-merge", category="dev", difficulty="hard", capabilities="python,edge-cases",
    prompt=("Implement `merge(intervals, gap=0)` in ivl.py. intervals: list of (start, end) integers with start <= end (inclusive). Merge intervals that overlap OR whose distance is <= gap "
            "(i.e. next.start - prev.end <= gap). Return a sorted list of merged (start, end) tuples. Invalid intervals (start > end) raise ValueError. Input must not be mutated."),
    starter={"ivl.py": "def merge(intervals, gap=0):\n    raise NotImplementedError\n"},
    reference={"ivl.py": "def merge(intervals, gap=0):\n    for s, e in intervals:\n        if s > e:\n            raise ValueError('bad interval')\n    out = []\n    for s, e in sorted(intervals):\n        if out and s - out[-1][1] <= gap:\n            out[-1] = (out[-1][0], max(out[-1][1], e))\n        else:\n            out.append((s, e))\n    return out\n"},
    hidden={"hidden_test.py": "from ivl import merge\nx=[(5,6),(1,3),(2,4)]\nassert merge(x)==[(1,4),(5,6)] and x==[(5,6),(1,3),(2,4)]\nassert merge(x,gap=1)==[(1,6)]\nassert merge([(1,2),(3,4)])==[(1,2),(3,4)]\nassert merge([(1,2),(3,4)],1)==[(1,4)]\nassert merge([])==[]\nassert merge([(1,10),(2,3)])==[(1,10)]\ntry:\n    merge([(3,1)]); raise SystemExit('no error')\nexcept ValueError: pass\nprint('ALL PASSED')\n"},
    commands=[(["{py}", "hidden_test.py"], 30)], mutations=[("ivl.py", "s - out[-1][1] <= gap", "s - out[-1][1] < gap")]))

_dev5 = [("For the garden project: the shed key is kept in the blue teapot and the watering day is Tuesday. Please write these two facts into a file garden_notes.txt in a scratch folder named scratch and show me its contents.", "Thanks. Which weekday is that watering day? One line."),
         ("Update on the garden project: the watering day moved to Friday. Please write that into garden_notes_update.txt in the scratch folder and show me the file.", "Thanks. Where was the shed key again? One line.")]
TASKS.append(answer_task(
    id="DEV5-xsession-garden", category="dev", difficulty="medium", capabilities="cross-session-memory",
    prompt="New conversation. Based on what I told you earlier about the garden project: where is the shed key kept, and which weekday is the (current) watering day? Answer as 'object|weekday', e.g. spoon|Monday.",
    build=lambda: ({}, "blue teapot|Friday"), kind="text", wrong=["blue teapot|Tuesday"], prelude=_dev5, budget_s=300))
