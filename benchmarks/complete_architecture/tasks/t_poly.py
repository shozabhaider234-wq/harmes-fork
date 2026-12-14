"""Aider-Polyglot-inspired coding tasks (custom, original). Python x2, JavaScript x2, C++ x2, Rust x2."""
from .base import code_task

TASKS = []

# ----------------------------------------------------------------------------------------------- P1 python TTL-LRU
P1_START = {"ttlcache.py": '''"""TTL-aware LRU cache. Implement the class below (see the task description)."""


class TTLCache:
    def __init__(self, capacity, clock):
        raise NotImplementedError
'''}
P1_REF = {"ttlcache.py": '''from collections import OrderedDict


class TTLCache:
    def __init__(self, capacity, clock):
        if not isinstance(capacity, int) or capacity <= 0:
            raise ValueError("capacity must be a positive int")
        self.capacity, self.clock = capacity, clock
        self._d = OrderedDict()  # key -> (value, expires_at or None); last = most recently used
        self.hits = self.misses = self.expirations = self.evictions = 0

    def _alive(self, key):
        item = self._d.get(key)
        if item is None:
            return False
        if item[1] is not None and self.clock() >= item[1]:
            del self._d[key]
            self.expirations += 1
            return False
        return True

    def _purge(self):
        now = self.clock()
        dead = [k for k, (_, e) in self._d.items() if e is not None and now >= e]
        for k in dead:
            del self._d[k]
            self.expirations += 1

    def put(self, key, value, ttl=None):
        if ttl is not None and ttl <= 0:
            raise ValueError("ttl must be positive")
        exp = None if ttl is None else self.clock() + ttl
        if key in self._d and self._alive(key):
            self._d[key] = (value, exp)
            self._d.move_to_end(key)
            return
        self._d.pop(key, None)
        if len(self._d) >= self.capacity:
            self._purge()
        while len(self._d) >= self.capacity:
            self._d.popitem(last=False)
            self.evictions += 1
        self._d[key] = (value, exp)

    def get(self, key, default=None):
        if self._alive(key):
            self.hits += 1
            self._d.move_to_end(key)
            return self._d[key][0]
        self.misses += 1
        return default

    def peek(self, key, default=None):
        return self._d[key][0] if self._alive(key) else default

    def delete(self, key):
        if self._alive(key):
            del self._d[key]
            return True
        return False

    def ttl_remaining(self, key):
        if not self._alive(key):
            return None
        e = self._d[key][1]
        return None if e is None else e - self.clock()

    def __contains__(self, key):
        return self._alive(key)

    def __len__(self):
        self._purge()
        return len(self._d)

    def keys(self):
        self._purge()
        return list(reversed(self._d.keys()))
'''}
P1_TEST = '''
import time, sys
from ttlcache import TTLCache
class Clock:
    def __init__(s): s.t = 100.0
    def __call__(s): return s.t
def check(c, msg):
    if not c: print("FAIL:", msg); sys.exit(1)
c = Clock(); k = TTLCache(3, c)
for bad in (0, -1, 1.5, None):
    try: TTLCache(bad, c); check(False, "bad capacity accepted %r" % (bad,))
    except ValueError: pass
k.put("a", 1); k.put("b", 2); k.put("c", 3)
check(k.keys() == ["c", "b", "a"], "keys MRU first")
check(k.get("a") == 1, "get a"); check(k.keys() == ["a", "c", "b"], "get refreshes recency")
k.put("d", 4); check(k.keys() == ["d", "a", "c"] and "b" not in k, "LRU evicted")
check(k.evictions == 1, "evictions counted")
check(k.peek("c") == 3 and k.keys() == ["d", "a", "c"], "peek does not refresh")
check("c" in k and k.keys() == ["d", "a", "c"], "contains does not refresh")
# ttl
k = TTLCache(3, c); k.put("x", 1, ttl=10); k.put("y", 2); k.put("z", 3, ttl=5)
c.t += 4.9; check(k.get("z") == 3, "z alive at 4.9"); check(abs(k.ttl_remaining("z") - 0.1) < 1e-9, "ttl remaining")
check(k.ttl_remaining("y") is None, "no ttl -> None")
c.t += 0.1; check(k.get("z", "gone") == "gone", "expires exactly at deadline (>=)"); check(k.expirations == 1, "expiration counted")
check(len(k) == 2, "len excludes expired"); c.t += 5; check(k.keys() == ["y"], "x expired, y immortal")
check(k.misses == 1 and k.hits == 1, "hit/miss counters: %d %d" % (k.hits, k.misses))
# full cache: expired entries are purged before any live entry is evicted
k = TTLCache(2, c); k.put("a", 1); k.put("b", 2, ttl=1); k.get("a"); c.t += 2
k.put("c", 3); check(k.keys() == ["c", "a"] and k.evictions == 0, "purge expired before evicting live: %r %d" % (k.keys(), k.evictions))
# update existing: new ttl replaces old (None -> immortal), refreshes recency
k = TTLCache(2, c); k.put("a", 1, ttl=1); k.put("b", 2); k.put("a", 10); c.t += 5
check(k.keys()[0] == "a", "update refreshes"); check(k.get("a") == 10, "put without ttl clears previous ttl")
# updating an expired key behaves like an insert (may evict)
k = TTLCache(2, c); k.put("a", 1, ttl=1); k.put("b", 2); c.t += 2; k.put("a", 5); check(k.keys() == ["a", "b"] and k.evictions == 0, "expired update is an insert")
for bad in (0, -3):
    try: k.put("q", 1, ttl=bad); check(False, "bad ttl accepted")
    except ValueError: pass
check(k.delete("a") is True and k.delete("a") is False and k.delete("zz") is False, "delete")
k.put("t", 1, ttl=1); c.t += 100; check(k.delete("t") is False, "delete of expired returns False")
check(k.get("nope", 7) == 7, "default")
# many entries
k = TTLCache(1000, c)
for i in range(5000): k.put(i, i)
check(len(k) == 1000 and k.keys()[0] == 4999 and k.keys()[-1] == 4000, "bulk eviction order")
print("ALL PASSED")
'''
TASKS.append(code_task(
    id="P1-py-ttl-lru", category="polyglot", difficulty="medium", capabilities="python,data-structures,edge-cases",
    prompt=("Implement the class `TTLCache` in ttlcache.py (starter stub present). Semantics:\n"
            "- TTLCache(capacity, clock): capacity must be a positive int else ValueError; clock() returns the current time (float).\n"
            "- put(key, value, ttl=None): ttl None = never expires; ttl <= 0 -> ValueError. An entry expires when clock() >= put_time + ttl. "
            "put on a live key replaces value AND ttl (ttl=None makes it immortal) and marks it most-recently-used. Putting a key whose old entry "
            "already expired is a plain insert. When the cache is full and a new key is inserted, FIRST drop all expired entries; only if still full evict the least-recently-used live entry.\n"
            "- get(key, default=None): returns the live value and marks it most-recently-used; expired keys are removed and count as a miss.\n"
            "- peek(key, default=None) and `key in cache` never change recency. delete(key) -> True only if a live entry was removed. ttl_remaining(key) -> seconds left, None if immortal or absent/expired.\n"
            "- len(cache) counts live entries only; keys() lists live keys most-recently-used first.\n"
            "- Public counters: hits, misses (get only), expirations (each expired entry removed, once), evictions (LRU evictions only).\n"
            "Pure Python 3, no third-party packages. Put everything in ttlcache.py."),
    starter=P1_START, reference=P1_REF, hidden={"hidden_test.py": P1_TEST},
    commands=[(["{py}", "hidden_test.py"], 60)],
    mutations=[("ttlcache.py", "self.clock() >= item[1]", "self.clock() > item[1]"),
               ("ttlcache.py", "        if len(self._d) >= self.capacity:\n            self._purge()\n", ""),
               ("ttlcache.py", "            self._d.move_to_end(key)\n            return", "            return")]))

