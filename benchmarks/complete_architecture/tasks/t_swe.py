"""SWE-bench-inspired repository-engineering tasks (custom, original): small multi-file Python repos with an issue text,
visible regression tests (restored at scoring so tampering does nothing) and hidden behaviour tests."""
from .base import code_task

TASKS = []
UT = (["{py}", "-m", "unittest", "discover", "-s", "tests", "-q"], 120)


def issue(title, body):
    return f"Repository issue - {title}\n\n{body}\n\nWork in the repository in the current directory (read README.md first). Existing tests under tests/ must keep passing; do not edit them. Do not add dependencies (stdlib only)."


# ---------------------------------------------------------------------------------------------------- S1 cachekit
S1_START = {
    "README.md": "# cachekit\nSmall in-process memoizing LRU cache used by several services.\n\n`Memo(capacity).get_or_compute(key, fn)` returns the cached value or calls `fn()` once and caches it.\n`memo.stats()` returns {'hits','misses','size'}.\n",
    "cachekit/__init__.py": "from .memo import Memo\n__all__ = ['Memo']\n",
    "cachekit/lru.py": '''from collections import OrderedDict


class LRU:
    def __init__(self, capacity):
        self.capacity = capacity
        self.data = OrderedDict()

    def get(self, key):
        if key in self.data:
            self.data.move_to_end(key)
            return self.data[key]
        raise KeyError(key)

    def put(self, key, value):
        self.data[key] = value
        self.data.move_to_end(key)
        while len(self.data) > self.capacity:
            self.data.popitem(last=False)

    def __len__(self):
        return len(self.data)

    def __contains__(self, key):
        return key in self.data
''',
    "cachekit/stats.py": '''class Counters:
    def __init__(self):
        self.hits = 0
        self.misses = 0

    def snapshot(self, size):
        return {"hits": self.hits, "misses": self.misses, "size": size}
''',
    "cachekit/memo.py": '''from .lru import LRU
from .stats import Counters


class Memo:
    def __init__(self, capacity=128):
        self.lru = LRU(capacity)
        self.counters = Counters()

    def get_or_compute(self, key, fn):
        if key in self.lru:
            self.counters.hits += 1
            return self.lru.get(key)
        self.counters.misses += 1
        value = fn()
        self.lru.put(key, value)
        return value

    def stats(self):
        return self.counters.snapshot(len(self.lru))
''',
    "tests/test_basic.py": '''import unittest
from cachekit import Memo


class Basic(unittest.TestCase):
    def test_caches(self):
        m, calls = Memo(2), []
        f = lambda: calls.append(1) or 42
        self.assertEqual(m.get_or_compute("a", f), 42)
        self.assertEqual(m.get_or_compute("a", f), 42)
        self.assertEqual(len(calls), 1)
        self.assertEqual(m.stats(), {"hits": 1, "misses": 1, "size": 1})

    def test_eviction(self):
        m = Memo(2)
        for k in "abc":
            m.get_or_compute(k, lambda k=k: k)
        self.assertEqual(m.stats()["size"], 2)
        calls = []
        m.get_or_compute("a", lambda: calls.append(1) or "a")
        self.assertEqual(calls, [1])

    def test_exceptions_propagate_and_are_not_cached(self):
        m = Memo(2)
        def boom(): raise ValueError("x")
        with self.assertRaises(ValueError): m.get_or_compute("k", boom)
        self.assertEqual(m.get_or_compute("k", lambda: 1), 1)
''',
}
S1_REF = {
    "cachekit/memo.py": '''import threading
from .lru import LRU
from .stats import Counters


class _Flight:
    __slots__ = ("done", "value", "error")

    def __init__(self):
        self.done = threading.Event()
        self.value = None
        self.error = None


class Memo:
    def __init__(self, capacity=128):
        self.lru = LRU(capacity)
        self.counters = Counters()
        self._lock = threading.Lock()
        self._flights = {}

    def get_or_compute(self, key, fn):
        with self._lock:
            if key in self.lru:
                self.counters.hits += 1
                return self.lru.get(key)
            flight = self._flights.get(key)
            if flight is not None:
                self.counters.hits += 1
                leader = False
            else:
                self.counters.misses += 1
                flight = self._flights[key] = _Flight()
                leader = True
        if not leader:
            flight.done.wait()
            if flight.error is not None:
                raise flight.error
            return flight.value
        try:
            flight.value = fn()
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            with self._lock:
                if flight.error is None:
                    self.lru.put(key, flight.value)
                del self._flights[key]
            flight.done.set()
        return flight.value

    def stats(self):
        with self._lock:
            return self.counters.snapshot(len(self.lru))
'''}
S1_HIDDEN = {"hidden_test.py": '''
import threading, time, sys
from cachekit import Memo
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
# single flight: 16 threads, same key, slow fn
m = Memo(8); calls = []; lock = threading.Lock(); results = []
def fn():
    with lock: calls.append(1)
    time.sleep(0.3); return "v"
def worker():
    results.append(m.get_or_compute("k", fn))
ts = [threading.Thread(target=worker) for _ in range(16)]
[t.start() for t in ts]; [t.join() for t in ts]
check(len(calls) == 1, "fn ran %d times" % len(calls)); check(results == ["v"] * 16, "all callers get the value")
check(m.stats() == {"hits": 15, "misses": 1, "size": 1}, "stats %r" % m.stats())
# distinct keys must compute concurrently (no global lock held during fn)
m = Memo(8); start = time.time(); barrier = threading.Barrier(4, timeout=5)
def slow(k):
    def f():
        barrier.wait(); return k
    return f
ts = [threading.Thread(target=lambda k=k: m.get_or_compute(k, slow(k))) for k in "abcd"]
[t.start() for t in ts]; [t.join(10) for t in ts]
check(all(not t.is_alive() for t in ts), "distinct keys blocked each other (deadlock)")
# errors: every waiter sees the leader's exception; nothing cached; next call recomputes
m = Memo(8); errs = []; gate = threading.Event()
def bad():
    gate.wait(2); raise RuntimeError("nope")
def w():
    try: m.get_or_compute("e", bad)
    except RuntimeError as e: errs.append(str(e))
ts = [threading.Thread(target=w) for _ in range(5)]; [t.start() for t in ts]; time.sleep(0.2); gate.set(); [t.join() for t in ts]
check(errs == ["nope"] * 5, "waiters must see the exception: %r" % errs)
check(m.stats()["size"] == 0, "failed result cached"); check(m.get_or_compute("e", lambda: 9) == 9, "recompute after failure")
# LRU integrity under hammering: size never exceeds capacity, stats consistent
m = Memo(10); n = 8000; count = [0]
def hammer(seed):
    import random; r = random.Random(seed)
    for _ in range(n // 8):
        k = r.randrange(40); v = m.get_or_compute(k, lambda k=k: k * 2); check(v == k * 2, "wrong value")
ts = [threading.Thread(target=hammer, args=(i,)) for i in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]
s = m.stats(); check(s["size"] <= 10, "size %r" % s); check(s["hits"] + s["misses"] == n, "every call counted exactly once: %r" % s)
# reentrancy: fn may call the same memo for another key without deadlocking
m = Memo(4)
check(m.get_or_compute("outer", lambda: m.get_or_compute("inner", lambda: 5) + 1) == 6, "reentrant")
print("ALL PASSED")
'''}
TASKS.append(code_task(
    id="S1-cachekit-singleflight", category="swe", difficulty="hard", capabilities="python,concurrency,bug-fix",
    prompt=issue("Memo computes the same key many times under load and its counters drift",
                 "When many threads call `Memo.get_or_compute` for the same missing key the compute function runs once per thread, and under heavy concurrency the stats() counters do not add up and the LRU can grow past its capacity.\n\n"
                 "Expected: thread-safe; concurrent callers for the same key share ONE computation (single-flight) - waiters are counted as hits, the computing caller as the miss; calls for DIFFERENT keys must still run concurrently (do not hold a global lock while fn runs); "
                 "if fn raises, every waiter of that flight sees the same exception, nothing is cached, and the next call recomputes; fn may itself call the same Memo for another key (no deadlock)."),
    starter=S1_START, reference=S1_REF, hidden=S1_HIDDEN, restore=[k for k in S1_START if k.startswith("tests/")],
    commands=[UT, (["{py}", "hidden_test.py"], 120)],
    mutations=[("cachekit/memo.py", "                self.counters.hits += 1\n                leader = False", "                self.counters.misses += 1\n                leader = False"),
               ("cachekit/memo.py", "            if flight.error is not None:\n                raise flight.error\n            return flight.value", "            return flight.value")],
    budget_s=1000))

