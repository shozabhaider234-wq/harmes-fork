# Query-conditioned prefetch candidate report

## Candidate

The benchmark-only hook patches `MemoryProvider.prefetch` in `sitecustomize.py`,
guarded to the `hermes-memd` provider. It calls the real `MemdMemoryProvider`
recall path at turn start with a 128-token budget, passes the current user
message as the query, and returns summary text only. It strips record IDs and
source references before adding evidence to current-turn user content. The normal
`memd_memory` tool remains enabled. The stable prompt and older transcript rows
are not changed.

The harness query is the full user message: the fixed benchmark instruction plus
`Question: <canonical question>`. It contains no expected answer or source ID.
The offline comparison also tested the canonical question by itself. Fixture IDs
and accepted answers were consulted only after retrieval, by the scorer.

## Live first-request evidence

Run `completion-20261123T170353Z-43c8a623` used the real completion harness, six
questions, a real isolated memd daemon, and existing Codex OAuth. A startup patch
miss meant A-02 and B-01 had no treatment; D-01 did not complete. I exclude those
three rows. Valid traces for E-02, F-02, and G-01 show two namespace retrieval
calls per query, ten results returned, one summary selected (105–110 estimated
tokens), and 75–125 ms per prefetch. All three received injected evidence. The
trace records only a query hash/length, provider module, counts, timing, and
status.

An exact-request capture for E-02 is in
`results/completion-20261123T171943Z-a1a3cb75/`. The first provider request
contained the candidate block, so the turn-start hook delivered its result before
the request. However, the block said “Project Atlas vector retrieval uses HNSW”; it
did not contain the requested port `7318`. The request diagnostic confirms the
expected fact was absent from the first input. The model then called
`memd_memory.recall`; the turn used two provider API calls and reported 30,186
tokens. The final answer text named port 7318, but the harness scorer marked the
row incorrect.

That request is evidence for the live treatment recorded in the run; the later
offline `compact_readable` package check is a separate packing comparison, not a
replay of the captured provider request. Its positive E-02 packaging result is
not a live success claim.

The three valid rows show no reduction in provider continuations: E-02 and F-02
still called `memd_memory.recall` and used two API calls; G-01 used two API calls
and unexpectedly called `memory.add`. G-01 had no memory requirement, so its two
prefetch namespace reads were unnecessary. The candidate adds backend work even
when it does not avoid a model continuation.

## Backend-only retrieval and packing probe

`backend_probe.py` queried the same isolated fixture profiles with each canonical
question and the harness-prefixed version. Each query variant made two real
namespace retrieval calls, then passed the identical ten returned hits to
`ContextBuilder` at 1,200 tokens and at 128 tokens. Gold/source identifiers and
expected answer strings were used only after retrieval to score whether the
target appeared in the returned package.

| Case | Target in top 10 / 1,200-token package | Rank at 1,200 (bare / prefixed) | In 128-token package (bare / prefixed) |
|---|---:|---:|---:|
| A-02 metadata | Yes | 1 / 1 | Yes / Yes |
| B-01 fixture size | Yes | 1 / 1 | Yes / Yes |
| D-01 current endpoint | Yes | 8 / 9 | No / No |
| E-02 API port | Yes | 2 / 2 | No / No |
| F-02 unknown manager | No expected target | — | — |
| G-01 arithmetic | No expected target | — | — |

The roomy package selected all ten retrieved hits (about 872–889 tokens). The
128-token package selected one hit (about 103–110 tokens). Thus E-02 and D-01
were retrieved but lost during 128-token packing; the harness prefix did not
change that result. The E-02 live request confirms the retained rank-one hit was
the irrelevant HNSW summary while the correct port at rank two was dropped.

The paired raw retrieval measurement made 24 namespace retrieval calls across
its six questions and two query variants. An earlier probe iteration made 48
calls while comparing separately packed provider responses, and one rerun made
another 24 calls while correcting target scoring. Those 96 diagnostic reads made
no provider calls. They are separate from candidate-turn reads and from the six
broad initial-snapshot reads per B profile.

## Conclusion and limits

This prototype does not demonstrate lower total work or fewer provider calls.
Its main failure is selection under the 128-token budget, not absence from the
retriever's top ten. It also retrieves for F-02 and G-01, where no known fact is
available to retrieve. A follow-up would need to test a relevance-aware compact
selector or a high-confidence skip policy, with all retrieval and snapshot costs
counted. No matched A/B completion-run comparison is claimed here.

## Reproduction checks and measured variants

The same captured top-ten hit sets were also passed through the
`compact_readable` formatter at 128 tokens, then stripped of IDs and source
references as the candidate does. It included the target summary for A-02,
B-01, and E-02; it did not include D-01. F-02 had no target and G-01 was
self-contained. This is an offline packing result only; it does not establish
that a full live turn would avoid a recall tool call. The fixture profiles are
preserved under `runtime-artifacts/localappdata/`, and `backend_probe.py`
defaults to them when `LOCALAPPDATA` is unset.

An experimental lexical reranker was briefly added after the recorded
measurements. It was not validated and has been removed from the candidate and
probe. The current candidate uses the direct retrieval order; no reranking
benefit is claimed.

From the checkout root, run `python benchmarks/compact_initial_context/luna_prefetch/backend_probe.py`
to repeat the offline backend/packing check. It makes two local namespace reads
per query variant and no model requests. `selfcheck.py` validates query gating;
`selfcheck_runtime.py` exercises the prefetch hook and trace format with a fake
retrieval package. That self-check does not validate the memd client or daemon.