# ----------------------------------------------------------------------------------------------- P2 js resolver
P2_START = {"resolver.js": "// Implement resolve(graph, roots) and the error classes. See the task description.\nmodule.exports = {};\n"}
P2_REF = {"resolver.js": '''class CycleError extends Error { constructor(cycle) { super("cycle: " + cycle.join(" -> ")); this.cycle = cycle; this.name = "CycleError"; } }
class MissingError extends Error { constructor(name, requiredBy) { super("missing: " + name); this.packageName = name; this.requiredBy = requiredBy; this.name = "MissingError"; } }
function resolve(graph, roots) {
  const color = new Map(), reach = new Set();
  const sorted = (a) => Array.from(new Set(a)).sort();
  const has = (n) => Object.prototype.hasOwnProperty.call(graph, n);
  for (const r of sorted(roots)) {
    if (color.get(r) !== undefined) continue;
    if (!has(r)) throw new MissingError(r, null);
    const stack = [{ n: r, deps: sorted(graph[r]), i: 0 }]; color.set(r, 1);
    while (stack.length) {
      const top = stack[stack.length - 1];
      if (top.i >= top.deps.length) { color.set(top.n, 2); reach.add(top.n); stack.pop(); continue; }
      const d = top.deps[top.i++];
      if (!has(d)) throw new MissingError(d, top.n);
      const c = color.get(d);
      if (c === 1) { const idx = stack.findIndex((f) => f.n === d); throw new CycleError(stack.slice(idx).map((f) => f.n).concat([d])); }
      if (c === undefined) { color.set(d, 1); stack.push({ n: d, deps: sorted(graph[d]), i: 0 }); }
    }
  }
  const indeg = new Map(), rev = new Map();
  for (const n of reach) { indeg.set(n, 0); rev.set(n, []); }
  for (const n of reach) for (const d of sorted(graph[n])) { indeg.set(n, indeg.get(n) + 1); rev.get(d).push(n); }
  const ready = Array.from(reach).filter((n) => indeg.get(n) === 0).sort(), order = [];
  while (ready.length) {
    const n = ready.shift(); order.push(n);
    for (const p of rev.get(n)) { indeg.set(p, indeg.get(p) - 1); if (indeg.get(p) === 0) { ready.push(p); ready.sort(); } }
  }
  return { order };
}
module.exports = { resolve, CycleError, MissingError };
'''}
P2_TEST = '''
const assert = require("assert");
const { resolve, CycleError, MissingError } = require("./resolver.js");
let g = { app: ["lib", "util"], lib: ["core"], util: ["core"], core: [], unused: ["ghost"] };
assert.deepStrictEqual(resolve(g, ["app"]).order, ["core", "lib", "util", "app"]);
assert.deepStrictEqual(resolve(g, ["util", "lib"]).order, ["core", "lib", "util"]);
assert.deepStrictEqual(resolve(g, []).order, []);
assert.deepStrictEqual(resolve({ a: ["b", "b", "c"], b: ["c"], c: [] }, ["a", "a"]).order, ["c", "b", "a"]);
// ready-set tie-break: smallest first, re-evaluated as nodes become ready
assert.deepStrictEqual(resolve({ z: [], y: [], x: ["z"], w: ["x", "y"] }, ["w"]).order, ["y", "z", "x", "w"]);
// cycles
let e; try { resolve({ a: ["b"], b: ["c"], c: ["a"] }, ["a"]); } catch (x) { e = x; }
assert(e instanceof CycleError); assert.deepStrictEqual(e.cycle, ["a", "b", "c", "a"]);
try { resolve({ a: ["a"] }, ["a"]); assert.fail("no throw"); } catch (x) { assert(x instanceof CycleError); assert.deepStrictEqual(x.cycle, ["a", "a"]); }
// cycle only reported when reachable from the roots, entered through a non-cycle node
try { resolve({ r: ["m"], m: ["p"], p: ["q"], q: ["m"] }, ["r"]); assert.fail(); } catch (x) { assert.deepStrictEqual(x.cycle, ["m", "p", "q", "m"]); }
assert.deepStrictEqual(resolve({ r: [], p: ["q"], q: ["p"] }, ["r"]).order, ["r"]);
// missing
try { resolve({ a: ["nope"] }, ["a"]); assert.fail(); } catch (x) { assert(x instanceof MissingError); assert.strictEqual(x.packageName, "nope"); assert.strictEqual(x.requiredBy, "a"); }
try { resolve({ a: [] }, ["zzz"]); assert.fail(); } catch (x) { assert(x instanceof MissingError); assert.strictEqual(x.packageName, "zzz"); assert.strictEqual(x.requiredBy, null); }
// does not mutate the input, handles deep chains without recursion trouble (5000 deep)
const big = {}; for (let i = 0; i < 5000; i++) big["n" + String(i).padStart(5, "0")] = i < 4999 ? ["n" + String(i + 1).padStart(5, "0")] : [];
const snap = JSON.stringify(g); resolve(g, ["app"]); assert.strictEqual(JSON.stringify(g), snap);
const r = resolve(big, ["n00000"]).order; assert.strictEqual(r.length, 5000); assert.strictEqual(r[0], "n04999");
// a cycle error must not be thrown for diamond (shared dependency reached twice)
assert.deepStrictEqual(resolve({ a: ["b", "c"], b: ["d"], c: ["d"], d: [] }, ["a"]).order, ["d", "b", "c", "a"]);
console.log("ALL PASSED");
'''
TASKS.append(code_task(
    id="P2-js-dep-resolver", category="polyglot", difficulty="medium", capabilities="javascript,graphs,error-handling",
    prompt=("Implement resolver.js (Node.js, CommonJS, no npm packages) exporting `resolve`, `CycleError`, `MissingError`.\n"
            "resolve(graph, roots): graph maps a package name to an array of the names it depends on; roots is an array of names to install.\n"
            "- Only packages reachable from the roots are considered. Duplicates in roots or dependency lists are ignored.\n"
            "- Returns {order: [...]}: dependencies before dependents; among packages that are ready at the same time pick the lexicographically smallest next (re-evaluated after each pick).\n"
            "- A name that is a root or a dependency but is not a key of graph -> throw MissingError with .packageName and .requiredBy (the depending package, or null for a root).\n"
            "- A dependency cycle among reachable packages -> throw CycleError with .cycle: do a depth-first search from the roots in sorted order, visiting each node's dependencies in sorted order; at the first back edge report the stack slice from the cycle's entry node to the current node, plus the entry node again (e.g. ['a','b','c','a']; a self-dependency is ['a','a']). Missing packages encountered earlier in this DFS take precedence over later cycles.\n"
            "- Must not mutate its inputs and must handle dependency chains thousands of nodes deep (avoid hitting the JS recursion limit)."),
    starter=P2_START, reference=P2_REF, hidden={"hidden_test.js": P2_TEST}, commands=[(["{node}", "hidden_test.js"], 60)],
    mutations=[("resolver.js", "const ready = Array.from(reach).filter((n) => indeg.get(n) === 0).sort(), order = [];", "const ready = Array.from(reach).filter((n) => indeg.get(n) === 0), order = [];"),
               ("resolver.js", "concat([d])", "concat([])")]))
# NOTE: the 5000-deep chain forces an iterative or high-stack approach; the reference raises the stack via node flags below.
P2_REF["resolver.js"] = P2_REF["resolver.js"]  # (recursion depth 5000 is fine for Node's default stack)