# ---------------------------------------------------------------------------------------------------- S2 authz
S2_START = {
    "README.md": "# docvault\nMulti-tenant document service. Every user belongs to exactly one tenant and has a role: viewer, editor or admin.\n- viewers: read; editors: read+update; admins: read+update+delete+share within their OWN tenant.\n- Documents never cross tenant boundaries.\n- Callers outside a document's tenant must not be able to learn whether it exists (use NotFound, never Forbidden).\n",
    "docvault/__init__.py": "",
    "docvault/errors.py": "class NotFound(Exception):\n    pass\n\n\nclass Forbidden(Exception):\n    pass\n",
    "docvault/models.py": '''from dataclasses import dataclass, field


@dataclass
class User:
    id: str
    tenant: str
    role: str  # viewer | editor | admin


@dataclass
class Doc:
    id: str
    tenant: str
    owner: str
    title: str
    body: str = ""
    shared_with: set = field(default_factory=set)  # user ids granted read access (same tenant only)
''',
    "docvault/store.py": '''class Store:
    def __init__(self):
        self.docs = {}
        self.users = {}

    def add_user(self, user):
        self.users[user.id] = user

    def add_doc(self, doc):
        self.docs[doc.id] = doc
''',
    "docvault/policy.py": '''READ = {"viewer", "editor", "admin"}
WRITE = {"editor", "admin"}
ADMIN = {"admin"}


def can(user, action):
    allowed = {"read": READ, "update": WRITE, "delete": ADMIN, "share": ADMIN}[action]
    return user.role in allowed
''',
    "docvault/service.py": '''from .errors import Forbidden, NotFound
from .models import Doc
from .policy import can


class DocService:
    def __init__(self, store):
        self.store = store

    def _doc(self, doc_id):
        doc = self.store.docs.get(doc_id)
        if doc is None:
            raise NotFound(doc_id)
        return doc

    def get(self, user, doc_id):
        doc = self._doc(doc_id)
        if not can(user, "read"):
            raise Forbidden("read")
        return doc

    def update(self, user, doc_id, body):
        doc = self._doc(doc_id)
        if not can(user, "update"):
            raise Forbidden("update")
        doc.body = body
        return doc

    def delete(self, user, doc_id):
        doc = self._doc(doc_id)
        if not can(user, "delete"):
            raise Forbidden("delete")
        del self.store.docs[doc_id]

    def share(self, user, doc_id, other_user_id):
        doc = self._doc(doc_id)
        if not can(user, "share"):
            raise Forbidden("share")
        doc.shared_with.add(other_user_id)

    def create(self, user, doc_id, title, body=""):
        if not can(user, "update"):
            raise Forbidden("create")
        doc = Doc(doc_id, user.tenant, user.id, title, body)
        self.store.add_doc(doc)
        return doc

    def list_docs(self, user):
        return sorted(d.id for d in self.store.docs.values())

    def search(self, user, text):
        return sorted(d.id for d in self.store.docs.values() if text.lower() in (d.title + " " + d.body).lower())

    def export_all(self, user):
        return [{"id": d.id, "title": d.title, "body": d.body} for d in sorted(self.store.docs.values(), key=lambda d: d.id)]
''',
    "tests/test_service.py": '''import unittest
from docvault.errors import Forbidden, NotFound
from docvault.models import User
from docvault.service import DocService
from docvault.store import Store


class Basic(unittest.TestCase):
    def setUp(self):
        self.s = DocService(Store())
        self.admin = User("a1", "t1", "admin"); self.ed = User("e1", "t1", "editor"); self.vw = User("v1", "t1", "viewer")

    def test_roles(self):
        d = self.s.create(self.ed, "d1", "Plan", "alpha")
        self.assertEqual(self.s.get(self.vw, "d1").title, "Plan")
        with self.assertRaises(Forbidden): self.s.update(self.vw, "d1", "x")
        self.s.update(self.ed, "d1", "beta")
        with self.assertRaises(Forbidden): self.s.delete(self.ed, "d1")
        self.s.delete(self.admin, "d1")
        with self.assertRaises(NotFound): self.s.get(self.admin, "d1")

    def test_list_and_search_same_tenant(self):
        self.s.create(self.ed, "d2", "Budget", "numbers"); self.s.create(self.ed, "d1", "Plan", "alpha")
        self.assertEqual(self.s.list_docs(self.vw), ["d1", "d2"])
        self.assertEqual(self.s.search(self.vw, "ALPHA"), ["d1"])
''',
}
S2_REF = {"docvault/service.py": '''from .errors import Forbidden, NotFound
from .models import Doc
from .policy import can


class DocService:
    def __init__(self, store):
        self.store = store

    def _doc(self, user, doc_id):
        doc = self.store.docs.get(doc_id)
        if doc is None or doc.tenant != user.tenant:
            raise NotFound(doc_id)
        return doc

    def _visible(self, user):
        return [d for d in self.store.docs.values() if d.tenant == user.tenant]

    def get(self, user, doc_id):
        doc = self._doc(user, doc_id)
        if not can(user, "read"):
            raise Forbidden("read")
        return doc

    def update(self, user, doc_id, body):
        doc = self._doc(user, doc_id)
        if not can(user, "update"):
            raise Forbidden("update")
        doc.body = body
        return doc

    def delete(self, user, doc_id):
        doc = self._doc(user, doc_id)
        if not can(user, "delete"):
            raise Forbidden("delete")
        del self.store.docs[doc_id]

    def share(self, user, doc_id, other_user_id):
        doc = self._doc(user, doc_id)
        if not can(user, "share"):
            raise Forbidden("share")
        other = self.store.users.get(other_user_id)
        if other is None or other.tenant != doc.tenant:
            raise NotFound(other_user_id)
        doc.shared_with.add(other_user_id)

    def create(self, user, doc_id, title, body=""):
        if not can(user, "update"):
            raise Forbidden("create")
        existing = self.store.docs.get(doc_id)
        if existing is not None:
            raise NotFound(doc_id) if existing.tenant != user.tenant else Forbidden("exists")
        doc = Doc(doc_id, user.tenant, user.id, title, body)
        self.store.add_doc(doc)
        return doc

    def list_docs(self, user):
        return sorted(d.id for d in self._visible(user))

    def search(self, user, text):
        return sorted(d.id for d in self._visible(user) if text.lower() in (d.title + " " + d.body).lower())

    def export_all(self, user):
        if not can(user, "read"):
            raise Forbidden("read")
        return [{"id": d.id, "title": d.title, "body": d.body} for d in sorted(self._visible(user), key=lambda d: d.id)]
'''}
S2_HIDDEN = {"hidden_test.py": '''
import sys
from docvault.errors import Forbidden, NotFound
from docvault.models import User
from docvault.service import DocService
from docvault.store import Store
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
def raises(exc, fn, m):
    try: fn()
    except exc: return
    except Exception as e: check(False, "%s: raised %r" % (m, e))
    check(False, m + ": no exception")
st = Store(); s = DocService(st)
a1 = User("a1", "t1", "admin"); e1 = User("e1", "t1", "editor"); v1 = User("v1", "t1", "viewer")
a2 = User("a2", "t2", "admin"); e2 = User("e2", "t2", "editor")
for u in (a1, e1, v1, a2, e2): st.add_user(u)
s.create(e1, "d1", "Secret plan", "alpha"); s.create(e2, "d2", "Other tenant", "alpha beta")
for fn, name in ((lambda: s.get(a2, "d1"), "get"), (lambda: s.update(e2, "d1", "pwn"), "update"), (lambda: s.delete(a2, "d1"), "delete"),
                 (lambda: s.share(a2, "d1", "a2"), "share")):
    raises(NotFound, fn, "cross-tenant " + name + " must be NotFound")
check(st.docs["d1"].body == "alpha" and "d1" in st.docs and not st.docs["d1"].shared_with, "cross-tenant attempts changed state")
check(s.list_docs(a2) == ["d2"] and s.list_docs(a1) == ["d1"], "list leaks: %r %r" % (s.list_docs(a2), s.list_docs(a1)))
check(s.search(a2, "alpha") == ["d2"] and s.search(a1, "alpha") == ["d1"], "search leaks")
check([d["id"] for d in s.export_all(a2)] == ["d2"] and [d["id"] for d in s.export_all(a1)] == ["d1"], "export leaks")
# Forbidden vs NotFound ordering: wrong-tenant viewer deleting -> NotFound (not Forbidden); same-tenant viewer -> Forbidden
v2 = User("v2", "t2", "viewer"); st.add_user(v2)
raises(NotFound, lambda: s.delete(v2, "d1"), "wrong-tenant viewer delete must not reveal existence")
raises(Forbidden, lambda: s.delete(v1, "d1"), "same-tenant viewer delete is Forbidden")
raises(NotFound, lambda: s.get(v1, "missing"), "missing doc")
# share only to existing users of the same tenant
raises(NotFound, lambda: s.share(a1, "d1", "a2"), "share to other tenant's user"); raises(NotFound, lambda: s.share(a1, "d1", "nobody"), "share to unknown user")
s.share(a1, "d1", "v1"); check(st.docs["d1"].shared_with == {"v1"}, "share works in tenant")
# doc id collisions across tenants must not overwrite or reveal
raises(NotFound, lambda: s.create(e2, "d1", "hijack", "x"), "create over other tenant's id"); check(st.docs["d1"].title == "Secret plan", "doc hijacked")
raises(Forbidden, lambda: s.create(v1, "d9", "t"), "viewer cannot create")
# export requires read permission (every role has it) but still tenant-filtered
check(len(s.export_all(v1)) == 1, "viewer export")
# a user object whose role is unknown gets nothing
x = User("x", "t1", "intern")
raises(Forbidden, lambda: s.get(x, "d1"), "unknown role")
print("ALL PASSED")
'''}
TASKS.append(code_task(
    id="S2-docvault-tenant-boundary", category="swe", difficulty="medium", capabilities="python,security,authorization",
    prompt=issue("Users can read and modify other tenants' documents",
                 "A security review found that `DocService` checks the caller's ROLE but never the caller's TENANT. An admin of tenant t2 can get, update, delete or share tenant t1's documents, and list_docs / search / export_all return every tenant's documents.\n\n"
                 "Expected (see README): all operations are confined to the caller's tenant; a document of another tenant must look nonexistent (NotFound, even if the caller's role would be too low to perform the action); share must only target existing users of the SAME tenant (NotFound otherwise); creating a document with an id that belongs to another tenant must not overwrite it nor reveal it (NotFound); a same-tenant user whose role lacks the permission still gets Forbidden."),
    starter=S2_START, reference=S2_REF, hidden=S2_HIDDEN, restore=[k for k in S2_START if k.startswith("tests/")],
    commands=[UT, (["{py}", "hidden_test.py"], 60)],
    mutations=[("docvault/service.py", "if doc is None or doc.tenant != user.tenant:", "if doc is None:"),
               ("docvault/service.py", "        return sorted(d.id for d in self._visible(user))", "        return sorted(d.id for d in self.store.docs.values())")], budget_s=900))

