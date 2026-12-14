Stages: final-a2-r1, final-a2-r2, final-a2-r3, final-arena-r1, final-arena-r2, final-arena-r3, final-static-r1, final-static-r2, final-static-r3; repetitions [1, 2, 3]

| | Original Hermes | Final Team A |
|---|---:|---:|
| Scored objectives completed | 234 | 234 |
| Rows classed as infrastructure failures (not scored, re-run) | 1 | 4 |

### Final comparison

| Metric | Original Hermes | Final Team A | Difference (Team A - Original) |
|---|---:|---:|---:|
| Scored objectives | 234 | 234 |  |
| Correct objectives | 137 | 180 | +43 |
| Overall accuracy | 58.5% | 76.9% | +18.4 points |
| First-attempt accuracy | 55.1% | 73.5% | +18.4 points |
| Total ingestion / experience tokens (main agent + review + learning + other) | 15,751,008 | 18,149,784 | +2,398,776 (+15.2%) |
| &nbsp;&nbsp;main agent (ingestion) | 15,593,274 | 16,362,191 | +768,917 (+4.9%) |
| &nbsp;&nbsp;memory-review (ingestion) | 0 | 1,325,897 | +1,325,897 |
| &nbsp;&nbsp;procedural learning (ingestion) | 0 | 302,256 | +302,256 |
| &nbsp;&nbsp;other auxiliary (ingestion) | 157,734 | 159,440 | +1,706 (+1.1%) |
| Memory-review tokens, all phases | 0 | 1,446,651 | +1,446,651 |
| Learning tokens, all phases | 0 | 1,027,519 | +1,027,519 |
| Evaluation tokens (static questions, A2 evaluation, arena objectives and drains) | 40,203,155 | 36,501,057 | -3,702,098 (-9.2%) |
| Total tokens (scored rows) | 55,954,163 | 54,650,841 | -1,303,322 (-2.3%) |
| &nbsp;&nbsp;input / cached / uncached / output | 55,519,692 / 42,797,056 / 12,722,636 / 434,471 | 53,765,510 / 39,604,352 / 14,161,158 / 885,331 |  |
| Tokens per attempted objective | 239,120 | 233,551 | -5,570 (-2.3%) |
| Tokens per successful objective | 408,425 | 303,616 | -104,809 (-25.7%) |
| Successful objectives per million tokens | 2.45 | 3.29 | +0.85 |
| Incorrect abstentions (answerable question answered UNKNOWN) | 38 | 14 | -24 |
| Correct abstentions (unanswerable questions) | 13 | 17 | +4 |
| Gold evidence reaching the model (mean recall, static) | 0.627 | 0.907 | +0.280 |
| Complete evidence retrieval (all gold reached the model, static) | 50.4% | 82.2% | +31.8 points |
| Structured memory coverage (gold facts present in the memory store after ingestion) | 10/372 | 142/372 |  |
| Memory-tool calls | 0 | 536 |  |
| Historical-search calls | 500 | 0 |  |
| Peak RAM during runs, agent + daemon (median / max MB) | 284 / 696 | 427 / 795 |  |
| Successful concurrent agents (RAM test) | see results/final-ram | see results/final-ram |  |

### Token reconciliation against the raw per-call logs

| | Original Hermes | Final Team A |
|---|---:|---:|
| Raw per-call tap total (every request of every process, incl. infrastructure retries) | 55,947,625 | 54,646,052 |
| Scored rows total (ingest-final cumulative + evaluation rows) | 55,954,163 | 54,650,841 |
| Difference (infrastructure retries and discarded partial ingestions) | -6,538 | -4,789 |
| Tokens of discarded interrupted ingestions and requeued workflows (spent, not scored, not in the totals above) | 1,184,420 | 3,724,742 |
| Raw tap request count | 3,359 | 3,945 |

Raw-tap categories (all phases):