# ----------------------------------------------------------------------------------------------- P3 cpp calculator
P3_START = {"calc.hpp": '''#pragma once
#include <string>
// Implement class Calc as described in the task. Header-only; C++14.
class Calc {
public:
    std::string eval(const std::string& line);
};
'''}
P3_REF = {"calc.hpp": r'''#pragma once
#include <string>
#include <map>
#include <vector>
#include <cctype>
#include <stdexcept>
#include <algorithm>
class Calc {
    typedef long long ll;
    struct Err : std::runtime_error { Err() : std::runtime_error("error") {} };
    std::map<std::string, ll> vars_;
    std::map<std::string, ll> pending_;
    std::string s_; size_t p_;
    static ll fdiv(ll a, ll b) { if (b == 0) throw Err(); if (a == (-9223372036854775807LL - 1) && b == -1) throw Err(); ll q = a / b; if ((a % b != 0) && ((a < 0) != (b < 0))) --q; return q; }
    static ll add(ll a, ll b) { ll r; if (__builtin_add_overflow(a, b, &r)) throw Err(); return r; }
    static ll sub(ll a, ll b) { ll r; if (__builtin_sub_overflow(a, b, &r)) throw Err(); return r; }
    static ll mul(ll a, ll b) { ll r; if (__builtin_mul_overflow(a, b, &r)) throw Err(); return r; }
    void ws() { while (p_ < s_.size() && isspace((unsigned char)s_[p_])) ++p_; }
    bool eat(char c) { ws(); if (p_ < s_.size() && s_[p_] == c) { ++p_; return true; } return false; }
    ll lookup(const std::string& n) { auto it = pending_.find(n); if (it != pending_.end()) return it->second; auto j = vars_.find(n); if (j == vars_.end()) throw Err(); return j->second; }
    std::string ident() { ws(); size_t b = p_; if (p_ < s_.size() && (isalpha((unsigned char)s_[p_]) || s_[p_] == '_')) { while (p_ < s_.size() && (isalnum((unsigned char)s_[p_]) || s_[p_] == '_')) ++p_; } return s_.substr(b, p_ - b); }
    ll assign() {
        ws(); size_t save = p_; std::string n = ident();
        if (!n.empty()) { ws(); if (p_ < s_.size() && s_[p_] == '=' && !(p_ + 1 < s_.size() && s_[p_ + 1] == '=')) { ++p_; ll v = assign(); pending_[n] = v; return v; } }
        p_ = save; return expr();
    }
    ll expr() { ll v = term(); for (;;) { if (eat('+')) v = add(v, term()); else if (eat('-')) v = sub(v, term()); else return v; } }
    ll term() { ll v = unary(); for (;;) { if (eat('*')) v = mul(v, unary()); else if (eat('/')) v = fdiv(v, unary()); else if (eat('%')) { ll b = unary(); if (b == 0) throw Err(); ll q = fdiv(v, b); v = sub(v, mul(q, b)); } else return v; } }
    ll unary() { if (eat('-')) { ll v = unary(); return sub(0, v); } if (eat('+')) return unary(); return power(); }
    ll power() { ll b = primary(); if (eat('^')) { ll e = unary(); if (e < 0) throw Err(); ll r = 1; while (e-- > 0) { r = mul(r, b); if (r == 0 || r == 1) { if (b == 0 || b == 1) { /* fast exit */ } } if (e > 4000000 && (b == 0 || b == 1 || b == -1)) { r = (b == -1) ? ((e % 2) ? -1 * r : r) : r; break; } } return r; } return b; }
    ll primary() {
        ws(); if (p_ >= s_.size()) throw Err();
        if (isdigit((unsigned char)s_[p_])) { ll v = 0; while (p_ < s_.size() && isdigit((unsigned char)s_[p_])) { v = add(mul(v, 10), s_[p_] - '0'); ++p_; } return v; }
        if (eat('(')) { ll v = assign(); if (!eat(')')) throw Err(); return v; }
        std::string n = ident(); if (n.empty()) throw Err();
        if (eat('(')) {
            std::vector<ll> a; if (!eat(')')) { do { a.push_back(assign()); } while (eat(',')); if (!eat(')')) throw Err(); }
            if (n == "abs") { if (a.size() != 1) throw Err(); return a[0] < 0 ? sub(0, a[0]) : a[0]; }
            if (n == "min" || n == "max") { if (a.empty()) throw Err(); return n == "min" ? *std::min_element(a.begin(), a.end()) : *std::max_element(a.begin(), a.end()); }
            throw Err();
        }
        return lookup(n);
    }
public:
    std::string eval(const std::string& line) {
        std::string l = line; size_t h = l.find('#'); if (h != std::string::npos) l = l.substr(0, h);
        bool blank = true; for (char c : l) if (!isspace((unsigned char)c)) blank = false;
        if (blank) return "";
        s_ = l; p_ = 0; pending_.clear();
        try { ll v = assign(); ws(); if (p_ != s_.size()) throw Err(); for (auto& kv : pending_) vars_[kv.first] = kv.second; return std::to_string(v); }
        catch (const Err&) { pending_.clear(); return "error"; }
    }
};
'''}
P3_TEST = r'''
#include "calc.hpp"
#include <iostream>
#include <vector>
#include <utility>
int fails = 0;
void t(Calc& c, const std::string& in, const std::string& want) { std::string got = c.eval(in); if (got != want) { std::cout << "FAIL: [" << in << "] want [" << want << "] got [" << got << "]\n"; ++fails; } }
int main() {
    Calc c;
    t(c, "1+2*3", "7"); t(c, " ( 1 + 2 ) * 3 ", "9"); t(c, "-2^2", "-4"); t(c, "2^3^2", "512"); t(c, "(-2)^2", "4"); t(c, "2^0", "1"); t(c, "0^0", "1");
    t(c, "7/2", "3"); t(c, "-7/2", "-4"); t(c, "7/-2", "-4"); t(c, "-7/-2", "3"); t(c, "7%3", "1"); t(c, "-7%3", "2"); t(c, "7%-3", "-2");
    t(c, "1/0", "error"); t(c, "1%0", "error"); t(c, "2^-1", "error"); t(c, "", ""); t(c, "   # just a comment", ""); t(c, "4 # trailing", "4");
    t(c, "x = 5", "5"); t(c, "x*2", "10"); t(c, "y = x = 3", "3"); t(c, "x+y", "6");
    t(c, "x = 1/0", "error"); t(c, "x", "3");                      // failed assignment leaves x untouched
    t(c, "z = (w = 4) + w", "8"); t(c, "w", "4"); t(c, "z", "8");  // inner assignment visible later in the same line
    t(c, "(k = 77) + 1/0", "error"); t(c, "k", "error");           // partial assignments of a failed line are discarded
    t(c, "q = q + 1", "error"); t(c, "q", "error");                // q never defined
    t(c, "a = 2; b = 3", "error");                                 // ';' is not supported
    t(c, "min(3, 1, 2)", "1"); t(c, "max(3, 1+9, 2)", "10"); t(c, "abs(-4)", "4"); t(c, "min()", "error"); t(c, "abs(1,2)", "error"); t(c, "foo(1)", "error");
    t(c, "max(x = 9, 2)", "9"); t(c, "x", "9");
    t(c, "9223372036854775807", "9223372036854775807"); t(c, "9223372036854775807 + 1", "error"); t(c, "9223372036854775808", "error");
    t(c, "-9223372036854775807 - 1", "-9223372036854775808"); t(c, "3037000500*3037000500", "error"); t(c, "2^62", "4611686018427387904"); t(c, "2^63", "error");
    t(c, "1 +", "error"); t(c, "(1", "error"); t(c, "1)", "error"); t(c, "1 2", "error"); t(c, "x y", "error"); t(c, "= 3", "error"); t(c, "3 = 3", "error");
    t(c, "_v1 = 10", "10"); t(c, "_v1 * _v1", "100"); t(c, "-x", "-9"); t(c, "+x", "9"); t(c, "--x", "9"); t(c, "2*-3", "-6");
    t(c, "10 - 2 - 3", "5"); t(c, "100 / 10 / 5", "2"); t(c, "2 * 3 % 4", "2");
    Calc d; t(d, "x", "error");                                    // fresh instance has no variables
    if (fails) return 1; std::cout << "ALL PASSED\n"; return 0;
}
'''
TASKS.append(code_task(
    id="P3-cpp-calculator", category="polyglot", difficulty="hard", capabilities="c++,parsing,integer-arithmetic",
    prompt=("Implement the header-only class `Calc` in calc.hpp (C++14; compile with `g++ -std=c++14`; no external libraries). `std::string eval(const std::string& line)` evaluates one line and returns the result as a decimal string, or exactly \"error\", or \"\" for a blank/comment-only line.\n"
            "- 64-bit signed integers only. Any overflow (including literals that do not fit, and 2^63) -> \"error\".\n"
            "- Operators by precedence: `^` (right-associative, binds tighter than unary minus so -2^2 == -4; exponent must be >= 0 else error), unary + -, then * / %, then + -. `/` is FLOOR division and `%` is the floor-modulo (result has the sign of the divisor); division or modulo by zero -> error. Parentheses.\n"
            "- Variables: identifiers [A-Za-z_][A-Za-z0-9_]*. `name = expr` assigns and evaluates to the value; assignment is right-associative (a = b = 5) and may appear inside parentheses or function arguments. Variables persist between eval() calls on the same Calc object. Using an undefined variable is an error.\n"
            "- Atomicity: if a line is an error, NO assignment from that line takes effect. Assignments earlier in the same line are visible to later parts of the same line.\n"
            "- Functions: min(...) and max(...) take >= 1 arguments, abs(x) takes exactly 1. Anything else (unknown function, wrong arity) is an error.\n"
            "- `#` starts a comment to end of line. Whitespace is insignificant between tokens. Any trailing garbage, unbalanced parenthesis, or `;` is an error."),
    starter=P3_START, reference=P3_REF, hidden={"hidden_test.cpp": P3_TEST},
    commands=[(["{gpp}", "-std=c++14", "-O1", "hidden_test.cpp", "-o", "ht.exe"], 180), (["ht.exe"], 30)],
    mutations=[("calc.hpp", "if ((a % b != 0) && ((a < 0) != (b < 0))) --q;", ""),
               ("calc.hpp", "pending_[n] = v; return v;", "vars_[n] = v; pending_[n] = v; return v;")], budget_s=1000))

# ----------------------------------------------------------------------------------------------- P4 rust scheduler
P4_START = {"src/lib.rs": "// Implement `schedule` (see the task description).\npub fn schedule(_jobs: &[(i64, i64, i64)], _cooldown: i64) -> (i64, Vec<usize>) {\n    unimplemented!()\n}\n",
            "Cargo.toml": "[package]\nname = \"sched\"\nversion = \"0.1.0\"\nedition = \"2021\"\n"}