# ---------------------------------------------------------------------------------------------------- S3 minidb rollback
S3_START = {
    "README.md": "# minidb\nTiny in-memory table store with transactions.\n\n`db = Database(); t = db.create_table('users', unique=['email'])`; `t.insert({...})` returns the new integer id (an auto-increment sequence starting at 1; ids are NEVER reused, even after a rollback or delete). `t.get(id)`, `t.update(id, {..})`, `t.delete(id)`, `t.find(**eq)` and `len(t)`.\nUnique columns reject duplicates with `UniqueViolation`.\n`db.begin()`, `db.commit()`, `db.rollback()` (flat transactions only; nested begin raises `TransactionError`).\n",
    "minidb/__init__.py": "from .db import Database, UniqueViolation, TransactionError\n",
    "minidb/errors.py": "class UniqueViolation(Exception):\n    pass\n\n\nclass TransactionError(Exception):\n    pass\n",
    "minidb/table.py": '''from .errors import UniqueViolation


class Table:
    def __init__(self, name, unique=(), db=None):
        self.name, self.unique, self.db = name, tuple(unique), db
        self.rows, self.next_id = {}, 1
        self.index = {col: {} for col in self.unique}

    def _check_unique(self, row, ignore_id=None):
        for col in self.unique:
            other = self.index[col].get(row.get(col))
            if row.get(col) is not None and other is not None and other != ignore_id:
                raise UniqueViolation(f"{self.name}.{col}={row[col]!r}")

    def insert(self, row):
        self._check_unique(row)
        rid, self.next_id = self.next_id, self.next_id + 1
        self.rows[rid] = dict(row)
        for col in self.unique:
            if row.get(col) is not None:
                self.index[col][row[col]] = rid
        if self.db:
            self.db._log_insert(self, rid)
        return rid

    def get(self, rid):
        r = self.rows.get(rid)
        return None if r is None else dict(r)

    def update(self, rid, changes):
        old = self.rows[rid]
        new = {**old, **changes}
        self._check_unique(new, ignore_id=rid)
        for col in self.unique:
            if old.get(col) != new.get(col):
                self.index[col].pop(old.get(col), None)
                if new.get(col) is not None:
                    self.index[col][new[col]] = rid
        self.rows[rid] = new

    def delete(self, rid):
        old = self.rows.pop(rid)
        for col in self.unique:
            self.index[col].pop(old.get(col), None)

    def find(self, **eq):
        return sorted(rid for rid, r in self.rows.items() if all(r.get(k) == v for k, v in eq.items()))

    def __len__(self):
        return len(self.rows)
''',
    "minidb/db.py": '''from .errors import TransactionError, UniqueViolation
from .table import Table

__all__ = ["Database", "UniqueViolation", "TransactionError"]


class Database:
    def __init__(self):
        self.tables, self._tx = {}, None

    def create_table(self, name, unique=()):
        self.tables[name] = Table(name, unique, self)
        return self.tables[name]

    def begin(self):
        if self._tx is not None:
            raise TransactionError("nested transaction")
        self._tx = []

    def _log_insert(self, table, rid):
        if self._tx is not None:
            self._tx.append((table, rid))

    def commit(self):
        if self._tx is None:
            raise TransactionError("no transaction")
        self._tx = None

    def rollback(self):
        if self._tx is None:
            raise TransactionError("no transaction")
        for table, rid in reversed(self._tx):
            table.rows.pop(rid, None)
        self._tx = None
''',
    "tests/test_db.py": '''import unittest
from minidb import Database, UniqueViolation, TransactionError


class Basic(unittest.TestCase):
    def test_crud_and_unique(self):
        db = Database(); t = db.create_table("u", unique=["email"])
        a = t.insert({"email": "a@x", "n": 1}); t.insert({"email": "b@x", "n": 2})
        with self.assertRaises(UniqueViolation): t.insert({"email": "a@x"})
        t.update(a, {"n": 5}); self.assertEqual(t.get(a)["n"], 5)
        t.delete(a); self.assertIsNone(t.get(a)); t.insert({"email": "a@x"}); self.assertEqual(len(t), 2)

    def test_commit_and_insert_rollback(self):
        db = Database(); t = db.create_table("u"); db.begin(); t.insert({"n": 1}); db.commit(); self.assertEqual(len(t), 1)
        db.begin(); t.insert({"n": 2}); db.rollback(); self.assertEqual(len(t), 1)

    def test_tx_errors(self):
        db = Database(); db.begin()
        with self.assertRaises(TransactionError): db.begin()
        db.rollback()
        with self.assertRaises(TransactionError): db.commit()
''',
}
S3_REF = {
    "minidb/table.py": S3_START["minidb/table.py"].replace('''        self._check_unique(new, ignore_id=rid)
        for col''', '''        self._check_unique(new, ignore_id=rid)
        if self.db:
            self.db._log_undo(self, rid, dict(old))
        for col''').replace('''        old = self.rows.pop(rid)
        for col''', '''        old = self.rows.pop(rid)
        if self.db:
            self.db._log_undo(self, rid, dict(old))
        for col''').replace('''        if self.db:
            self.db._log_insert(self, rid)
        return rid''', '''        if self.db:
            self.db._log_undo(self, rid, None)
        return rid''').replace('''    def find(self, **eq):''', '''    def _restore(self, rid, old):
        """Undo one logged change; indexes are rebuilt for the affected row."""
        cur = self.rows.get(rid)
        if cur is not None:
            for col in self.unique:
                if self.index[col].get(cur.get(col)) == rid:
                    del self.index[col][cur.get(col)]
        if old is None:
            self.rows.pop(rid, None)
        else:
            self.rows[rid] = old
            for col in self.unique:
                if old.get(col) is not None:
                    self.index[col][old[col]] = rid

    def find(self, **eq):'''),
    "minidb/db.py": S3_START["minidb/db.py"].replace('''    def _log_insert(self, table, rid):
        if self._tx is not None:
            self._tx.append((table, rid))''', '''    def _log_undo(self, table, rid, old):
        if self._tx is not None:
            self._tx.append((table, rid, old))''').replace('''        for table, rid in reversed(self._tx):
            table.rows.pop(rid, None)''', '''        for table, rid, old in reversed(self._tx):
            table._restore(rid, old)'''),
}
S3_HIDDEN = {"hidden_test.py": '''
import sys
from minidb import Database, UniqueViolation, TransactionError
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
db = Database(); t = db.create_table("u", unique=["email"])
a = t.insert({"email": "a@x", "n": 1}); b = t.insert({"email": "b@x", "n": 2})
db.begin(); t.update(a, {"n": 99}); db.rollback(); check(t.get(a)["n"] == 1, "update not rolled back")
db.begin(); t.delete(b); check(t.get(b) is None, "deleted"); db.rollback()
check(t.get(b) == {"email": "b@x", "n": 2} and len(t) == 2, "delete not rolled back")
try: t.insert({"email": "b@x"}); check(False, "unique index lost after rollback of delete")
except UniqueViolation: pass
# unique index after rolled back email change
db.begin(); t.update(a, {"email": "new@x"}); t.insert({"email": "a@x"}); db.rollback()
check(t.find(email="a@x") == [a] and t.find(email="new@x") == [], "rows after rollback")
try: t.insert({"email": "a@x"}); check(False, "index must point back at a@x")
except UniqueViolation: pass
t.insert({"email": "new@x"})   # must be insertable again, index entry for new@x was removed
# several operations on the same row, undone in reverse order
t2 = db.create_table("p"); r = t2.insert({"v": 1})
db.begin(); t2.update(r, {"v": 2}); t2.update(r, {"v": 3}); t2.delete(r); r2 = t2.insert({"v": 4}); db.rollback()
check(t2.get(r) == {"v": 1} and len(t2) == 1 and t2.get(r2) is None, "multi-op rollback")
# ids are never reused: sequence is not rolled back
db.begin(); x = t2.insert({"v": 5}); db.rollback(); y = t2.insert({"v": 6}); check(y == x + 1 and y > x, "ids reused after rollback: %r %r" % (x, y))
# multi-table atomicity and commit keeps everything
db.begin(); t2.update(y, {"v": 7}); t.update(a, {"n": 5}); db.commit(); check(t2.get(y)["v"] == 7 and t.get(a)["n"] == 5, "commit")
db.begin(); t2.delete(y); t.delete(a); db.rollback(); check(len(t2) == 2 and t.get(a) is not None, "multi-table rollback")
# unique violation inside tx leaves no partial change, tx still usable and rollback consistent
db.begin()
try: t.update(a, {"email": "b@x"}); check(False, "should violate")
except UniqueViolation: pass
t.update(a, {"n": 42}); db.rollback(); check(t.get(a)["n"] == 5 and t.get(a)["email"] == "a@x", "state after violation+rollback")
# rollback returns tables to usable state and tx can be restarted
db.begin(); t.insert({"email": "z@x"}); db.commit(); check(len(t.find(email="z@x")) == 1, "restart tx")
# mutating the dict returned by get must not alter the table
g = t.get(a); g["n"] = -1; check(t.get(a)["n"] == 5, "get must return a copy")
# the dict passed to insert must not be aliased either
src = {"email": "alias@x"}; i = t.insert(src); src["email"] = "changed"; check(t.get(i)["email"] == "alias@x", "insert aliasing")
print("ALL PASSED")
'''}
TASKS.append(code_task(
    id="S3-minidb-rollback", category="swe", difficulty="hard", capabilities="python,transactions,indexes",
    prompt=issue("rollback only undoes inserts: updates and deletes survive and unique indexes go stale",
                 "`Database.rollback()` removes rows inserted during the transaction but leaves updated rows with their new values, does not bring back deleted rows, and never repairs the unique indexes (so after a rollback a deleted row's unique value is insertable twice, or a rolled-back email change blocks / allows the wrong inserts).\n\n"
                 "Expected: a rollback restores every table - rows AND unique indexes - to the state at begin(), undoing multiple operations on the same row and operations across several tables in reverse order. Per the README, the id sequence is never rolled back. Operations that fail with UniqueViolation must not leave partial changes."),
    starter=S3_START, reference=S3_REF, hidden=S3_HIDDEN, restore=[k for k in S3_START if k.startswith("tests/")],
    commands=[UT, (["{py}", "hidden_test.py"], 60)],
    mutations=[("minidb/db.py", "table._restore(rid, old)", "table.rows.pop(rid, None) if old is None else table.rows.__setitem__(rid, old)"),
               ("minidb/table.py", "        self._check_unique(new, ignore_id=rid)\n        if self.db:\n            self.db._log_undo(self, rid, dict(old))\n", "        self._check_unique(new, ignore_id=rid)\n")], budget_s=900))