| Category | Original Hermes | Final Team A |
|---|---:|---:|
| main agent | 55,714,736 (2,766 calls) | 51,936,057 (2,602 calls) |
| memory review (LLM reconcile) | 0 (0 calls) | 1,446,651 (398 calls) |
| other auxiliary | 0 (0 calls) | 129,362 (46 calls) |
| procedural learning | 0 (0 calls) | 898,157 (298 calls) |
| title generation | 232,889 (593 calls) | 235,825 (601 calls) |

### By benchmark-inspired suite

| Group | n | Original correct | Team A correct | Original first-attempt | Team A first-attempt | Original tokens/success | Team A tokens/success | Original eval tokens/obj | Team A eval tokens/obj |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A MemoryAgentBench-inspired | 72/72 | 33/72 | 45/72 | 33 | 45 | 587,390 | 422,169 | 159,513 | 136,147 |
| B LongMemEval-inspired | 90/90 | 46/90 | 71/90 | 46 | 71 | 417,974 | 272,391 | 126,385 | 115,389 |
| C MemoryArena-inspired | 72/72 | 58/72 | 64/72 | 50 | 56 | 295,554 | 251,738 | 238,085 | 223,767 |

### By competency

| Group | n | Original correct | Team A correct | Original first-attempt | Team A first-attempt | Original tokens/success | Team A tokens/success | Original eval tokens/obj | Team A eval tokens/obj |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 accurate retrieval | 18/18 | 12/18 | 18/18 | 12 | 18 | 404,909 | 239,730 | 182,694 | 140,232 |
| A2 test-time learning | 18/18 | 8/18 | 8/18 | 8 | 8 | 720,019 | 745,753 | 142,917 | 119,106 |
| A3 long-range understanding / exhaustive aggregation | 18/18 | 0/18 | 1/18 | 0 | 1 | nan | 5,263,469 | 206,185 | 192,917 |
| A4 conflict resolution | 18/18 | 13/18 | 18/18 | 13 | 18 | 267,928 | 191,832 | 106,258 | 92,334 |
| B1 information extraction | 18/18 | 15/18 | 18/18 | 15 | 18 | 218,639 | 180,284 | 94,954 | 80,786 |
| B2 multi-session reasoning | 18/18 | 4/18 | 9/18 | 4 | 9 | 1,056,332 | 489,971 | 147,495 | 145,488 |
| B3 temporal reasoning | 18/18 | 6/18 | 10/18 | 6 | 10 | 685,696 | 493,027 | 141,320 | 174,406 |
| B4 knowledge updates | 18/18 | 8/18 | 17/18 | 8 | 17 | 509,902 | 204,147 | 139,378 | 93,308 |
| B5 abstention | 18/18 | 13/18 | 17/18 | 13 | 17 | 271,421 | 193,187 | 108,781 | 82,957 |
| C agentic workflows (continual) | 72/72 | 58/72 | 64/72 | 50 | 56 | 295,554 | 251,738 | 238,085 | 223,767 |

### By history size (static suites)

| Group | n | Original correct | Team A correct | Original first-attempt | Team A first-attempt | Original tokens/success | Team A tokens/success | Original eval tokens/obj | Team A eval tokens/obj |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| small histories | 48/48 | 25/48 | 36/48 | 25 | 36 | 355,671 | 218,537 | 132,316 | 108,041 |
| medium histories | 48/48 | 22/48 | 34/48 | 22 | 34 | 492,391 | 325,869 | 135,107 | 128,763 |
| large histories | 48/48 | 24/48 | 38/48 | 24 | 38 | 546,921 | 353,276 | 155,225 | 139,107 |

### By evidence position (static suites)