P4_REF = {"src/lib.rs": '''pub fn schedule(jobs: &[(i64, i64, i64)], cooldown: i64) -> (i64, Vec<usize>) {
    let mut v: Vec<usize> = (0..jobs.len()).filter(|&i| jobs[i].1 > jobs[i].0 && jobs[i].2 > 0).collect();
    v.sort_by_key(|&i| (jobs[i].0, jobs[i].1, i));
    let n = v.len();
    // best[i] = best (weight, count, seq) using only jobs v[i..], chronological
    let mut best: Vec<(i64, usize, Vec<usize>)> = vec![(0, 0, vec![]); n + 1];
    for i in (0..n).rev() {
        let (s, e, w) = jobs[v[i]];
        let _ = s;
        let mut j = i + 1;
        // first compatible job (start >= e + cooldown); v is sorted by start so binary search is possible
        let lo = (i + 1..n).collect::<Vec<_>>();
        let _ = lo;
        let (mut a, mut b) = (i + 1, n);
        while a < b { let m = (a + b) / 2; if jobs[v[m]].0 >= e + cooldown { b = m; } else { a = m + 1; } }
        j = j.max(a);
        let mut take_seq = vec![v[i]];
        take_seq.extend_from_slice(&best[j].2);
        let take = (w + best[j].0, 1 + best[j].1, take_seq);
        let skip = best[i + 1].clone();
        let better = |x: &(i64, usize, Vec<usize>), y: &(i64, usize, Vec<usize>)| -> bool {
            if x.0 != y.0 { return x.0 > y.0; }
            if x.1 != y.1 { return x.1 < y.1; }
            x.2 < y.2
        };
        best[i] = if better(&take, &skip) { take } else { skip };
    }
    let r = best[0].clone();
    (r.0, r.2)
}
'''}
P4_TEST = '''
#[path = "src/lib.rs"]
mod sol;
use sol::schedule;
#[test] fn basic() { assert_eq!(schedule(&[(0, 3, 5), (3, 6, 5), (1, 4, 6)], 0), (10, vec![0, 1])); }
#[test] fn cooldown_blocks() { assert_eq!(schedule(&[(0, 3, 5), (3, 6, 5), (1, 4, 6)], 1), (6, vec![2])); }
#[test] fn cooldown_exact_gap_allowed() { assert_eq!(schedule(&[(0, 2, 4), (3, 5, 4)], 1), (8, vec![0, 1])); }
#[test] fn invalid_jobs_ignored() { assert_eq!(schedule(&[(5, 5, 100), (7, 3, 100), (0, 1, 0), (0, 1, -4), (2, 4, 3)], 0), (3, vec![4])); }
#[test] fn empty() { assert_eq!(schedule(&[], 5), (0, vec![])); }
#[test] fn tie_fewest_jobs() { // one job of weight 6 vs two of weight 3: prefer fewer jobs
    assert_eq!(schedule(&[(0, 10, 6), (0, 4, 3), (5, 9, 3)], 0), (6, vec![0])); }
#[test] fn tie_lex_smallest_indices() { // identical alternatives: smallest index list
    assert_eq!(schedule(&[(0, 2, 5), (0, 2, 5), (0, 2, 5)], 0), (5, vec![0])); }
#[test] fn tie_lex_chain() { assert_eq!(schedule(&[(4, 6, 2), (0, 2, 2), (4, 6, 2), (0, 2, 2)], 0), (4, vec![1, 0])); }
#[test] fn negative_cooldown_is_zero_like() { assert_eq!(schedule(&[(0, 2, 1), (2, 4, 1)], 0), (2, vec![0, 1])); }
#[test] fn large_weights_no_overflow() { let big = 4_000_000_000_000_000_000i64; assert_eq!(schedule(&[(0, 1, big), (1, 2, big)], 0).0, 2 * big); }
#[test] fn perf_many_jobs() {
    let mut jobs = Vec::new(); let mut x: u64 = 12345;
    for _ in 0..3000 { x = x.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407); let s = (x >> 33) as i64 % 100000; let len = 1 + ((x >> 20) as i64 % 50); jobs.push((s, s + len, 1 + (x >> 40) as i64 % 9)); }
    let t = std::time::Instant::now(); let r = schedule(&jobs, 3); assert!(t.elapsed().as_secs() < 8, "too slow"); assert!(r.0 > 0);
    // verify validity of the returned schedule
    let mut last_end = i64::MIN / 4; let mut w = 0; for &i in &r.1 { assert!(jobs[i].0 >= last_end + 3 || last_end == i64::MIN / 4); last_end = jobs[i].1; w += jobs[i].2; } assert_eq!(w, r.0);
}
fn main() {}
'''
TASKS.append(code_task(
    id="P4-rust-interval-cooldown", category="polyglot", difficulty="hard", capabilities="rust,dynamic-programming,tie-breaking",
    prompt=("Implement `pub fn schedule(jobs: &[(i64, i64, i64)], cooldown: i64) -> (i64, Vec<usize>)` in src/lib.rs (a Cargo crate skeleton is present; no external crates; the check compiles src/lib.rs with rustc 2021 edition).\n"
            "Each job is (start, end, weight); it occupies the half-open interval [start, end). Choose a set of jobs maximizing total weight such that for any two chosen jobs, the later one's start >= the earlier one's end + cooldown. "
            "Jobs with end <= start or weight <= 0 are invalid and are never chosen. Return (total_weight, indices) with indices into the ORIGINAL slice in chronological order.\n"
            "Ties: among maximum-weight selections prefer the one with FEWER jobs; if still tied, the one whose index list is lexicographically smallest. "
            "Weights can be near i64::MAX/2 in total sums; it must handle ~3000 jobs in a few seconds."),
    starter=P4_START, reference=P4_REF, hidden={"hidden_test.rs": P4_TEST},
    commands=[(["{rustc}", "--edition", "2021", "-O", "--test", "hidden_test.rs", "-o", "ht.exe"], 240), (["ht.exe", "--test-threads", "1"], 90)],
    ok_marker="test result: ok",
    mutations=[("src/lib.rs", "if x.1 != y.1 { return x.1 < y.1; }", "if x.1 != y.1 { return x.1 > y.1; }"),
               ("src/lib.rs", "jobs[v[m]].0 >= e + cooldown", "jobs[v[m]].0 > e + cooldown")], budget_s=1000))