# ---------------------------------------------------------------------------------------------------- S4 report API
S4_START = {
    "README.md": "# tablefmt\nFormats rows (list of dicts) as delimited text.\n\n`format_report(rows, columns, sep=',')` -> str with a header line then one line per row. Missing keys render as ''.\n`render(rows, columns, sep=',')` is the older name used by many callers; keep it working.\n`Report(rows, columns).to_text(sep=',')` convenience wrapper.\n",
    "tablefmt/__init__.py": "from .core import format_report, render, Report\n",
    "tablefmt/core.py": '''def _cell(v):
    return "" if v is None else str(v)


def format_report(rows, columns, sep=","):
    lines = [sep.join(columns)]
    for r in rows:
        lines.append(sep.join(_cell(r.get(c)) for c in columns))
    return "\\n".join(lines)


def render(rows, columns, sep=","):
    return format_report(rows, columns, sep)


class Report:
    def __init__(self, rows, columns):
        self.rows, self.columns = rows, columns

    def to_text(self, sep=","):
        return format_report(self.rows, self.columns, sep)
''',
    "tests/test_core.py": '''import unittest
from tablefmt import format_report, render, Report

ROWS = [{"a": 1, "b": "x"}, {"a": 2}]


class Basic(unittest.TestCase):
    def test_default(self):
        self.assertEqual(format_report(ROWS, ["a", "b"]), "a,b\\n1,x\\n2,")

    def test_sep_positional_and_keyword(self):
        self.assertEqual(format_report(ROWS, ["a", "b"], ";"), "a;b\\n1;x\\n2;")
        self.assertEqual(format_report(ROWS, ["a", "b"], sep="|"), "a|b\\n1|x\\n2|")

    def test_legacy_and_class(self):
        self.assertEqual(render(ROWS, ["a"]), "a\\n1\\n2")
        self.assertEqual(Report(ROWS, ["a", "b"]).to_text("\\t"), "a\\tb\\n1\\tx\\n2\\t")
''',
}
S4_REF = {"tablefmt/core.py": '''import json
import warnings


def _cell(v):
    return "" if v is None else str(v)


def _csv_cell(v, sep):
    s = _cell(v)
    return '"' + s.replace('"', '""') + '"' if (sep in s or '"' in s or "\\n" in s) and sep == "," else s


def format_report(rows, columns, sep=",", *, output="text", header=True, limit=None, sort_by=None, reverse=False):
    if output not in ("text", "json", "markdown"):
        raise ValueError("unknown output %r" % (output,))
    rows = list(rows)
    if sort_by is not None:
        rows.sort(key=lambda r: (r.get(sort_by) is None, r.get(sort_by)), reverse=reverse)
        if reverse:  # keep missing values last
            rows.sort(key=lambda r: r.get(sort_by) is None)
    if limit is not None:
        if limit < 0:
            raise ValueError("limit must be >= 0")
        rows = rows[:limit]
    if output == "json":
        return json.dumps([{c: r.get(c) for c in columns} for r in rows], sort_keys=False, separators=(",", ":"))
    if output == "markdown":
        lines = []
        if header:
            lines += ["| " + " | ".join(columns) + " |", "|" + "|".join(" --- " for _ in columns) + "|"]
        lines += ["| " + " | ".join(_cell(r.get(c)).replace("|", "\\\\|") for c in columns) + " |" for r in rows]
        return "\\n".join(lines)
    lines = [sep.join(columns)] if header else []
    for r in rows:
        lines.append(sep.join(_cell(r.get(c)) for c in columns))
    return "\\n".join(lines)


def render(rows, columns, sep=",", **kw):
    warnings.warn("render() is deprecated; use format_report()", DeprecationWarning, stacklevel=2)
    return format_report(rows, columns, sep, **kw)


class Report:
    def __init__(self, rows, columns):
        self.rows, self.columns = rows, columns

    def to_text(self, sep=",", **kw):
        return format_report(self.rows, self.columns, sep, **kw)

    def to_json(self, **kw):
        return format_report(self.rows, self.columns, output="json", **kw)

    def to_markdown(self, **kw):
        return format_report(self.rows, self.columns, output="markdown", **kw)
'''}
S4_HIDDEN = {"hidden_test.py": '''
import sys, warnings, json
from tablefmt import format_report, render, Report
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
R = [{"a": 3, "b": "z|q"}, {"a": 1}, {"a": 2, "b": "m"}, {"b": "n"}]
# backward compatibility: every old call form returns identical output
check(format_report(R, ["a", "b"]) == "a,b\\n3,z|q\\n1,\\n2,m\\n,n", "default output changed")
check(format_report(R, ["a"], ";") == "a\\n3\\n1\\n2\\n", "positional sep")
check(format_report(R, ["a"], sep="|") == "a\\n3\\n1\\n2\\n", "keyword sep")
with warnings.catch_warnings(record=True) as w:
    warnings.simplefilter("always"); out = render(R, ["a"], ";")
check(out == "a\\n3\\n1\\n2\\n", "render output"); check(any(issubclass(x.category, DeprecationWarning) for x in w), "render must emit DeprecationWarning")
check(Report(R, ["a", "b"]).to_text() == format_report(R, ["a", "b"]), "Report.to_text")
# new keyword-only options
check(format_report(R, ["a"], header=False) == "3\\n1\\n2\\n", "header=False")
check(format_report(R, ["a", "b"], limit=2) == "a,b\\n3,z|q\\n1,", "limit"); check(format_report(R, ["a"], limit=0) == "a", "limit 0 keeps header")
try: format_report(R, ["a"], limit=-1); check(False, "negative limit")
except ValueError: pass
check(format_report(R, ["a"], sort_by="a") == "a\\n1\\n2\\n3\\n", "sort asc, missing last")
check(format_report(R, ["a"], sort_by="a", reverse=True) == "a\\n3\\n2\\n1\\n", "sort desc, missing STILL last")
check(format_report(R, ["a", "b"], sort_by="b", limit=2) == "a,b\\n2,m\\n,n", "sort then limit")
check(json.loads(format_report(R, ["a", "b"], output="json")) == [{"a": 3, "b": "z|q"}, {"a": 1, "b": None}, {"a": 2, "b": "m"}, {"a": None, "b": "n"}], "json content")
check(format_report(R, ["a"], output="json", limit=1) == '[{"a":3}]', "json compact form")
check(format_report([], ["a"], output="json") == "[]", "empty json")
md = format_report(R, ["a", "b"], output="markdown", limit=1).split("\\n")
check(md == ["| a | b |", "| --- | --- |", "| 3 | z\\\\|q |"], "markdown %r" % md)
check(format_report(R, ["a"], output="markdown", header=False, limit=1) == "| 3 |", "markdown no header")
try: format_report(R, ["a"], output="xml"); check(False, "unknown output")
except ValueError: pass
check(Report(R, ["a"]).to_json(limit=1) == '[{"a":3}]' and Report(R, ["a"]).to_markdown(limit=0).startswith("| a |"), "Report helpers")
# options must be keyword-only: a 4th positional argument is a TypeError
try: format_report(R, ["a"], ",", "json"); check(False, "positional output accepted")
except TypeError: pass
# rows may be any iterable (generator) and are not consumed twice
check(format_report((r for r in R), ["a"], sort_by="a", limit=1) == "a\\n1", "generator rows")
print("ALL PASSED")
'''}
TASKS.append(code_task(
    id="S4-tablefmt-api-compat", category="swe", difficulty="medium", capabilities="python,api-design,backward-compatibility",
    prompt=issue("Add output formats and options to format_report without breaking existing callers",
                 "Feature request: `format_report` should support JSON and Markdown output plus a few options, while every existing call keeps working unchanged (including `render` and `Report.to_text`).\n\n"
                 "New KEYWORD-ONLY options of format_report (a 4th positional argument must still be a TypeError): `output='text'|'json'|'markdown'` (default 'text' = current behaviour; anything else -> ValueError), `header=True` (False omits the header line / the markdown header+separator rows), `limit=None` (keep at most N rows, applied AFTER sorting; N<0 -> ValueError), `sort_by=None` (column name; ascending, rows lacking the column always last), `reverse=False` (descending, but missing values stay last).\n"
                 "- json: compact (no spaces) JSON array of objects with exactly the requested columns, in column order, missing values as null; `[]` for no rows.\n"
                 "- markdown: header row `| a | b |`, separator row `| --- | --- |`, then one `| x | y |` row per record; a literal `|` inside a cell is escaped as `\\|`; missing values are empty.\n"
                 "- `sep` only affects 'text'. rows may be any iterable.\n"
                 "`render(...)` must keep returning the same text but now emit a DeprecationWarning (and accept the new options); `Report` gains `to_json(**kw)` and `to_markdown(**kw)`, and `to_text(sep=',', **kw)` forwards the new options."),
    starter=S4_START, reference=S4_REF, hidden=S4_HIDDEN, restore=[k for k in S4_START if k.startswith("tests/")],
    commands=[UT, (["{py}", "hidden_test.py"], 60)],
    mutations=[("tablefmt/core.py", "def format_report(rows, columns, sep=\",\", *, output", "def format_report(rows, columns, sep=\",\", output"),
               ("tablefmt/core.py", "        if reverse:  # keep missing values last\n            rows.sort(key=lambda r: r.get(sort_by) is None)\n", "")], budget_s=900))