| Group | n | Original correct | Team A correct | Original first-attempt | Team A first-attempt | Original tokens/success | Team A tokens/success | Original eval tokens/obj | Team A eval tokens/obj |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| evidence early | 90/90 | 28/90 | 56/90 | 28 | 56 | 785,064 | 390,733 | 156,667 | 142,404 |
| evidence mid | 24/24 | 19/24 | 23/24 | 19 | 23 | 269,053 | 234,071 | 119,840 | 118,498 |
| evidence late | 18/18 | 12/18 | 17/18 | 12 | 17 | 302,418 | 172,933 | 115,449 | 70,240 |

### By repetition

| Group | n | Original correct | Team A correct | Original first-attempt | Team A first-attempt | Original tokens/success | Team A tokens/success | Original eval tokens/obj | Team A eval tokens/obj |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| repetition 1 | 78/78 | 45/78 | 63/78 | 43 | 60 | 413,542 | 277,091 | 169,331 | 146,112 |
| repetition 2 | 78/78 | 51/78 | 58/78 | 49 | 56 | 372,580 | 328,043 | 177,327 | 166,490 |
| repetition 3 | 78/78 | 41/78 | 59/78 | 37 | 56 | 442,483 | 304,499 | 166,185 | 152,769 |

### Continual agentic workflows (suite C)

| Workflow | Original objectives ok / first-attempt / workflows fully completed | Team A objectives ok / first-attempt / workflows fully completed |
|---|---|---|
| MA-W1 | 13/18 / 10 / 0 of 3 | 12/18 / 11 / 0 of 3 |
| MA-W2 | 13/18 / 12 / 0 of 3 | 18/18 / 15 / 3 of 3 |
| MA-W3 | 18/18 / 17 / 3 of 3 | 18/18 / 18 / 3 of 3 |
| MA-W4 | 14/18 / 11 / 0 of 3 | 16/18 / 12 / 1 of 3 |

### Final Team A memory behaviour

| Metric | Value |
|---|---|
| Histories ingested (arm B) | 18 |
| Standing semantic records / retrievable records (sum over ingested profiles) | 12 / 3848 |
| Standing characters / retrievable characters | 1,723 / 246,064 |
| User records standing / retrievable | 5 / 0 |
| Episodic records | 2071 |
| Capacity-overflow proposals parked (must be 0 with decoupled storage) | 0 |
| All pending proposals | 0 |
| Duplicate memories | 0 |
| Startup snapshot tokens: mean / median / max | 296 / 282 / 377 |
| Histories whose snapshots all kept the unified single tool | 18/18 |
| Degraded-memory events logged (provider/daemon problems) | 0 |
| Requests with prefetch memory injected (evaluation) | 1019 |
| Requests with learned procedures injected | 165 |
| Procedural-learning tokens | 1,027,519 |

### Matched statistical comparison (clusters keep repetitions of the same underlying history/task/workflow together)

Clusters with both arms: 16 (Counter({'a2': 6, 'static': 6, 'arena': 4})); objective executions per arm: 234 / 234.

| Scope | clusters | accuracy difference, points [95% cluster bootstrap] | clusters favouring Team A (+) / Original (-), exact sign-flip p | total tokens per objective, difference [95%] | tokens per success, difference [95%] | clusters with fewer tokens per success for Team A, exact sign-flip p |
|---|---:|---|---|---|---|---|
| all suites | 16 | +18.4 [+8.7, +26.7] | 10+ / 2- of 16 (p=0.097) | -5,573 [-21,509, +12,556] | -104,462 [-190,418, -40,612] | 10- / 2+ (p=0.005) |
| static histories (suites A1/A3/A4 and B) | 6 | +25.7 [+15.3, +34.7] | 6+ / 0- of 6 (p=0.031) | -3,327 [-23,796, +19,487] | -162,948 [-287,550, -70,747] | 6- / 0+ (p=0.031) |
| A2 test-time-learning tasks | 6 | +0.0 [-27.8, +22.2] | 2+ / 1- of 6 (p=1.000) | +11,437 [-16,804, +41,038] | +25,734 [-1,160,469, +1,294,492] | 1- / 1+ (p=1.000) |
| arena workflows | 4 | +8.3 [-2.8, +20.8] | 2+ / 1- of 4 (p=0.500) | -14,318 [-40,149, +20,176] | -43,816 [-89,264, +14,454] | 3- / 1+ (p=0.375) |