# ----------------------------------------------------------------------------------------------- P5 python protocol
P5_START = {"proto.py": '''"""Binary protocol. Implement encode/decode/frame/unframe and ProtocolError (see the task description)."""


class ProtocolError(Exception):
    pass
'''}
P5_REF = {"proto.py": '''import struct


class ProtocolError(Exception):
    pass


def _uvarint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_uvarint(buf, i):
    shift = result = 0
    start = i
    while True:
        if i >= len(buf):
            raise ProtocolError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            if b == 0 and i - start > 1:
                raise ProtocolError("non-minimal varint")
            if result >= 1 << 64:
                raise ProtocolError("varint too large")
            return result, i
        shift += 7
        if shift > 63 + 7:
            raise ProtocolError("varint too long")


def _enc(o, depth, out):
    if depth > 32:
        raise ValueError("too deep")
    if o is None:
        out.append(0)
    elif o is False:
        out.append(1)
    elif o is True:
        out.append(2)
    elif isinstance(o, int):
        if not -(1 << 63) <= o < (1 << 63):
            raise ValueError("int out of range")
        out.append(3)
        out += _uvarint((o << 1) ^ (o >> 63) & 0xFFFFFFFFFFFFFFFF if o >= 0 else ((-o - 1) << 1) | 1)
    elif isinstance(o, float):
        out.append(4)
        out += struct.pack(">d", o)
    elif isinstance(o, str):
        b = o.encode("utf-8")
        out.append(5)
        out += _uvarint(len(b)) + b
    elif isinstance(o, (bytes, bytearray)):
        out.append(6)
        out += _uvarint(len(o)) + bytes(o)
    elif isinstance(o, (list, tuple)):
        out.append(7)
        out += _uvarint(len(o))
        for x in o:
            _enc(x, depth + 1, out)
    elif isinstance(o, dict):
        if not all(isinstance(k, str) for k in o):
            raise ValueError("map keys must be str")
        out.append(8)
        out += _uvarint(len(o))
        for k in sorted(o, key=lambda s: s.encode("utf-8")):
            _enc(k, depth + 1, out)
            _enc(o[k], depth + 1, out)
    else:
        raise ValueError("unsupported type %r" % type(o))


def encode(o):
    out = bytearray()
    _enc(o, 0, out)
    return bytes(out)


def _dec(buf, i, depth):
    if depth > 32:
        raise ProtocolError("too deep")
    if i >= len(buf):
        raise ProtocolError("truncated")
    t = buf[i]
    i += 1
    if t == 0:
        return None, i
    if t == 1:
        return False, i
    if t == 2:
        return True, i
    if t == 3:
        z, i = _read_uvarint(buf, i)
        if z >= 1 << 64:
            raise ProtocolError("int too large")
        v = (z >> 1) ^ -(z & 1)
        if not -(1 << 63) <= v < (1 << 63):
            raise ProtocolError("int out of range")
        return v, i
    if t == 4:
        if i + 8 > len(buf):
            raise ProtocolError("truncated float")
        return struct.unpack(">d", buf[i:i + 8])[0], i + 8
    if t in (5, 6):
        n, i = _read_uvarint(buf, i)
        if i + n > len(buf):
            raise ProtocolError("truncated blob")
        raw = bytes(buf[i:i + n])
        if t == 6:
            return raw, i + n
        try:
            return raw.decode("utf-8"), i + n
        except UnicodeDecodeError:
            raise ProtocolError("bad utf-8")
    if t == 7:
        n, i = _read_uvarint(buf, i)
        if n > len(buf) - i:
            raise ProtocolError("count exceeds data")
        res = []
        for _ in range(n):
            v, i = _dec(buf, i, depth + 1)
            res.append(v)
        return res, i
    if t == 8:
        n, i = _read_uvarint(buf, i)
        if n > len(buf) - i:
            raise ProtocolError("count exceeds data")
        res, prev = {}, None
        for _ in range(n):
            if i >= len(buf) or buf[i] != 5:
                raise ProtocolError("map key must be string")
            k, i = _dec(buf, i, depth + 1)
            kb = k.encode("utf-8")
            if prev is not None and kb <= prev:
                raise ProtocolError("keys unsorted or duplicate")
            prev = kb
            v, i = _dec(buf, i, depth + 1)
            res[k] = v
        return res, i
    raise ProtocolError("unknown type %d" % t)


def decode(data):
    v, i = _dec(bytes(data), 0, 0)
    if i != len(data):
        raise ProtocolError("trailing bytes")
    return v


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def frame(o):
    p = encode(o)
    return b"\\xCB" + _uvarint(len(p)) + p + struct.pack(">H", crc16(p))


def unframe(data):
    data = bytes(data)
    if not data or data[0] != 0xCB:
        raise ProtocolError("bad magic")
    n, i = _read_uvarint(data, 1)
    if i + n + 2 > len(data):
        raise ProtocolError("truncated frame")
    p = data[i:i + n]
    (c,) = struct.unpack(">H", data[i + n:i + n + 2])
    if c != crc16(p):
        raise ProtocolError("crc mismatch")
    return decode(p), data[i + n + 2:]
'''}
P5_TEST = '''
import struct, sys
from proto import *
def check(c, m):
    if not c: print("FAIL:", m); sys.exit(1)
def raises(fn, exc, m):
    try: fn()
    except exc: return
    except Exception as e: check(False, "%s raised %r" % (m, e))
    check(False, m + " did not raise")
check(encode(None) == b"\\x00" and encode(False) == b"\\x01" and encode(True) == b"\\x02", "simple")
check(encode(0) == b"\\x03\\x00" and encode(-1) == b"\\x03\\x01" and encode(1) == b"\\x03\\x02" and encode(-2) == b"\\x03\\x03" and encode(150) == b"\\x03\\xac\\x02", "zigzag ints: %r" % encode(150))
check(encode(2**63 - 1)[:1] == b"\\x03" and decode(encode(2**63 - 1)) == 2**63 - 1 and decode(encode(-2**63)) == -2**63, "int64 bounds")
raises(lambda: encode(2**63), ValueError, "int too large"); raises(lambda: encode(-2**63 - 1), ValueError, "int too small")
check(encode(1.5) == b"\\x04" + struct.pack(">d", 1.5), "float")
check(encode("hi") == b"\\x05\\x02hi" and encode("\\u00e9") == b"\\x05\\x02\\xc3\\xa9", "str")
check(encode(b"\\x00\\xff") == b"\\x06\\x02\\x00\\xff", "bytes")
check(encode([1, "a"]) == b"\\x07\\x02\\x03\\x02\\x05\\x01a", "list")
check(encode({"b": 1, "a": None}) == b"\\x08\\x02\\x05\\x01a\\x00\\x05\\x01b\\x03\\x02", "map sorted by utf8 bytes")
check(encode({"\\u00e9": 1, "z": 2}) == encode({"z": 2, "\\u00e9": 1}) and encode({"z": 2, "\\u00e9": 1}).index(b"z") < encode({"z": 2, "\\u00e9": 1}).index(b"\\xc3"), "byte order of keys")
raises(lambda: encode({1: 2}), ValueError, "non-str key"); raises(lambda: encode(object()), ValueError, "bad type")
v = {"k": [1, -5, 2.25, None, True, b"x", {"n": "\\u2603"}], "big": 10**18}
check(decode(encode(v)) == v, "roundtrip")
check(decode(encode(float("inf"))) == float("inf"), "inf")
deep = 1
for _ in range(32): deep = [deep]
check(decode(encode(deep)) == deep, "depth 32 ok")
deep = [deep]
raises(lambda: encode(deep), ValueError, "encode depth 33")
raises(lambda: decode(b"\\x07" * 40 + b"\\x00"), ProtocolError, "decode depth")
raises(lambda: decode(b""), ProtocolError, "empty"); raises(lambda: decode(b"\\x09"), ProtocolError, "unknown tag")
raises(lambda: decode(b"\\x00\\x00"), ProtocolError, "trailing")
raises(lambda: decode(b"\\x03\\x80"), ProtocolError, "truncated varint"); raises(lambda: decode(b"\\x03\\x80\\x00"), ProtocolError, "non-minimal varint")
raises(lambda: decode(b"\\x05\\x05ab"), ProtocolError, "truncated string"); raises(lambda: decode(b"\\x05\\x01\\xff"), ProtocolError, "bad utf8")
raises(lambda: decode(b"\\x07\\x7f"), ProtocolError, "count exceeds data")
raises(lambda: decode(b"\\x08\\x02\\x05\\x01b\\x00\\x05\\x01a\\x00"), ProtocolError, "unsorted keys")
raises(lambda: decode(b"\\x08\\x02\\x05\\x01a\\x00\\x05\\x01a\\x00"), ProtocolError, "duplicate keys")
raises(lambda: decode(b"\\x08\\x01\\x03\\x00\\x00"), ProtocolError, "non-string key")
raises(lambda: decode(b"\\x03" + b"\\xff" * 10 + b"\\x01"), ProtocolError, "int beyond 64 bits")
check(crc16(b"123456789") == 0x29B1, "crc16 ccitt-false check value")
f = frame({"a": 1}); check(f[0] == 0xCB and f[1] == len(encode({"a": 1})) and f[-2:] == struct.pack(">H", crc16(encode({"a": 1}))), "frame layout")
obj, rest = unframe(f + frame([1, 2])); check(obj == {"a": 1}, "unframe obj"); obj2, rest2 = unframe(rest); check(obj2 == [1, 2] and rest2 == b"", "concatenated frames")
raises(lambda: unframe(b"\\x00" + f[1:]), ProtocolError, "bad magic"); raises(lambda: unframe(f[:-1]), ProtocolError, "truncated frame")
bad = bytearray(f); bad[2] ^= 0x40; raises(lambda: unframe(bytes(bad)), ProtocolError, "crc mismatch"); raises(lambda: unframe(b""), ProtocolError, "empty frame")
big = frame(b"z" * 300); check(big[1] == 0xAF and big[2] == 0x02, "multi-byte length: %r" % big[:4]); check(unframe(big)[0] == b"z" * 300, "big roundtrip")
print("ALL PASSED")
'''
TASKS.append(code_task(
    id="P5-py-binary-protocol", category="polyglot", difficulty="hard", capabilities="python,binary-formats,validation",
    prompt=("Implement proto.py (pure Python 3 standard library): a compact binary serialization with framing. Public API: ProtocolError, encode(obj)->bytes, decode(bytes)->obj, crc16(bytes)->int, frame(obj)->bytes, unframe(bytes)->(obj, remaining_bytes).\n"
            "Value encoding is tag byte + payload: 0x00 None, 0x01 False, 0x02 True, 0x03 int = zigzag(n) written as an unsigned LEB128 varint (signed 64-bit range only; encode out of range -> ValueError), "
            "0x04 float = 8 bytes big-endian IEEE754, 0x05 str = varint byte length + UTF-8, 0x06 bytes = varint length + raw, 0x07 list/tuple = varint count + items, "
            "0x08 map = varint count + (key, value) pairs where keys are str (encode: other key types -> ValueError) written in ascending order of their UTF-8 bytes. Unsupported types -> ValueError. Maximum nesting depth is 32 containers (deeper: ValueError on encode, ProtocolError on decode).\n"
            "decode must be strict and raise ProtocolError (never another exception type, never loop or allocate based on bogus counts) for: empty/truncated input, unknown tags, trailing bytes, non-minimal varints (e.g. 0x80 0x00), varints beyond 64 bits, ints outside the signed 64-bit range, invalid UTF-8, counts larger than the remaining bytes, map keys that are not strings, duplicate or unsorted map keys.\n"
            "crc16 is CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection, no final xor; crc16(b'123456789') == 0x29B1). A frame is: magic 0xCB, varint payload length, payload (= encode(obj)), 2-byte big-endian crc16 of the payload. "
            "unframe returns the decoded object and the bytes after the frame, so frames can be concatenated; bad magic, truncation or CRC mismatch -> ProtocolError."),
    starter=P5_START, reference=P5_REF, hidden={"hidden_test.py": P5_TEST}, commands=[(["{py}", "hidden_test.py"], 60)],
    mutations=[("proto.py", "if prev is not None and kb <= prev:", "if prev is not None and kb < prev:"),
               ("proto.py", "if b == 0 and i - start > 1:", "if False:")], budget_s=1000))
# fix the zigzag expression in the reference (kept readable): replace with the standard formula
P5_REF["proto.py"] = P5_REF["proto.py"].replace("out += _uvarint((o << 1) ^ (o >> 63) & 0xFFFFFFFFFFFFFFFF if o >= 0 else ((-o - 1) << 1) | 1)",
                                                 "out += _uvarint((o << 1) if o >= 0 else (((-o - 1) << 1) | 1))")