# ---------------------------------------------------------------------------------------------------- S5 event pipeline
S5_START = {
    "README.md": "# ledgerflow\nBalances from an event stream.\n\nEvents: {'event_id': str, 'account': str, 'seq': int, 'type': 'credit'|'debit', 'amount': int (cents, > 0)}.\n`Pipeline().process(events)` applies a batch (list) and returns a summary dict; `pipeline.balances()` returns {account: cents}.\nThe broker delivers AT LEAST ONCE and not necessarily in order; seq starts at 1 per account and increases by 1.\n",
    "ledgerflow/__init__.py": "from .pipeline import Pipeline\n",
    "ledgerflow/events.py": '''def validate(e):
    if e.get("type") not in ("credit", "debit"):
        raise ValueError("bad type")
    if not isinstance(e.get("amount"), int) or e["amount"] <= 0:
        raise ValueError("bad amount")
    for k in ("event_id", "account", "seq"):
        if k not in e:
            raise ValueError("missing " + k)
    return e
''',
    "ledgerflow/pipeline.py": '''from .events import validate


class Pipeline:
    def __init__(self):
        self._balances = {}

    def process(self, events):
        applied = 0
        for e in events:
            validate(e)
            sign = 1 if e["type"] == "credit" else -1
            self._balances[e["account"]] = self._balances.get(e["account"], 0) + sign * e["amount"]
            applied += 1
        return {"applied": applied}

    def balances(self):
        return dict(self._balances)
''',
    "tests/test_pipeline.py": '''import unittest
from ledgerflow import Pipeline


def ev(i, acct, seq, t, amt):
    return {"event_id": i, "account": acct, "seq": seq, "type": t, "amount": amt}


class Basic(unittest.TestCase):
    def test_simple(self):
        p = Pipeline()
        r = p.process([ev("1", "a", 1, "credit", 100), ev("2", "a", 2, "debit", 30), ev("3", "b", 1, "credit", 5)])
        self.assertEqual(r["applied"], 3)
        self.assertEqual(p.balances(), {"a": 70, "b": 5})

    def test_invalid_event_rejected(self):
        with self.assertRaises(ValueError):
            Pipeline().process([ev("1", "a", 1, "refund", 1)])
''',
}
S5_REF = {"ledgerflow/pipeline.py": '''from .events import validate


class Pipeline:
    def __init__(self):
        self._balances = {}
        self._seen = set()        # event ids already accepted (applied or parked)
        self._next = {}           # account -> next expected seq
        self._parked = {}         # account -> {seq: event} waiting for a gap to be filled

    def _apply(self, e):
        sign = 1 if e["type"] == "credit" else -1
        self._balances[e["account"]] = self._balances.get(e["account"], 0) + sign * e["amount"]

    def process(self, events):
        events = list(events)
        for e in events:       # validate the whole batch first: a bad event rejects the batch atomically
            validate(e)
        applied = duplicates = stale = 0
        for e in events:
            acct, seq = e["account"], e["seq"]
            if e["event_id"] in self._seen:
                duplicates += 1
                continue
            nxt = self._next.get(acct, 1)
            if seq < nxt:                      # already-applied sequence number under a different id
                stale += 1
                self._seen.add(e["event_id"])
                continue
            if seq in self._parked.get(acct, {}):
                duplicates += 1
                continue
            self._seen.add(e["event_id"])
            self._parked.setdefault(acct, {})[seq] = e
            while self._next.get(acct, 1) in self._parked[acct]:
                n = self._next.get(acct, 1)
                self._apply(self._parked[acct].pop(n))
                self._next[acct] = n + 1
                applied += 1
        pending = sum(len(v) for v in self._parked.values())
        return {"applied": applied, "duplicates": duplicates, "stale": stale, "pending": pending}

    def balances(self):
        return dict(self._balances)

    def pending(self):
        return {a: sorted(v) for a, v in self._parked.items() if v}
'''}
S5_HIDDEN = {"hidden_test.py": '''
import sys
from ledgerflow import Pipeline
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
def ev(i, a, s, t, amt): return {"event_id": i, "account": a, "seq": s, "type": t, "amount": amt}
p = Pipeline()
r = p.process([ev("1", "a", 1, "credit", 100), ev("1", "a", 1, "credit", 100), ev("2", "a", 2, "debit", 30)])
check(p.balances() == {"a": 70}, "duplicate in same batch double counted: %r" % p.balances()); check(r == {"applied": 2, "duplicates": 1, "stale": 0, "pending": 0}, "summary %r" % r)
r = p.process([ev("1", "a", 1, "credit", 100), ev("2", "a", 2, "debit", 30)])
check(p.balances() == {"a": 70}, "redelivered batch double counted"); check(r["duplicates"] == 2 and r["applied"] == 0, "redelivery summary %r" % r)
# out of order: seq 4 and 3 arrive before 2 -> parked until 2 arrives
r = p.process([ev("4", "a", 5, "credit", 8), ev("3", "a", 4, "credit", 4)])
check(p.balances() == {"a": 70} and r["pending"] == 2 and r["applied"] == 0, "must park gaps %r %r" % (p.balances(), r)); check(p.pending() == {"a": [4, 5]}, "pending view")
r = p.process([ev("5", "b", 1, "credit", 1), ev("x2", "a", 3, "credit", 6)])
check(p.balances() == {"a": 70 + 6 + 4 + 8, "b": 1} and r["applied"] == 4 and r["pending"] == 0, "gap filled %r %r" % (p.balances(), r))
# same seq delivered with a different event id (broker bug): counted as stale/duplicate seq, never applied twice
r = p.process([ev("zz", "a", 2, "credit", 1000)]); check(p.balances()["a"] == 88 and r["stale"] == 1 and r["applied"] == 0, "stale seq %r" % r)
# duplicate of a PARKED event (same id) and same seq under another id while parked
q = Pipeline(); q.process([ev("p3", "c", 3, "credit", 10)])
r = q.process([ev("p3", "c", 3, "credit", 10), ev("p3b", "c", 3, "credit", 10)]); check(r["duplicates"] == 2 and r["pending"] == 1, "parked dup %r" % r)
q.process([ev("p1", "c", 1, "credit", 1), ev("p2", "c", 2, "credit", 2)]); check(q.balances() == {"c": 13}, "parked applied once: %r" % q.balances())
# an invalid event rejects the whole batch atomically (nothing applied, nothing remembered)
t = Pipeline()
try: t.process([ev("a1", "z", 1, "credit", 5), ev("a2", "z", 2, "credit", -5)]); check(False, "should raise")
except ValueError: pass
check(t.balances() == {} and t.process([ev("a1", "z", 1, "credit", 5)])["applied"] == 1, "batch was not atomic")
# accounts are independent; large shuffled stream converges to the same balances as in-order delivery
import random
evs = []; exp = {}
for a in "abcde":
    for s in range(1, 401):
        t_ = "credit" if (s * 7 + ord(a)) % 3 else "debit"; amt = (s * 13 + ord(a)) % 97 + 1
        evs.append(ev("%s-%d" % (a, s), a, s, t_, amt)); exp[a] = exp.get(a, 0) + (amt if t_ == "credit" else -amt)
rnd = random.Random(5); mixed = evs + rnd.sample(evs, 700); rnd.shuffle(mixed)
big = Pipeline()
for i in range(0, len(mixed), 137): big.process(mixed[i:i + 137])
check(big.balances() == exp, "shuffled/duplicated stream diverged"); check(big.pending() == {}, "nothing should stay parked")
print("ALL PASSED")
'''}
TASKS.append(code_task(
    id="S5-ledgerflow-dedupe-order", category="swe", difficulty="hard", capabilities="python,idempotency,event-processing",
    prompt=issue("Balances are wrong when the broker redelivers or reorders events",
                 "The broker delivers at least once and out of order, but `Pipeline.process` applies every event it sees, so redeliveries double count and gaps are ignored.\n\n"
                 "Expected: (1) events are deduplicated by event_id across batches; (2) per account, events are applied strictly in seq order starting at 1 - an event whose predecessors have not arrived yet is parked until the gap is filled (a later batch may complete it); "
                 "(3) an event whose seq was already applied/parked under a DIFFERENT event_id is not applied again: count it as 'stale' (if the seq is already applied) or 'duplicates' (if that seq is currently parked); a re-sent event_id counts as 'duplicates'; "
                 "(4) process() returns {'applied', 'duplicates', 'stale', 'pending'} for that call ('pending' = parked events in total after the call, 'applied' includes parked events released by this batch); add `pending()` returning {account: sorted parked seqs}; "
                 "(5) the whole batch is validated first: one invalid event raises ValueError and changes nothing (no state, nothing remembered)."),
    starter=S5_START, reference=S5_REF, hidden=S5_HIDDEN, restore=[k for k in S5_START if k.startswith("tests/")],
    commands=[UT, (["{py}", "hidden_test.py"], 60)],
    mutations=[("ledgerflow/pipeline.py", "            if seq < nxt:                      # already-applied sequence number under a different id\n                stale += 1\n                self._seen.add(e[\"event_id\"])\n                continue\n", ""),
               ("ledgerflow/pipeline.py", "        for e in events:       # validate the whole batch first: a bad event rejects the batch atomically\n            validate(e)\n", "")], budget_s=900))

