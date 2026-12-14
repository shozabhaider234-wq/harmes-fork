# Commit hashes before and after the publication cleanup

Before publication, the unpublished commits were rewritten to replace a local Windows user name in committed files
with `bench`. Nothing else changed. Benchmark manifests, run metadata and older reports keep the hashes recorded at
the time; this table translates the ones quoted in the repository. Tags named in those documents, other than
`team-a-v1.0` and `baseline-hermes`, are local and were not published.

| Recorded | Published | Commit |
|---|---|---|
| `8047c6e6c3` | `71912b3daa` | bench(learning): harder live A/B/C task suite with hidden scorers, runner and first results |
| `c7a86697db` | `6d7f2215f5` | feat(learning): evidence-based activation policy, fresh live A/B/C suite and results |
| `1be33d7c68` | `2d49cc3218` | bench(complete): terminal, longcot and oolong tasks; 36-task independent suite validated |
| `826c221555` | `168b465625` | bench(complete): partial Track 1 rep 1 results (62/72 runs; provider usage limit reached) |
| `f71c4476dc` | `605bde6b21` | bench(complete): full results, analysis and report (360 scored runs) |
| `e0a5179ddb` | `d6e1232fd7` | bench(memory): suites A/B/C, generators, scorers, runner, validation, frozen manifest |
| `01aaa726bf` | `1b82ab5768` | docs(memory): retrieval root-cause analysis for the memory-architecture benchmark; preserve rep-1 results |
| `cc5c80b360` | `5c6ca2e978` | fix(memd): search session history by keywords, not the whole phrase |
| `965915348e` | `32c1ce3a2d` | fix(memd): leave this chat's live turns out of history search inside the query |
| `72b7f0523b` | `5457cdec1f` | feat(memd): read a whole history message in slices through source(limit, cursor) |
| `2dd030bc1f` | `67f6256e8e` | bench(memory): second fresh held-out set (Y1-Y4) for the post-nudge checkpoint |
| `f3949804b4` | `cdba405294` | docs(memory): ingestion token diagnosis; fix double-counted ingestion totals in the held-out summary |
| `27a7e1a702` | `7cf766f729` | feat(memory): lean memory review (memory.review_request: lean), learning single-turn signal gate, comparison harness |
| `040d6b0325` | `b93503fb4f` | docs(memory): lean memory review optimization report and results |
| `8ff473eaf8` | `c988e70100` | feat(memory): background_save_guard capacity mode; guard summary tools |
| `a59ebfd243` | `cbf2fdd743` | docs(memory): main-agent memory overhead diagnosis; freeze lean + capacity guard architecture |
| `ad3b19ae65` | `9e4ee19bc9` | feat(memory): memory.review_statements: broad (third-person updates reach the review; reads do not count as saved); capacity analysis tools |
| `72d3d0c539` | `680ad7af67` | docs(memory): structured memory capacity analysis; frozen architecture retained |
| `3eee38b843` | `4dd30dc345` | feat(memory): decoupled storage tiers (experimental, memd.json decoupled_storage): standing vs retrievable semantic memory, overflow stored instead of parked, snapshot completeness per tier; workload U1-U4 and tools |
| `2a75c61ebf` | `c5e8da33c7` | docs(memory): decoupled storage evaluation: 4-arm live results (2 reps), RAM, offline scaling, report; frozen architecture retained as default |
| `924a7b199c` | `ca37c98bcd` | feat(memory): adopt decoupled storage as the final Team A configuration after reliability validation |
| `10ca400d2b` | `e7ed72a0b0` | bench: final comparison harness: fresh sealed static histories S1-S6, re-seeded A2/arena data, explicit final-architecture guard, frozen manifest |
| `a00e4d7e0b` | `137fcb10d2` | bench: final Team A vs original Hermes comparison: results, analysis, report |
| `1c8bcda366` | `8fec4274ce` | merge: final Team A memory architecture (team-a-v1.0) |