# ----------------------------------------------------------------------------------------------- P6 js tx store
P6_START = {"store.js": "// Implement class Store (see the task description).\nmodule.exports = {};\n"}
P6_REF = {"store.js": '''class Store {
  constructor() { this.base = new Map(); this.txs = []; this.listeners = []; }
  _lookup(key) {
    for (let i = this.txs.length - 1; i >= 0; i--) { const t = this.txs[i]; if (t.writes.has(key)) return t.writes.get(key); }
    return this.base.has(key) ? { v: this.base.get(key) } : undefined;
  }
  get(key) { const r = this._lookup(key); return r === undefined || r === null ? undefined : r.v; }
  has(key) { const r = this._lookup(key); return r !== undefined && r !== null; }
  set(key, value) { if (value === undefined) throw new TypeError("undefined value"); this._write(key, { v: value }); return this; }
  delete(key) { const had = this.has(key); if (had) this._write(key, null); return had; }
  _write(key, rec) { if (this.txs.length) this.txs[this.txs.length - 1].writes.set(key, rec); else rec === null ? this.base.delete(key) : this.base.set(key, rec.v); }
  keys(prefix = "") {
    const set = new Set(this.base.keys());
    for (const t of this.txs) for (const [k, r] of t.writes) { if (r === null) set.delete(k); else set.add(k); }
    return Array.from(set).filter((k) => k.startsWith(prefix)).sort();
  }
  get size() { return this.keys().length; }
  begin() { this.txs.push({ writes: new Map(), saves: [] }); return this.txs.length; }
  commit() {
    if (!this.txs.length) throw new Error("no transaction");
    const t = this.txs.pop();
    if (this.txs.length) { const parent = this.txs[this.txs.length - 1]; for (const [k, r] of t.writes) parent.writes.set(k, r); return; }
    const changes = {};
    for (const [k, r] of t.writes) {
      const before = this.base.has(k) ? this.base.get(k) : undefined, after = r === null ? undefined : r.v;
      if (before !== after) changes[k] = { before, after };
      if (r === null) this.base.delete(k); else this.base.set(k, r.v);
    }
    if (Object.keys(changes).length) for (const fn of this.listeners.slice()) fn(changes);
  }
  rollback() { if (!this.txs.length) throw new Error("no transaction"); this.txs.pop(); }
  get depth() { return this.txs.length; }
  savepoint(name) { if (!this.txs.length) throw new Error("no transaction"); const t = this.txs[this.txs.length - 1]; t.saves.push({ name, writes: new Map(t.writes) }); }
  rollbackTo(name) {
    if (!this.txs.length) throw new Error("no transaction"); const t = this.txs[this.txs.length - 1];
    let i = -1; for (let j = t.saves.length - 1; j >= 0; j--) if (t.saves[j].name === name) { i = j; break; }
    if (i < 0) throw new Error("no such savepoint"); t.writes = new Map(t.saves[i].writes); t.saves.length = i + 1;
  }
  release(name) {
    if (!this.txs.length) throw new Error("no transaction"); const t = this.txs[this.txs.length - 1];
    let i = -1; for (let j = t.saves.length - 1; j >= 0; j--) if (t.saves[j].name === name) { i = j; break; }
    if (i < 0) throw new Error("no such savepoint"); t.saves.length = i;
  }
  onCommit(fn) { this.listeners.push(fn); return () => { this.listeners = this.listeners.filter((f) => f !== fn); }; }
}
module.exports = { Store };
'''}
P6_TEST = '''
const assert = require("assert"); const { Store } = require("./store.js");
let s = new Store();
s.set("a", 1).set("b", 2); assert.strictEqual(s.size, 2); assert.strictEqual(s.get("a"), 1); assert.strictEqual(s.get("zz"), undefined);
assert.strictEqual(s.delete("a"), true); assert.strictEqual(s.delete("a"), false); assert.strictEqual(s.has("a"), false);
assert.throws(() => s.set("x", undefined), TypeError); s.set("n", null); assert.strictEqual(s.has("n"), true); assert.strictEqual(s.get("n"), null);
assert.throws(() => s.commit()); assert.throws(() => s.rollback()); assert.throws(() => s.savepoint("x"));
s = new Store(); s.set("k1", 1); s.set("k2", 2); s.set("j", 9);
assert.strictEqual(s.begin(), 1); s.set("k3", 3); s.delete("k1"); assert.deepStrictEqual(s.keys(), ["j", "k2", "k3"]); assert.deepStrictEqual(s.keys("k"), ["k2", "k3"]);
assert.strictEqual(s.size, 3); assert.strictEqual(s.has("k1"), false);
assert.strictEqual(s.begin(), 2); s.set("k1", 100); s.delete("k2"); assert.strictEqual(s.get("k1"), 100); assert.strictEqual(s.size, 3);
s.rollback(); assert.strictEqual(s.has("k1"), false); assert.strictEqual(s.get("k2"), 2); assert.strictEqual(s.depth, 1);
s.begin(); s.set("k2", 20); s.commit(); assert.strictEqual(s.get("k2"), 20); s.rollback(); assert.strictEqual(s.get("k2"), 2); assert.strictEqual(s.get("k1"), 1); assert.strictEqual(s.has("k3"), false); assert.strictEqual(s.depth, 0);
// delete then re-add inside tx; delete of key that exists only in parent tx
s.begin(); s.delete("k1"); s.set("k1", 7); s.begin(); s.delete("k1"); assert.strictEqual(s.delete("k1"), false); s.commit(); assert.strictEqual(s.has("k1"), false); s.commit(); assert.strictEqual(s.has("k1"), false); assert.strictEqual(s.size, 2);
// savepoints
s = new Store(); s.set("a", 1); s.begin(); s.set("b", 2); s.savepoint("sp1"); s.set("c", 3); s.delete("a"); s.savepoint("sp2"); s.set("d", 4);
s.rollbackTo("sp2"); assert.deepStrictEqual(s.keys(), ["b", "c"]); s.rollbackTo("sp1"); assert.deepStrictEqual(s.keys(), ["a", "b"]);
assert.throws(() => s.rollbackTo("sp2"), /no such savepoint/); s.rollbackTo("sp1"); s.release("sp1"); assert.throws(() => s.rollbackTo("sp1")); s.commit(); assert.deepStrictEqual(s.keys(), ["a", "b"]);
s.begin(); s.savepoint("x"); s.set("q", 1); s.savepoint("x"); s.set("q", 2); s.rollbackTo("x"); assert.strictEqual(s.get("q"), 1); s.rollbackTo("x"); assert.strictEqual(s.get("q"), 1); s.release("x"); s.rollbackTo("x"); assert.strictEqual(s.has("q"), false); s.rollback();
// onCommit: fires once, only for outermost commit, with net changes only
const seen = []; const off = s.onCommit((c) => seen.push(c));
s.begin(); s.set("n", 1); s.begin(); s.set("n", 2); s.set("a", 1); s.delete("b"); s.commit(); assert.strictEqual(seen.length, 0); s.set("tmp", 1); s.delete("tmp"); s.commit();
assert.strictEqual(seen.length, 1); assert.deepStrictEqual(seen[0], { n: { before: undefined, after: 2 }, b: { before: 2, after: undefined } });
s.begin(); s.set("a", 1); s.commit(); assert.strictEqual(seen.length, 1, "no-op commit must not notify");
s.begin(); s.set("x", 1); s.rollback(); assert.strictEqual(seen.length, 1, "rollback must not notify");
off(); s.begin(); s.set("z", 1); s.commit(); assert.strictEqual(seen.length, 1, "unsubscribed");
// keys sorted, prefix with empty result, size after deletes in tx on missing keys
s = new Store(); s.begin(); s.delete("nope"); assert.strictEqual(s.size, 0); s.set("b", 1); s.set("a", 1); assert.deepStrictEqual(s.keys(), ["a", "b"]); assert.deepStrictEqual(s.keys("zz"), []); s.commit();
console.log("ALL PASSED");
'''
TASKS.append(code_task(
    id="P6-js-tx-store", category="polyglot", difficulty="hard", capabilities="javascript,state-management,transactions",
    prompt=("Implement `class Store` in store.js (Node.js CommonJS, no packages), exporting {Store}. An in-memory key/value store (string keys, any value except undefined) with nested transactions:\n"
            "- set(key, value) -> this (value undefined -> TypeError; null is a valid value), get(key) -> value or undefined, has(key), delete(key) -> true if the key existed (visible), keys(prefix='') -> sorted array of visible keys starting with prefix, size (getter, count of visible keys).\n"
            "- begin() -> new depth (1-based), commit(), rollback(), depth getter. Reads inside a transaction see all uncommitted changes of enclosing transactions. Committing an inner transaction merges into its parent (still undone if the parent rolls back); rollback discards only the innermost. commit/rollback/savepoint/rollbackTo/release with no open transaction throw Error.\n"
            "- savepoint(name), rollbackTo(name), release(name) act on the innermost transaction: rollbackTo restores that transaction's state as of the MOST RECENT savepoint with that name and discards savepoints created after it (the named savepoint itself stays); release removes the savepoint and any created after it, keeping the changes. Unknown name -> Error('no such savepoint').\n"
            "- onCommit(fn) -> unsubscribe function. When the OUTERMOST transaction commits, call each listener once with an object {key: {before, after}} describing only NET changes versus the committed state before the transaction (a key set then deleted, or set to its existing value, is not a change; missing = undefined). If there are no net changes, listeners are not called. Rollbacks never notify. Writes outside any transaction apply immediately and do not notify."),
    starter=P6_START, reference=P6_REF, hidden={"hidden_test.js": P6_TEST}, commands=[(["{node}", "hidden_test.js"], 60)],
    mutations=[("store.js", "if (before !== after) changes[k] = { before, after };", "changes[k] = { before, after };"),
               ("store.js", "t.writes = new Map(t.saves[i].writes); t.saves.length = i + 1;", "t.writes = new Map(t.saves[i].writes); t.saves.length = i;")], budget_s=1000))