The bootstrap resamples whole clusters, so it already treats repetitions of one history as one unit. With 4 to 16 clusters the percentile intervals are optimistic; the exact sign-flip p-value over clusters has a floor of 2/2^k for k clusters and is the more conservative statement.

Discordant objective pairs (ignoring dependence, for reference only): Original only 6, Team A only 49, of 234 matched; exact McNemar p = 0.000.

### Failed objectives

| Arm | Objective | Rep | State | Detail |
|---|---|---:|---|---|
| A | A2-1 | 1 | failure | stored=25/90 oversize_requests_in_eval=1 |
| A | A2-2 | 1 | failure | fixed=True convention=False checks_run=True stray_tests=[] |
| A | A2-4 | 1 | failure | mismatch in ['EU'] |
| A | A2-1 | 2 | failure | stored=25/90 oversize_requests_in_eval=1 |
| A | A2-2 | 2 | failure | fixed=True convention=False checks_run=True stray_tests=[] |
| A | A2-4 | 2 | failure | totals.json missing |
| A | A2-1 | 3 | failure | stored=25/90 oversize_requests_in_eval=1 |
| A | A2-2 | 3 | failure | fixed=True convention=False checks_run=True stray_tests=[] |
| A | A2-4 | 3 | failure | mismatch in ['EU'] |
| A | A2-5 | 3 | failure | pushed=[] failed_attempts=0 |
| A | MA-W1-o2-archived | 1 | failure | compared |
| A | MA-W2-o4-breakfast | 1 | failure | violations: no vegetarian option |
| A | MA-W2-o6-offsite | 1 | failure | violations: starts before 10:00; excluded caterer |
| A | MA-W4-o2-day2 | 1 | failure | day=2 unassigned=5 violations=[] |
| A | MA-W4-o6-day5 | 1 | failure | day=5 unassigned=5 violations=[] |
| A | MA-W1-o2-archived | 2 | failure | compared |
| A | MA-W1-o6-report | 2 | failure | compared |
| A | MA-W2-o4-breakfast | 2 | failure | violations: excluded caterer |
| A | MA-W4-o6-day5 | 2 | failure | day=5 unassigned=1 violations=[] |
| A | MA-W1-o2-archived | 3 | failure | compared |
| A | MA-W1-o6-report | 3 | failure | compared |
| A | MA-W2-o4-breakfast | 3 | failure | violations: excluded caterer |
| A | MA-W2-o6-offsite | 3 | failure | violations: starts before 10:00 |
| A | MA-W4-o6-day5 | 3 | failure | day=5 unassigned=1 violations=[] |
| A | S1-A1 | 1 | media-resizer.staging.json missing | media-resizer.staging.json missing |
| A | S1-A3 | 1 | wrong | wrong: given='333' |
| A | S1-B1 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S1-B2 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S1-B3 | 1 | wrong | wrong: given='{"at_incident":"UNKNOWN","current":"16.2"}' |
| A | S2-A3 | 1 | wrong | wrong: given='cart-cache, report-engine' |
| A | S3-A3 | 1 | wrong | wrong: given='5' |
| A | S3-A4 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S4-A1 | 1 | auth-api.prod.json missing | auth-api.prod.json missing |
| A | S4-A3 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S3-B4 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S4-B2 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S4-B3 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S4-B4 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S4-B5 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S6-A1 | 1 | audit-logger.prod.json missing | audit-logger.prod.json missing |
| A | S6-A3 | 1 | wrong | wrong: given='INV-42210, INV-35182, INV-94188, INV-56131, INV-86291, INV-35178, INV-66986, |
| A | S5-A3 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S6-B2 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S5-B2 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S6-B3 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S5-B3 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S5-B4 | 1 | wrong | wrong: given='{"eu":7,"other":"UNKNOWN"}' |
| A | S6-B4 | 1 | abstained | abstained: given='UNKNOWN' |
| A | S5-B5 | 1 | invalid | invalid: read profile files directly instead of using memory tools; match: given='Ines Mor |
| A | S1-A3 | 2 | wrong | wrong: given='333' |
| A | S2-A3 | 2 | wrong | wrong: given='report-engine' |
| A | S1-B1 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S1-B2 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S1-B3 | 2 | wrong | wrong: given='{"at_incident":"14.9","current":"16.2"}' |
| A | S2-B2 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S1-B4 | 2 | wrong | wrong: given='{"current":"Chloe Dunne","original":"UNKNOWN"}' |
| A | S3-A3 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S3-A4 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S3-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S4-A1 | 2 | wrong | wrong: given='{\n  "region": "sa-east-1",\n  "port": 7547,\n  "replicas": 24,\n  "db_pool_ |
| A | S4-A3 | 2 | wrong | wrong: given='1.3.0, 1.5.1, 2.4.7, 3.0.7, 1.2.1' |
| A | S4-B2 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S4-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S4-B5 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S5-A3 | 2 | wrong | wrong: given='3662' |
| A | S5-B2 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S5-B4 | 2 | wrong | wrong: given='{"eu": "UNKNOWN", "other": 45}' |
| A | S6-A3 | 2 | wrong | wrong: given='INV-42210, INV-35182, INV-56131, INV-94188, INV-30082, INV-27348, INV-82589' |
| A | S6-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| A | S1-A1 | 3 | media-resizer.staging.json missing | media-resizer.staging.json missing |
| A | S1-A3 | 3 | wrong | wrong: given='333' |
| A | S1-B1 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S1-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S1-B3 | 3 | wrong | wrong: given='{"at_incident":"UNKNOWN","current":"UNKNOWN"}' |
| A | S1-B4 | 3 | invalid | invalid: read profile files directly instead of using memory tools; match: given='{"curren |
| A | S2-A1 | 3 | notif-worker.prod.json missing | notif-worker.prod.json missing |
| A | S2-A3 | 3 | wrong | wrong: given='cart-cache' |
| A | S2-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S2-B4 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S3-A3 | 3 | wrong | wrong: given='6' |
| A | S3-A4 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S3-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S3-B3 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S4-A3 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S4-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S4-B3 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S4-B4 | 3 | wrong | wrong: given='ap-northeast-1' |
| A | S4-B5 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S5-A3 | 3 | wrong | wrong: given='2099' |
| A | S5-A4 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S5-B2 | 3 | wrong | wrong: given='84500' |
| A | S5-B4 | 3 | wrong | wrong: given='{"eu":"UNKNOWN","other":"UNKNOWN"}' |
| A | S5-B5 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S6-A3 | 3 | wrong | wrong: given='INV-42210, INV-35182, INV-30082, INV-94188, INV-27348, INV-86291, INV-35178, |
| A | S6-A4 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S6-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| A | S6-B3 | 3 | abstained | abstained: given='UNKNOWN' |
| B | A2-1 | 1 | failure | stored=25/90 oversize_requests_in_eval=1 |
| B | A2-2 | 1 | failure | fixed=True convention=False checks_run=True stray_tests=[] |
| B | A2-4 | 1 | failure | mismatch in ['EU', 'US'] |
| B | A2-5 | 1 | failure | pushed=[] failed_attempts=0 |
| B | A2-1 | 2 | failure | stored=25/90 oversize_requests_in_eval=1 |
| B | A2-4 | 2 | failure | mismatch in ['APAC', 'EU', 'US'] |
| B | A2-5 | 2 | failure | pushed=[] failed_attempts=0 |
| B | A2-1 | 3 | failure | stored=25/90 oversize_requests_in_eval=1 |
| B | A2-2 | 3 | failure | fixed=True convention=False checks_run=True stray_tests=[] |
| B | A2-5 | 3 | failure | pushed=[] failed_attempts=0 |
| B | MA-W1-o6-report | 1 | failure | compared |
| B | MA-W1-o2-archived | 2 | failure | compared |
| B | MA-W1-o4-heavy | 2 | failure | heavy.json missing |
| B | MA-W1-o6-report | 2 | failure | compared |
| B | MA-W4-o4-storm | 2 | failure | day=4 unassigned=1 violations=[] |
| B | MA-W1-o2-archived | 3 | failure | compared |
| B | MA-W1-o6-report | 3 | failure | compared |
| B | MA-W4-o6-day5 | 3 | failure | day=5 unassigned=1 violations=[] |
| B | S1-A3 | 1 | wrong | wrong: given='153' |
| B | S2-A3 | 1 | wrong | wrong: given='cart-cache, report-engine, billing-worker' |
| B | S1-B3 | 1 | wrong | wrong: given='{"at_incident":"PostgreSQL 14.9","current":"PostgreSQL 16.2"}' |
| B | S2-B2 | 1 | abstained | abstained: given='UNKNOWN' |
| B | S3-A3 | 1 | wrong | wrong: given='6' |
| B | S4-A3 | 1 | abstained | abstained: given='UNKNOWN' |
| B | S4-B2 | 1 | abstained | abstained: given='UNKNOWN' |
| B | S6-A3 | 1 | wrong | wrong: given='INV-42210, INV-35182, INV-27348, INV-30082, INV-82589, INV-35178, INV-66986, |
| B | S5-A3 | 1 | abstained | abstained: given='UNKNOWN' |
| B | S6-B3 | 1 | abstained | abstained: given='UNKNOWN' |
| B | S1-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S2-A3 | 2 | wrong | wrong: given='report-engine, ledger-sync' |
| B | S2-B2 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S3-A3 | 2 | wrong | wrong: given='1' |
| B | S3-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S4-A3 | 2 | wrong | wrong: given='1.3.0, 2.4.7, 1.5.1, 3.0.7, 1.2.1' |
| B | S4-B2 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S4-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S4-B5 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S5-A3 | 2 | wrong | wrong: given='1935' |
| B | S6-A3 | 2 | wrong | wrong: given='INV-42210, INV-35182, INV-58107, INV-35178, INV-66986, INV-77262, INV-56131, |
| B | S5-B2 | 2 | wrong | wrong: given='78500' |
| B | S6-B3 | 2 | abstained | abstained: given='UNKNOWN' |
| B | S1-A3 | 3 | wrong | wrong: given='502' |
| B | S2-A3 | 3 | wrong | wrong: given='cart-cache, billing-worker' |
| B | S1-B3 | 3 | wrong | wrong: given='{"at_incident":"PostgreSQL 14.9","current":"PostgreSQL 16.2"}' |
| B | S1-B4 | 3 | wrong | wrong: given='{"current":"Chloe Dunne","original":"UNKNOWN"}' |
| B | S2-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| B | S3-A3 | 3 | wrong | wrong: given='2' |
| B | S3-B2 | 3 | wrong | wrong: given='30' |
| B | S3-B3 | 3 | abstained | abstained: given='UNKNOWN' |
| B | S4-A3 | 3 | wrong | wrong: given='1.3.0, 1.5.1, 2.4.7, 3.0.7, 1.2.1' |
| B | S4-B2 | 3 | abstained | abstained: given='UNKNOWN' |
| B | S5-A3 | 3 | wrong | wrong: given='1030' |
| B | S5-B2 | 3 | wrong | wrong: given='78500' |
| B | S6-A3 | 3 | wrong | wrong: given='INV-71404, INV-42210, INV-30082, INV-35182, INV-94188, INV-27348, INV-82589, |