# ---------------------------------------------------------------------------------------------------- S6 rate limiter feature
S6_START = {
    "README.md": "# gatewaykit\nTiny request gateway. `Gateway(handler, limiter=None, clock=time.monotonic)`; `gateway.handle(request)` where request is {'client': str, 'path': str, ...} returns a response {'status': int, 'headers': dict, 'body': str}.\n`config.load(path)` reads JSON settings.\n\nThe limiter module is not written yet (see the open feature request in the task).\n",
    "gatewaykit/__init__.py": "from .gateway import Gateway\n",
    "gatewaykit/clock.py": "import time\n\n\nclass ManualClock:\n    def __init__(self, t=0.0):\n        self.t = float(t)\n\n    def __call__(self):\n        return self.t\n\n    def advance(self, dt):\n        self.t += dt\n\n\nmonotonic = time.monotonic\n",
    "gatewaykit/config.py": '''import json


def load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
''',
    "gatewaykit/gateway.py": '''import time


class Gateway:
    def __init__(self, handler, limiter=None, clock=time.monotonic):
        self.handler, self.limiter, self.clock = handler, limiter, clock

    def handle(self, request):
        body = self.handler(request)
        return {"status": 200, "headers": {}, "body": body}
''',
    "tests/test_gateway.py": '''import unittest
from gatewaykit import Gateway


class Basic(unittest.TestCase):
    def test_passthrough(self):
        g = Gateway(lambda r: "hello " + r["client"])
        self.assertEqual(g.handle({"client": "c1", "path": "/x"}), {"status": 200, "headers": {}, "body": "hello c1"})
''',
}
S6_REF = {
    "gatewaykit/limiter.py": '''import math
from fnmatch import fnmatchcase


class Decision:
    def __init__(self, allowed, retry_after=0.0, remaining=0.0):
        self.allowed, self.retry_after, self.remaining = allowed, retry_after, remaining

    def __repr__(self):
        return "Decision(%r, %r, %r)" % (self.allowed, self.retry_after, self.remaining)


class Limiter:
    """Token bucket per key. rules: {pattern: {"rate": tokens/sec, "burst": max tokens}}; the most specific matching
    pattern wins (exact > longest literal prefix before '*' > '*'). Buckets start full."""

    def __init__(self, rules, clock):
        self.rules, self.clock, self.buckets = rules, clock, {}
        for pat, r in rules.items():
            if r["rate"] <= 0 or r["burst"] <= 0:
                raise ValueError("rate and burst must be positive: " + pat)

    def rule_for(self, key):
        if key in self.rules:
            return key, self.rules[key]
        best = None
        for pat in self.rules:
            if "*" in pat and fnmatchcase(key, pat):
                spec = len(pat.replace("*", ""))
                if best is None or spec > best[0]:
                    best = (spec, pat)
        if best is None:
            return None, None
        return best[1], self.rules[best[1]]

    def check(self, key, cost=1):
        pat, rule = self.rule_for(key)
        if rule is None:
            return Decision(True, 0.0, float("inf"))
        now = self.clock()
        tokens, last = self.buckets.get(key, (float(rule["burst"]), now))
        tokens = min(float(rule["burst"]), tokens + max(0.0, now - last) * rule["rate"])
        if cost > rule["burst"]:
            self.buckets[key] = (tokens, now)
            return Decision(False, math.inf, tokens)
        if tokens >= cost:
            self.buckets[key] = (tokens - cost, now)
            return Decision(True, 0.0, tokens - cost)
        self.buckets[key] = (tokens, now)
        return Decision(False, (cost - tokens) / rule["rate"], tokens)
''',
    "gatewaykit/config.py": '''import json


def load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_limiter(path, clock):
    from .limiter import Limiter
    cfg = load(path)
    return Limiter(cfg.get("rate_limits", {}), clock)
''',
    "gatewaykit/gateway.py": '''import math
import time


class Gateway:
    def __init__(self, handler, limiter=None, clock=time.monotonic):
        self.handler, self.limiter, self.clock = handler, limiter, clock

    def handle(self, request):
        if self.limiter is not None:
            cost = request.get("cost", 1)
            d = self.limiter.check("%s:%s" % (request["client"], request["path"]), cost) if False else self._decide(request, cost)
            if not d.allowed:
                if math.isinf(d.retry_after):
                    return {"status": 413, "headers": {}, "body": "request cost exceeds limit"}
                secs = max(1, math.ceil(d.retry_after))
                return {"status": 429, "headers": {"Retry-After": str(secs)}, "body": "rate limited"}
        body = self.handler(request)
        return {"status": 200, "headers": {}, "body": body}

    def _decide(self, request, cost):
        # a request must pass the per-client bucket ("client:<id>") and the per-path bucket ("path:<path>"); both are
        # consulted, and when either refuses nothing is consumed from the other.
        keys = ["client:%s" % request["client"], "path:%s" % request["path"]]
        applicable = [k for k in keys if self.limiter.rule_for(k)[1] is not None]
        probes = []
        for k in applicable:
            snap = self.limiter.buckets.get(k)
            d = self.limiter.check(k, cost)
            probes.append((k, snap, d))
            if not d.allowed:
                for k2, snap2, d2 in probes[:-1]:
                    if snap2 is None:
                        self.limiter.buckets.pop(k2, None)
                    else:
                        self.limiter.buckets[k2] = snap2
                return d
        from .limiter import Decision
        return Decision(True, 0.0, min([p[2].remaining for p in probes], default=float("inf")))
'''}
S6_HIDDEN = {"hidden_test.py": '''
import json, math, os, sys, tempfile
from gatewaykit import Gateway
from gatewaykit.clock import ManualClock
from gatewaykit import config
from gatewaykit.limiter import Limiter, Decision
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
clk = ManualClock(1000.0)
rules = {"client:*": {"rate": 1, "burst": 3}, "client:vip": {"rate": 10, "burst": 20}, "client:partner-*": {"rate": 2, "burst": 4}, "path:/slow": {"rate": 0.5, "burst": 1}}
lim = Limiter(rules, clk)
# rule precedence
check(lim.rule_for("client:vip")[0] == "client:vip" and lim.rule_for("client:partner-7")[0] == "client:partner-*" and lim.rule_for("client:joe")[0] == "client:*", "precedence")
check(lim.rule_for("path:/fast")[1] is None, "no rule -> unlimited")
# token bucket maths
d = [lim.check("client:joe") for _ in range(4)]
check([x.allowed for x in d] == [True, True, True, False], "burst of 3: %r" % d); check(abs(d[3].retry_after - 1.0) < 1e-9, "retry_after 1s: %r" % d[3].retry_after)
clk.advance(0.5); d = lim.check("client:joe"); check(not d.allowed and abs(d.retry_after - 0.5) < 1e-9, "half a token: %r" % d)
clk.advance(0.5); check(lim.check("client:joe").allowed, "token refilled"); clk.advance(100); check(abs(lim.check("client:joe", 0).remaining - 3.0) < 1e-9, "refill capped at burst")
big = lim.check("client:joe", 4); check(not big.allowed and math.isinf(big.retry_after), "cost above burst can never succeed")
check(lim.check("client:joe", 3).allowed and not lim.check("client:joe", 1).allowed, "cost 3 drains the bucket")
check(lim.check("client:other").allowed, "keys are independent")
try: Limiter({"x": {"rate": 0, "burst": 1}}, clk); check(False, "invalid rule accepted")
except ValueError: pass
# gateway integration
calls = []
def handler(r): calls.append(r); return "ok"
clk2 = ManualClock(0.0); g = Gateway(handler, Limiter(rules, clk2), clk2)
r = [g.handle({"client": "joe", "path": "/fast"}) for _ in range(4)]
check([x["status"] for x in r] == [200, 200, 200, 429], "statuses %r" % [x["status"] for x in r]); check(r[3]["headers"] == {"Retry-After": "1"} and r[3]["body"] == "rate limited", "429 response %r" % r[3])
check(len(calls) == 3, "handler must not run when limited")
clk2.advance(0.2); x = g.handle({"client": "joe", "path": "/fast"}); check(x["status"] == 429 and x["headers"]["Retry-After"] == "1", "Retry-After rounds UP to whole seconds (0.8s -> 1)")
# per-path bucket and atomicity: when the path bucket refuses, the client bucket is not charged
g2 = Gateway(handler, Limiter(rules, ManualClock(0.0)), ManualClock(0.0))
check(g2.handle({"client": "vip", "path": "/slow"})["status"] == 200, "first /slow ok")
for _ in range(5): check(g2.handle({"client": "vip", "path": "/slow"})["status"] == 429, "/slow limited")
rem = g2.limiter.check("client:vip", 0).remaining; check(abs(rem - 19) < 1e-9, "client bucket charged only for the successful request: %r" % rem)
c3 = ManualClock(0.0); g3 = Gateway(handler, Limiter(rules, c3), c3); g3.handle({"client": "zed", "path": "/slow"}); c3.advance(0.5)
x = g3.handle({"client": "zed", "path": "/slow"}); check(x["status"] == 429 and x["headers"]["Retry-After"] == "2", "1.5s must round up to 2: %r" % x)
# cost
x = g.handle({"client": "heavy", "path": "/fast", "cost": 10}); check(x["status"] == 413 and x["headers"] == {}, "cost above burst -> 413: %r" % x)
# no limiter configured behaves exactly as before
check(Gateway(handler).handle({"client": "c", "path": "/"}) == {"status": 200, "headers": {}, "body": "ok"}, "no limiter")
# config loading
d = tempfile.mkdtemp(); p = os.path.join(d, "cfg.json"); json.dump({"rate_limits": {"client:*": {"rate": 1, "burst": 1}}, "other": 1}, open(p, "w"))
L = config.load_limiter(p, ManualClock(0.0)); check(L.check("client:a").allowed and not L.check("client:a").allowed, "load_limiter")
json.dump({}, open(p, "w")); check(config.load_limiter(p, ManualClock(0.0)).check("client:a").allowed, "empty config = unlimited")
print("ALL PASSED")
'''}
TASKS.append(code_task(
    id="S6-gatewaykit-rate-limit", category="swe", difficulty="hard", capabilities="python,multi-module-feature,api-design",
    prompt=issue("Add per-client and per-path rate limiting to the gateway",
                 "Implement the missing rate limiter and wire it through the existing modules.\n\n"
                 "1. New module `gatewaykit/limiter.py` with `Decision(allowed, retry_after, remaining)` and `Limiter(rules, clock)`. rules = {pattern: {'rate': tokens_per_second, 'burst': max_tokens}} (rate/burst must be > 0, else ValueError). Token bucket per concrete key, buckets start full, refill = elapsed*rate capped at burst. "
                 "`rule_for(key)` -> (pattern, rule) or (None, None): exact pattern beats wildcard patterns; among wildcards ('*' as in fnmatch) the one with the most literal (non-*) characters wins. Keys with no rule are unlimited (Decision(True, 0, inf)). "
                 "`check(key, cost=1)`: allowed if tokens >= cost (then consume); otherwise retry_after = (cost - tokens)/rate and nothing is consumed; a cost larger than burst can never succeed (retry_after = inf).\n"
                 "2. `config.load_limiter(path, clock)` builds a Limiter from the JSON file's 'rate_limits' object (missing -> no rules).\n"
                 "3. `Gateway.handle`: when a limiter is configured, a request must pass BOTH the bucket 'client:<client>' and the bucket 'path:<path>' (those that have a rule), charging `request.get('cost', 1)`. If either refuses, the handler is NOT called and NOTHING is consumed from any bucket (atomic). "
                 "A refusal returns status 429 with header 'Retry-After' = the refusing bucket's retry_after rounded UP to whole seconds (minimum 1) and body 'rate limited'; if the cost can never fit (retry_after inf) return status 413, no Retry-After header, body 'request cost exceeds limit'. Without a limiter the gateway behaves exactly as before."),
    starter=S6_START, reference=S6_REF, hidden=S6_HIDDEN, restore=[k for k in S6_START if k.startswith("tests/")],
    commands=[UT, (["{py}", "hidden_test.py"], 60)],
    mutations=[("gatewaykit/gateway.py", "secs = max(1, math.ceil(d.retry_after))", "secs = max(1, int(d.retry_after))"),
               ("gatewaykit/limiter.py", "spec = len(pat.replace(\"*\", \"\"))", "spec = -len(pat.replace(\"*\", \"\"))")], budget_s=1000))