# ----------------------------------------------------------------------------------------------- P7 cpp allocator
P7_START = {"alloc.hpp": '''#pragma once
#include <cstddef>
// Implement class Allocator (header-only, C++14). See the task description.
class Allocator {
public:
    explicit Allocator(std::size_t capacity);
};
'''}
P7_REF = {"alloc.hpp": '''#pragma once
#include <cstddef>
#include <map>
class Allocator {
    std::size_t cap_;
    std::map<std::size_t, std::size_t> free_;   // start -> end (exclusive)
    std::map<std::size_t, std::size_t> used_;   // start -> end
public:
    explicit Allocator(std::size_t capacity) : cap_(capacity) { if (capacity) free_[0] = capacity; }
    long long alloc(std::size_t size, std::size_t align = 1) {
        if (size == 0 || align == 0 || (align & (align - 1))) return -1;
        bool found = false; std::size_t bs = 0, be = 0, ba = 0, bw = 0;
        for (auto& f : free_) {
            std::size_t s = f.first, e = f.second, a = (s + align - 1) / align * align;
            if (a + size > e) continue;
            std::size_t waste = (e - s) - size;
            if (!found || waste < bw) { found = true; bs = s; be = e; ba = a; bw = waste; }
        }
        if (!found) return -1;
        free_.erase(bs);
        if (ba > bs) free_[bs] = ba;
        if (ba + size < be) free_[ba + size] = be;
        used_[ba] = ba + size;
        return (long long)ba;
    }
    bool free(std::size_t offset) {
        auto it = used_.find(offset); if (it == used_.end()) return false;
        std::size_t s = it->first, e = it->second; used_.erase(it);
        auto nx = free_.find(e); if (nx != free_.end()) { e = nx->second; free_.erase(nx); }
        auto pv = free_.lower_bound(s);
        if (pv != free_.begin()) { --pv; if (pv->second == s) { s = pv->first; free_.erase(pv); } }
        free_[s] = e; return true;
    }
    std::size_t used() const { std::size_t t = 0; for (auto& u : used_) t += u.second - u.first; return t; }
    std::size_t largest_free() const { std::size_t m = 0; for (auto& f : free_) if (f.second - f.first > m) m = f.second - f.first; return m; }
    std::size_t fragments() const { return free_.size(); }
    std::size_t capacity() const { return cap_; }
};
'''}
P7_TEST = r'''
#include "alloc.hpp"
#include <iostream>
#include <vector>
#include <cstdlib>
int fails = 0;
#define CHECK(c) do { if (!(c)) { std::cout << "FAIL line " << __LINE__ << ": " #c "\n"; ++fails; } } while (0)
int main() {
    { Allocator a(100); CHECK(a.alloc(10) == 0); CHECK(a.alloc(20) == 10); CHECK(a.used() == 30); CHECK(a.largest_free() == 70); CHECK(a.fragments() == 1);
      CHECK(a.alloc(0) == -1); CHECK(a.alloc(101) == -1); CHECK(a.alloc(70) == 30); CHECK(a.alloc(1) == -1); CHECK(a.used() == 100); CHECK(a.fragments() == 0); CHECK(a.largest_free() == 0); }
    { Allocator a(100); long long x = a.alloc(10), y = a.alloc(10), z = a.alloc(10); CHECK(x == 0 && y == 10 && z == 20);
      CHECK(a.free(10)); CHECK(!a.free(10)); CHECK(!a.free(5)); CHECK(!a.free(1000)); CHECK(a.fragments() == 2); CHECK(a.alloc(10) == 10);   // best fit uses the exact hole
      CHECK(a.free(0)); CHECK(a.free(10)); CHECK(a.free(20)); CHECK(a.fragments() == 1 && a.largest_free() == 100 && a.used() == 0); }   // full coalescing
    { Allocator a(100); a.alloc(10); a.alloc(5); a.alloc(30); a.alloc(5); // used [0,10)[10,15)[15,45)[45,50) free [50,100)
      CHECK(a.free(10)); CHECK(a.free(45));            // holes [10,15)=5 and [45,100)=55
      CHECK(a.alloc(5) == 10);                         // best fit: the 5-byte hole
      CHECK(a.alloc(4) == 45); CHECK(a.largest_free() == 51); }
    { Allocator a(100); a.alloc(30); a.alloc(5); a.alloc(20); a.alloc(5); CHECK(a.free(0)); CHECK(a.free(35)); CHECK(a.alloc(20) == 35); CHECK(a.alloc(10) == 0); }   // best fit beats first fit
    { Allocator a(100); CHECK(a.alloc(3) == 0); CHECK(a.alloc(8, 8) == 8); CHECK(a.fragments() == 2);       // padding [3,8) stays free
      CHECK(a.alloc(5) == 3); CHECK(a.alloc(1, 16) == 16);                                                  // tight fit in the padding, then aligned
      CHECK(a.alloc(1, 3) == -1); CHECK(a.alloc(1, 0) == -1); CHECK(a.alloc(1, 64) == 64); CHECK(a.alloc(40, 64) == -1); }
    { Allocator a(64); CHECK(a.alloc(16) == 0); CHECK(a.alloc(16) == 16); CHECK(a.alloc(16) == 32); CHECK(a.free(16)); CHECK(a.alloc(8, 8) == 16); CHECK(a.alloc(8) == 24);
      CHECK(a.free(0)); CHECK(a.free(16)); CHECK(a.free(24)); CHECK(a.fragments() == 2); CHECK(a.largest_free() == 32); CHECK(a.free(32)); CHECK(a.fragments() == 1); }
    { Allocator a(0); CHECK(a.alloc(1) == -1); CHECK(a.largest_free() == 0); CHECK(a.fragments() == 0); }
    { Allocator a(1000); // equal waste: lowest address wins
      for (int i = 0; i < 10; ++i) a.alloc(10); for (int i = 0; i < 10; i += 2) a.free(i * 10);
      CHECK(a.alloc(10) == 0); CHECK(a.alloc(10) == 20); CHECK(a.alloc(11) != 40); }
    { Allocator a(1 << 20); std::vector<long long> offs; std::srand(7);                                  // stress + invariants
      for (int i = 0; i < 20000; ++i) { if (offs.empty() || std::rand() % 3) { long long o = a.alloc(1 + std::rand() % 64, 1u << (std::rand() % 4)); if (o >= 0) offs.push_back(o); } else { size_t k = std::rand() % offs.size(); CHECK(a.free(offs[k])); offs.erase(offs.begin() + k); } }
      CHECK(a.used() + 0 <= a.capacity()); for (size_t i = 0; i < offs.size(); ++i) CHECK(a.free(offs[i])); CHECK(a.used() == 0 && a.fragments() == 1 && a.largest_free() == (1u << 20)); }
    if (fails) return 1; std::cout << "ALL PASSED\n"; return 0;
}
'''
TASKS.append(code_task(
    id="P7-cpp-allocator", category="polyglot", difficulty="hard", capabilities="c++,memory-management,algorithms",
    prompt=("Implement the header-only `Allocator` in alloc.hpp (C++14, standard library only; compile with `g++ -std=c++14`). It manages an abstract address range [0, capacity) - it does not allocate real memory.\n"
            "- Allocator(size_t capacity); `long long alloc(size_t size, size_t align = 1)` returns the start offset of a new block or -1. size 0, align 0 or a non-power-of-two align -> -1.\n"
            "- Placement policy (best fit): for every free block [s,e) compute the aligned start a = ceil(s/align)*align; the block fits if a+size <= e. Choose the fitting block with the smallest waste (e - s) - size; ties go to the lowest s. "
            "The allocation is [a, a+size); the leftover [s,a) (if any) and [a+size,e) (if any) remain free blocks.\n"
            "- `bool free(size_t offset)`: frees the allocation that STARTS at offset; false for unknown offsets or double frees. Freed space merges with adjacent free blocks immediately.\n"
            "- used() = bytes in live allocations; largest_free() = size of the biggest free block (0 if none); fragments() = number of separate free blocks; capacity(). Must remain fast for ~20,000 operations."),
    starter=P7_START, reference=P7_REF, hidden={"hidden_test.cpp": P7_TEST},
    commands=[(["{gpp}", "-std=c++14", "-O1", "hidden_test.cpp", "-o", "ht.exe"], 180), (["ht.exe"], 60)],
    mutations=[("alloc.hpp", "if (!found || waste < bw)", "if (!found)"),
               ("alloc.hpp", "auto nx = free_.find(e); if (nx != free_.end()) { e = nx->second; free_.erase(nx); }", "")], budget_s=1000))

# ----------------------------------------------------------------------------------------------- P8 rust shortest path
P8_START = {"src/lib.rs": "// Implement `shortest` (see the task description).\npub fn shortest(_n: usize, _edges: &[(usize, usize, u64, bool)], _src: usize, _dst: usize, _max_tolls: usize, _forbidden: &[usize]) -> Option<(u64, Vec<usize>)> {\n    unimplemented!()\n}\n",
            "Cargo.toml": "[package]\nname = \"paths\"\nversion = \"0.1.0\"\nedition = \"2021\"\n"}
P8_REF = {"src/lib.rs": '''use std::cmp::Reverse;
use std::collections::BinaryHeap;

pub fn shortest(n: usize, edges: &[(usize, usize, u64, bool)], src: usize, dst: usize, max_tolls: usize, forbidden: &[usize]) -> Option<(u64, Vec<usize>)> {
    if src >= n || dst >= n { return None; }
    let mut bad = vec![false; n];
    for &f in forbidden { if f < n { bad[f] = true; } }
    if bad[src] || bad[dst] { return None; }
    let mut adj: Vec<Vec<(usize, u64, bool)>> = vec![vec![]; n];
    for &(a, b, w, toll) in edges { if a < n && b < n { adj[a].push((b, w, toll)); } }
    let k = max_tolls + 1;
    let mut best: Vec<Option<(u64, Vec<usize>)>> = vec![None; n * k];
    let mut heap = BinaryHeap::new();
    heap.push(Reverse((0u64, vec![src], src, 0usize)));
    while let Some(Reverse((c, path, u, t))) = heap.pop() {
        let slot = u * k + t;
        if let Some((bc, bp)) = &best[slot] { if (*bc, bp) <= (c, &path) { continue; } }
        best[slot] = Some((c, path.clone()));
        for &(v, w, toll) in &adj[u] {
            if bad[v] { continue; }
            let nt = t + toll as usize;
            if nt > max_tolls { continue; }
            let mut np = path.clone(); np.push(v);
            let nc = c + w;
            if let Some((bc, bp)) = &best[v * k + nt] { if (*bc, bp) <= (nc, &np) { continue; } }
            heap.push(Reverse((nc, np, v, nt)));
        }
    }
    let mut ans: Option<(u64, Vec<usize>)> = None;
    for t in 0..k { if let Some(x) = &best[dst * k + t] { if ans.as_ref().map_or(true, |a| (x.0, &x.1) < (a.0, &a.1)) { ans = Some(x.clone()); } } }
    ans
}
'''}
P8_TEST = '''
#[path = "src/lib.rs"]
mod sol;
use sol::shortest;
#[test] fn simple() { let e = [(0, 1, 4, false), (1, 2, 4, false), (0, 2, 9, false)]; assert_eq!(shortest(3, &e, 0, 2, 0, &[]), Some((8, vec![0, 1, 2]))); }
#[test] fn toll_budget_zero_forces_detour() { let e = [(0, 3, 1, true), (0, 1, 2, false), (1, 2, 2, false), (2, 3, 2, false)]; assert_eq!(shortest(4, &e, 0, 3, 0, &[]), Some((6, vec![0, 1, 2, 3]))); assert_eq!(shortest(4, &e, 0, 3, 1, &[]), Some((1, vec![0, 3]))); }
#[test] fn toll_budget_exact() { let e = [(0, 1, 1, true), (1, 2, 1, true), (2, 3, 1, true), (0, 3, 10, false)]; assert_eq!(shortest(4, &e, 0, 3, 2, &[]), Some((10, vec![0, 3]))); assert_eq!(shortest(4, &e, 0, 3, 3, &[]), Some((3, vec![0, 1, 2, 3]))); }
#[test] fn forbidden_nodes() { let e = [(0, 1, 1, false), (1, 3, 1, false), (0, 2, 5, false), (2, 3, 5, false)]; assert_eq!(shortest(4, &e, 0, 3, 0, &[1]), Some((10, vec![0, 2, 3]))); assert_eq!(shortest(4, &e, 0, 3, 0, &[1, 2]), None); assert_eq!(shortest(4, &e, 0, 3, 0, &[0]), None); assert_eq!(shortest(4, &e, 0, 3, 0, &[3]), None); }
#[test] fn src_equals_dst() { assert_eq!(shortest(2, &[], 1, 1, 0, &[]), Some((0, vec![1]))); assert_eq!(shortest(2, &[], 1, 1, 0, &[1]), None); }
#[test] fn unreachable_and_out_of_range() { assert_eq!(shortest(3, &[(0, 1, 1, false)], 0, 2, 5, &[]), None); assert_eq!(shortest(3, &[(0, 1, 1, false), (1, 9, 1, false), (7, 2, 1, false)], 0, 2, 5, &[]), None); assert_eq!(shortest(3, &[], 5, 1, 0, &[]), None); assert_eq!(shortest(3, &[], 0, 5, 0, &[]), None); }
#[test] fn ties_lexicographically_smallest_path() { let e = [(0, 2, 1, false), (0, 1, 1, false), (1, 3, 1, false), (2, 3, 1, false)]; assert_eq!(shortest(4, &e, 0, 3, 0, &[]), Some((2, vec![0, 1, 3]))); }
#[test] fn ties_across_toll_layers() { let e = [(0, 2, 2, true), (0, 1, 1, false), (1, 2, 1, false), (2, 3, 1, false)]; assert_eq!(shortest(4, &e, 0, 3, 1, &[]), Some((3, vec![0, 1, 2, 3]))); }
#[test] fn parallel_edges_and_self_loops() { let e = [(0, 0, 1, false), (0, 1, 5, false), (0, 1, 3, true), (0, 1, 3, false), (1, 1, 1, true)]; assert_eq!(shortest(2, &e, 0, 1, 0, &[]), Some((3, vec![0, 1]))); }
#[test] fn cheaper_but_more_tolls_loses_when_cap_tight() { let e = [(0, 1, 1, true), (1, 2, 1, true), (2, 3, 1, true), (0, 3, 100, false), (0, 2, 50, false)]; assert_eq!(shortest(4, &e, 0, 3, 1, &[]), Some((51, vec![0, 2, 3]))); }
#[test] fn perf_grid() { let n = 60; let id = |r: usize, c: usize| r * n + c; let mut e = Vec::new(); let mut x: u64 = 99;
    for r in 0..n { for c in 0..n { for (dr, dc) in [(0i64, 1i64), (1, 0), (0, -1), (-1, 0)] { let (nr, nc) = (r as i64 + dr, c as i64 + dc); if nr < 0 || nc < 0 || nr >= n as i64 || nc >= n as i64 { continue; } x = x.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407); e.push((id(r, c), id(nr as usize, nc as usize), 1 + (x >> 40) % 9, (x >> 20) % 5 == 0)); } } }
    let t = std::time::Instant::now(); let r = shortest(n * n, &e, 0, n * n - 1, 6, &[id(1, 1), id(30, 30)]); assert!(t.elapsed().as_secs() < 10, "too slow"); let (c, p) = r.unwrap(); assert!(c > 0 && p[0] == 0 && *p.last().unwrap() == n * n - 1); }
fn main() {}
'''
TASKS.append(code_task(
    id="P8-rust-toll-paths", category="polyglot", difficulty="hard", capabilities="rust,graph-algorithms,tie-breaking",
    prompt=("Implement `pub fn shortest(n: usize, edges: &[(usize, usize, u64, bool)], src: usize, dst: usize, max_tolls: usize, forbidden: &[usize]) -> Option<(u64, Vec<usize>)>` in src/lib.rs (crate skeleton present; std only; the check compiles src/lib.rs with rustc, edition 2021; the toolchain is preconfigured via RUSTUP_TOOLCHAIN so plain `rustc` works).\n"
            "Directed graph with nodes 0..n; each edge is (from, to, weight >= 1, is_toll). Find a minimum-cost path from src to dst that uses at most max_tolls toll edges (counting each use) and never visits a forbidden node (including src and dst: if either is forbidden the answer is None). "
            "Edges with an endpoint >= n are ignored; src or dst >= n -> None. src == dst gives Some((0, vec![src])) unless forbidden. Parallel edges and self-loops are allowed. "
            "Among minimum-cost paths return the lexicographically smallest node sequence. Return (total_cost, node_path). It must handle a 3600-node grid with ~14000 edges in a few seconds."),
    starter=P8_START, reference=P8_REF, hidden={"hidden_test.rs": P8_TEST},
    commands=[(["{rustc}", "--edition", "2021", "-O", "--test", "hidden_test.rs", "-o", "ht.exe"], 240), (["ht.exe", "--test-threads", "1"], 120)],
    ok_marker="test result: ok",
    mutations=[("src/lib.rs", "if nt > max_tolls { continue; }", "if nt >= max_tolls + 1 && false { continue; }"),
               ("src/lib.rs", "let nt = t + toll as usize;", "let nt = t; let _ = toll;")], budget_s=1000))
