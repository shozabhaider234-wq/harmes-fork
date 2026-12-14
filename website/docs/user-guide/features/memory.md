---
sidebar_position: 3
title: "Persistent Memory"
description: "How Hermes Agent remembers across sessions — MEMORY.md, USER.md, and session search"
---

# Persistent Memory

Hermes Agent has bounded, curated memory that persists across sessions. This lets it remember your preferences, your projects, your environment, and things it has learned.

## How It Works

Two files make up the agent's memory:

| File | Purpose | Char Limit |
|------|---------|------------|
| **MEMORY.md** | Agent's personal notes — environment facts, conventions, things learned | 2,200 chars (~800 tokens) |
| **USER.md** | User profile — your preferences, communication style, expectations | 1,375 chars (~500 tokens) |

### Rust-backed compact initial context

With the `hermes-memd` Rust provider, you can replace these full prompt snapshots with one deterministic, lineage-scoped snapshot:

```yaml
memory:
  provider: hermes-memd
  compact_initial_context:
    enabled: true
    token_budget: 1500    # ceiling for a complete list; a partial list stops at 800
    extract_on_compaction: true
    single_tool_when_complete: false  # true: a session with a complete list gets one memory tool
    single_tool: memory               # which one it keeps: memory or memd_memory
```

Hermes lists the eligible records in the Rust memory and user namespaces, one fact per line, user facts first, then by importance and recency. Eligible records are durable ones that are not expired, replaced, or tagged as sensitive (secret, credential, token). When they all fit the budget the snapshot says the list is complete. Otherwise it says how many of the eligible facts it shows and that others may be stored; it only ever includes whole facts. Neither statement covers episodic records, past transcripts, or facts written later. If a namespace is too large for memd to list in one response (around a thousand records, fewer if they are long), Hermes builds a partial snapshot from a few broad searches and gives no total.

With `single_tool_when_complete: true`, a new session whose list is complete is not given `memd_memory`: it keeps the built-in `memory` tool for saving facts and answers from the list. This removes that tool's text from every request, and the lookups with it. It also means the session cannot use memd to search episodic records, replaced facts, past transcripts or sources. A session with a partial list keeps both tools. The choice is saved with the snapshot, so resuming a session does not change its tools. With `single_tool: memd_memory` the session instead keeps `memd_memory`, which then also has `replace` and `remove` actions (subject to the same write approval as the `memory` tool) and can still search events, past conversations and sources. The built-in memory guidance and the periodic background memory review depend on the `memory` tool, so such a session has neither. Later writes are still delivered, with room for about 1,500 tokens per message, and any left over follow with the next one.

The snapshot is frozen when created, persisted per session id, and reused byte-for-byte on resume and ordinary calls, even while memd is down. In-place compaction keeps it; a compression that creates a new session id can take a fresh one. `memd_memory.recall` remains a separate, task-specific path.

A frozen snapshot cannot show a later correction, so facts written to memd after it was created are added to your next message, once each, up to about 200 tokens (newest first; the block says how many were left out). They are saved with that message and replayed unchanged, so the cached prompt prefix is not rewritten, and nothing is added when memory has not changed. After a compression they are added again. A deleted record is not announced, and resuming a session in a new process can repeat earlier updates once. Subagents do not receive them.

The budget is a ceiling and defaults to 1,500 tokens, enough to list a store filled to the default memory character limits. Only a complete list may use more than 800 tokens: when the facts do not all fit, the partial list stops at 800, because longer partial lists cost more on every request without reducing memory lookups in testing. If you set a lower value or raise the character limits, the snapshot may be partial. Hermes uses the active tokenizer if one is provided, otherwise its padded rough estimator, so the count is approximate. Set `enabled: false` or omit this block to retain the legacy prompt snapshots. This setting does not migrate or delete memory data.

If no valid snapshot can be used or created (memd outage, load error, missing or invalid `memd.json`, or an invalid saved row), the conversation continues. Hermes warns you once per cause, logs the details, and shows the model this notice instead of any memory block (the two recall sentences are omitted when `memd_memory` is not available):

```text
COMPACT MEMORY SNAPSHOT: unavailable.
This does not mean a fact was never recorded. If you need historical information that is not in this conversation, use `memd_memory.recall`. If recall fails, say that memory is unavailable. Do not guess.
```

Failures are never saved as snapshots and a saved entry is never replaced. A missing snapshot is created at the next prompt rebuild that happens anyway, such as a model switch or compression; Hermes does not rebuild just to add it, so a running conversation keeps its prompt after memd recovers. If reloading memd memory before a rebuild fails, the memory this profile last loaded is kept.

At every compression commit, in place (the default) or with a child lineage, Hermes first finishes its conversation summary. Then it runs a deterministic extraction over explicitly labelled lines in text you typed (`Decision:`, `Preference:`, `Constraint:`, `Goal:`, `Correction:`, `Project progress:`, `Lesson:`). This includes `/steer` messages and the instruction after a skill command. Compaction summaries, skill bodies, assistant and tool messages, and internal notices are ignored. Newest statements are considered first. Credential-like and unsafe candidates are rejected, and exact duplicates of stored memories are skipped. Conflicting claims are kept with provenance. This high-precision rule-based extractor does not make an additional model call and may miss useful information that was not explicitly labelled.

Learned memories are stored through the native memory limits (`memory.memory_char_limit` / `memory.user_char_limit`). A candidate that does not fit, or whose store is disabled, is skipped and counted in the extraction record. They are available at once through `memd_memory.recall` and in the compact snapshot of the next new session or child lineage. An in-place compaction keeps the current session's snapshot bytes unchanged.

Each compaction has its own extraction record. If the same compaction is retried, a complete record is reused and an incomplete one is run again, and exact duplicates are never written twice. **Known gap:** if a committed compaction's extraction could not finish, for example because the memory daemon was down, it is not retried later and its statements are not learned. They remain in the compaction summary and in the searchable session history. Extraction never blocks compression. Set `extract_on_compaction: false` to turn it off.

The setting takes effect when Hermes builds a prompt for a new session. A session with an already-persisted prompt resumes those exact prompt bytes; existing lineages are not rewritten just because configuration changed.

Both are stored in `~/.hermes/memories/` and are injected into the system prompt as a frozen snapshot at session start. The agent manages its own memory via the `memory` tool — it can add, replace, or remove entries.

:::caution One agent per Hermes home
Don't point two agent processes at the same Hermes home directory. Memory writes are automatic and load back into the system prompt at session start, so two writers sharing one home will compound each other's entries into state neither of them (nor you) authored. Memory is scoped per [profile](../profiles.md) by design — give a second agent its own profile, and if they need shared memory, use an [external memory provider](./memory-providers.md) instead.
:::

:::info
Character limits keep memory focused. Memory does **not** auto-compact: when a
write would exceed the limit, the `memory` tool returns an error instead of
silently dropping entries. The agent then makes room itself — consolidating or
removing entries in the same turn before retrying (see [What Happens When Memory
is Full](#what-happens-when-memory-is-full)). Note that `replace` is also bound
by the limit: swapping an entry for a longer one can still overflow, so the new
content must be shortened (or another entry removed) to fit.
:::

## How Memory Appears in the System Prompt

At the start of every session, memory entries are loaded from disk and rendered into the system prompt as a frozen block:

```
══════════════════════════════════════════════
MEMORY (your personal notes) [67% — 1,474/2,200 chars]
══════════════════════════════════════════════
User's project is a Rust web service at ~/code/myapi using Axum + SQLx
§
This machine runs Ubuntu 22.04, has Docker and Podman installed
§
User prefers concise responses, dislikes verbose explanations
```

The format includes:
- A header showing which store (MEMORY or USER PROFILE)
- Usage percentage and character counts so the agent knows capacity
- Individual entries separated by `§` (section sign) delimiters
- Entries can be multiline

**Frozen snapshot pattern:** The system prompt injection is captured once at session start and never changes mid-session. This is intentional — it preserves the LLM's prefix cache for performance. When the agent adds/removes memory entries during a session, the changes are persisted to disk immediately but won't appear in the system prompt until the next session starts. Tool responses always show the live state.

## Memory Needs Session Boundaries

The whole memory system is built around the moment a session **ends**: `MEMORY.md` and `USER.md` carry the essentials into the next session, and `session_search` fills the gaps once the old context is gone. Inside a single session none of that machinery has a reason to run — everything important is still in the live context, so the agent rarely consults `session_search` and mostly compacts memory entries instead of curating them.

This matters on messaging platforms (Telegram, Discord, etc.), where a chat is deliberately [one continuous session](../sessions.md#session-continuity) that survives restarts, gateway crashes, and machine reboots. Shutting the machine down overnight does **not** end the session — the next message picks it up exactly where it left off. If you never reset, a chat can run for weeks as a single session: convenient, but it grows expensive (compaction runs repeatedly over an ever-longer history) and the learning loop of *forget → recall from memory → search past sessions* almost never gets to fire. Fresh memory entries also stay invisible to the running session because of the frozen snapshot above.

**Practice:** run `/new` at natural boundaries — a finished task, a change of topic, the start of a day. Each boundary is when memory pays off: the agent re-reads the updated `MEMORY.md`/`USER.md` snapshot, starts from a cheap short context, and reaches for `session_search` when it actually needs history. On the CLI this mostly takes care of itself (every invocation is a new session); on gateways the boundary is yours to create.

## Troubleshooting: "I told it to remember, and the next session it forgot"

The most common report looks like this: you tell the agent where something lives (an Obsidian vault, a project directory, a server), it answers "Done, I'll remember that", and a fresh session has no idea what you mean. Work through these in order — the first one explains the large majority of cases.

1. **Check whether the write actually happened.** Memory only persists when the model *calls the `memory` tool*; a sentence like "I've added that to my memory" is just text. Open the file and look for the entry:

   ```bash
   cat ~/.hermes/memories/MEMORY.md
   cat ~/.hermes/memories/USER.md
   ```

   If the fact is not there, the model claimed a save it never made. Small local models (roughly under 30B parameters) and models with weak tool-calling do this often — they produce the confirmation without the tool call. Ask explicitly ("use the `memory` tool to save the vault path `/srv/vault`") and confirm the entry landed in the file. If it keeps happening, the fix is a stronger model for setup, not more instructions; once the entries exist, a smaller model reads them fine because they arrive in the system prompt.

2. **Check the write wasn't staged.** With `write_approval: true`, writes outside the interactive CLI are held for review and never reach the file until approved — run `/memory pending` and `/memory approve all`. See [Controlling memory writes](#controlling-memory-writes-write_approval).

3. **Check you are reading the same memory you wrote.** Memory is per [profile](../profiles.md): `hermes -p work` (or `work chat` / `work gateway start`) reads `~/.hermes/profiles/work/memories/`, not `~/.hermes/memories/`. A CLI session in the default profile and a Telegram bot on another profile do not share notes. `hermes profile list` shows what exists.

4. **Check memory is enabled.** `memory.memory_enabled: false` (or `memory` under `agent.disabled_toolsets`) removes the tool entirely — the model cannot save anything, whatever it says. See [Configuration](#configuration).

5. **Remember the snapshot is frozen at session start.** A fact saved in the current session is visible to the *next* session, not to another session that was already running. Start a new session (`/new`, or a fresh CLI invocation) after the write.

Two things that do **not** make the agent remember: variables in `.env` (those are credentials and settings, not memory) and facts mentioned in passing without asking for them to be saved. For a location the agent needs on every run of a recurring task, a [skill](./skills.md) is often the better home than a memory entry — it loads only when relevant and does not compete for the 2,200-character budget.

## Memory Tool Actions

The agent uses the `memory` tool with these actions:

- **add** — Add a new memory entry
- **replace** — Replace an existing entry with updated content (uses substring matching via `old_text`)
- **remove** — Remove an entry that's no longer relevant (uses substring matching via `old_text`)

There is no `read` action — memory content is automatically injected into the system prompt at session start. The agent sees its memories as part of its conversation context.

### Substring Matching

The `replace` and `remove` actions use short unique substring matching — you don't need the full entry text. The `old_text` parameter just needs to be a unique substring that identifies exactly one entry:

```python
# If memory contains "User prefers dark mode in all editors"
memory(action="replace", target="memory",
       old_text="dark mode",
       content="User prefers light mode in VS Code, dark mode in terminal")
```

If the substring matches multiple entries, an error is returned asking for a more specific match.

`replace` overwrites the **whole matched entry** with `content` — `old_text` only locates the entry, it is not cut out and replaced. The new `content` must be the complete new entry, including every part of the old one you want to keep. (A whole-entry `old_text` equal to the entry itself is matched exactly and wins over substring matches.)

## Two Targets Explained

### `memory` — Agent's Personal Notes

For information the agent needs to remember about the environment, workflows, and lessons learned:

- Environment facts (OS, tools, project structure)
- Project conventions and configuration
- Tool quirks and workarounds discovered
- Completed task diary entries
- Skills and techniques that worked

### `user` — User Profile

For information about the user's identity, preferences, and communication style:

- Name, role, timezone
- Communication preferences (concise vs detailed, format preferences)
- Pet peeves and things to avoid
- Workflow habits
- Technical skill level

## What to Save vs Skip

### Save These (Proactively)

The agent saves automatically — you don't need to ask. It saves when it learns:

- **User preferences:** "I prefer TypeScript over JavaScript" → save to `user`
- **Environment facts:** "This server runs Debian 12 with PostgreSQL 16" → save to `memory`
- **Corrections:** "Don't use `sudo` for Docker commands, user is in docker group" → save to `memory`
- **Conventions:** "Project uses tabs, 120-char line width, Google-style docstrings" → save to `memory`
- **Completed work:** "Migrated database from MySQL to PostgreSQL on 2026-01-15" → save to `memory`
- **Explicit requests:** "Remember that my API key rotation happens monthly" → save to `memory`

### Skip These

- **Trivial/obvious info:** "User asked about Python" — too vague to be useful
- **Easily re-discovered facts:** "Python 3.12 supports f-string nesting" — can web search this
- **Raw data dumps:** Large code blocks, log files, data tables — too big for memory
- **Session-specific ephemera:** Temporary file paths, one-off debugging context
- **Information already in context files:** SOUL.md and AGENTS.md content

## Capacity Management

Memory has strict character limits to keep system prompts bounded:

| Store | Limit | Typical entries |
|-------|-------|----------------|
| memory | 2,200 chars | 8-15 entries |
| user | 1,375 chars | 5-10 entries |

### What Happens When Memory is Full

When you try to add an entry that would exceed the limit, the tool returns an error:

```json
{
  "success": false,
  "error": "Memory at 2,100/2,200 chars. Adding this entry (250 chars) would exceed the limit. Consolidate now: use 'replace' to merge overlapping entries into shorter ones or 'remove' stale or less important entries (see current_entries below), then retry this add — all in this turn.",
  "current_entries": ["..."],
  "usage": "2,100/2,200"
}
```

The agent should then:
1. Read the current entries (shown in the error response)
2. Identify entries that can be removed or consolidated
3. Use `replace` to merge related entries into shorter versions
4. Then `add` the new entry

**Best practice:** When memory is above 80% capacity (visible in the system prompt header), consolidate entries before adding new ones. For example, merge three separate "project uses X" entries into one comprehensive project description entry.

### Practical Examples of Good Memory Entries

**Compact, information-dense entries work best:**

```
# Good: Packs multiple related facts
User runs macOS 14 Sonoma, uses Homebrew, has Docker Desktop and Podman. Shell: zsh with oh-my-zsh. Editor: VS Code with Vim keybindings.

# Good: Specific, actionable convention
Project ~/code/api uses Go 1.22, sqlc for DB queries, chi router. Run tests with 'make test'. CI via GitHub Actions.

# Good: Lesson learned with context
The staging server (10.0.1.50) needs SSH port 2222, not 22. Key is at ~/.ssh/staging_ed25519.

# Bad: Too vague
User has a project.

# Bad: Too verbose
On January 5th, 2026, the user asked me to look at their project which is
located at ~/code/api. I discovered it uses Go version 1.22 and...
```

## Duplicate Prevention

The memory system automatically rejects exact duplicate entries. If you try to add content that already exists, it returns success with a "no duplicate added" message.

## Security Scanning

Memory entries are scanned for injection and exfiltration patterns before being accepted, since they're injected into the system prompt. Content matching threat patterns (prompt injection, credential exfiltration, SSH backdoors) or containing invisible Unicode characters is blocked.

## Session Search

Beyond MEMORY.md and USER.md, the agent can search its past conversations using the `session_search` tool:

- All CLI and messaging sessions are stored in SQLite (`~/.hermes/state.db`) with FTS5 full-text search
- Search queries return actual messages from the DB — no LLM summarization, no truncation
- The agent can find things it discussed weeks ago, even if they're not in its active memory
- The agent can also scroll forward/backward inside any session it finds

```bash
hermes sessions list    # Browse past sessions
```

See [Session Search Tool](../sessions.md#session-search-tool) for the three calling shapes (discovery / scroll / browse) and the response format.

### session_search vs memory

| Feature | Persistent Memory | Session Search |
|---------|------------------|----------------|
| **Capacity** | ~1,300 tokens total | Unlimited (all sessions) |
| **Speed** | Instant (in system prompt) | ~20ms FTS5 query, ~1ms scroll |
| **Cost** | Token cost in every prompt | Free — no LLM calls |
| **Use case** | Key facts always available | Finding specific past conversations |
| **Management** | Manually curated by agent | Automatic — all sessions stored |
| **Token cost** | Fixed per session (~1,300 tokens) | On-demand (searched when needed) |

**Memory** is for critical facts that should always be in context. **Session search** is for "did we discuss X last week?" queries where the agent needs to recall specifics from past conversations.

## Learning Journey (`/journey`)

The learning journey is a timeline view of everything Hermes has learned — saved skills and memory entries plotted over time (oldest at top, newest at bottom), with a playable "constellation" scrubber that replays the build-up. The same graph data drives three surfaces:

- **Classic CLI / standalone** — `hermes journey` (aliases: `hermes learning`, `hermes memory-graph`) renders the timeline in the terminal. Flags: `--play` animates the build-up (`--fps` to tune it), `--width`/`--height` override the render size, `--no-color` disables color, and `--json` dumps the raw graph payload.
- **TUI** — `/journey` (aliases: `/learning`, `/memory-graph`) opens the timeline as an overlay.
- **Desktop app** — `/journey` opens the Star Map / memory-graph panel, an interactive visual of the same nodes.

A skill appears on the timeline as soon as it has a learning signal: it was created in this profile (a `/learn` result or a foreground `skill_manage` create), created by the background review, or used at least once. Bundled skills and hand-written skills that have never been used stay out of the timeline.

Beyond viewing, the journey is also where you **prune and correct** what Hermes has learned:

| Command | What it does |
|---------|--------------|
| `hermes journey list` | List node ids — skill names and `memory:<source>:<index>:<fingerprint>` ids for memory chunks (pass one back exactly as printed). |
| `hermes journey delete <node> [-y]` | Delete a node. Skills are **archived** (restorable), memory chunks are removed. `-y` skips the confirmation. |
| `hermes journey edit <node>` | Open the node's content (a skill's `SKILL.md` or the memory chunk) in `$EDITOR`. |

The same `list` / `delete <id>` / `edit <id>` subcommands work from the in-chat `/journey` command on the CLI, and the desktop panel offers edit/delete on nodes directly.

## Configuration

```yaml
# In ~/.hermes/config.yaml
memory:
  memory_enabled: true
  user_profile_enabled: true
  memory_char_limit: 2200   # ~800 tokens
  user_char_limit: 1375     # ~500 tokens
  write_approval: false     # false = write freely (default) | true = require approval
```

Setting **both** `memory_enabled` and `user_profile_enabled` to `false` turns the
built-in stores off completely: the `memory` tool is dropped from the schema and
its guidance block is dropped from the system prompt, so the model is never told
about a tool it cannot use. An external provider set via `memory.provider`
(Hindsight, Mem0, Honcho, …) is unaffected and keeps its own tools — use this
when you want a third-party memory backend *instead of* the built-in files.
Listing `memory` under `agent.disabled_toolsets` is the heavier switch: it hides
external provider tools too.

With only `memory_enabled: false` (user profile still on), the tool stays —
it backs the profile store — but the system prompt swaps the full memory
guidance for a narrower profile-only block. The tool schema advertises only the
`user` target, and direct or staged writes to disabled `MEMORY.md` are rejected.
The inverse configuration advertises only `memory` and rejects `USER.md` writes.

## Optimized setup with hermes-memd

The `hermes-memd` provider (this fork, `memd/`) stores memory in a local Rust daemon. `memd/optimized/config.yaml`
and `memd/optimized/memd.json` hold the settings that were validated together:

```yaml
memory:
  provider: hermes-memd
  save_mode: background        # only the background review writes
  selective_review: true       # review only when there is something unsaved, and once at session end
  nudge_interval: 5
  review_reconcile: llm        # one model call decides insert / update / enrich / skip / conflict
  review_stop: single          # applies when review_reconcile is heuristic
  compact_initial_context:
    enabled: true              # frozen startup list of durable facts instead of the memory blocks
    single_tool_when_complete: true
    single_tool: memd_memory   # one memory tool, when the list holds every fact
```

`memd.json` adds `"task_prefetch": true`, which attaches memories matching a message to that message.

| Setting | Roll back to |
|---|---|
| `review_reconcile: llm` | `heuristic` (the session then keeps both the `memory` and `memd_memory` tools) |
| `save_mode: background`, `selective_review: true`, `nudge_interval: 5` | `model`, `false`, `10` (original review behaviour) |
| `compact_initial_context.enabled: true` | `false` (memory blocks in the system prompt, as in original Hermes) |
| `memory.provider: hermes-memd` | `''` (original file memory; records stay in the daemon's database) |

How this differs from original Hermes:

- The model is told not to save during ordinary turns; a review saves afterwards. It is an instruction, not a block:
  the model sometimes saves anyway.
- An unattended review **applies** corrections (the earlier text is kept in the record's history). Original Hermes
  stages an unattended `replace` for approval. Set `write_approval: true` to have every write wait for you.
- Past events are not in the system prompt; they are found by prefetch or `memd_memory` recall.
- `single_tool: memd_memory` without `review_reconcile: llm` or background saving drops the `memory` tool that the
  periodic review needs, so no periodic review runs.

## Controlling memory writes (`write_approval`)

By default the agent saves memory freely — including from the background
self-improvement review that runs after a turn. If you'd rather approve saves
first, set `memory.write_approval: true`. It's a simple on/off gate applied to
**both** foreground turns and the background review:

| `write_approval` | Behaviour |
|------------------|-----------|
| `false` (default) | Write freely — the gate is off (the pre-gate behaviour). |
| `true` | Require approval before anything is saved. In the interactive CLI, foreground writes prompt you inline (entries are small enough to read in full). Everywhere else — messaging platforms, scripts, and the background self-improvement review — writes are **staged** for review with `/memory pending`. |

> To turn memory off entirely (not just gate it), set both `memory_enabled: false` and `user_profile_enabled: false`. When both built-in stores are disabled, the built-in `memory` tool is automatically hidden.

Review staged writes from the CLI or any messaging platform:

```
/memory pending             # list staged memory writes (auto ones tagged [auto])
/memory approve <id>        # apply one (or 'all')
/memory reject <id>         # drop one (or 'all')
/memory approval on         # turn the gate on (or 'off') and persist it
```

This is the answer to "the agent saved a wrong assumption about me": set
`write_approval: true`, and every save — especially the unprompted background
ones — waits for your yes/no before it ever enters your profile.

A staged `replace` or `remove` (the background review stages these even with the
gate off) records the full entry it targets, and `/memory pending` shows it.
Approval applies to exactly that entry: if it changed after the write was staged,
the write is refused and stays pending for you to reject. A `replace`/`remove`
staged before this pinning existed has no verifiable target and is refused too:
reject it and recreate the change. `/memory approve` lists the full text of
every entry it overwrote or removed.

## Background review notifications (`display.memory_notifications`)

After a turn, the background self-improvement review may quietly save a memory
or update a skill. This is Hermes' consent-aware learning loop: repeated
corrections and durable workflow lessons become compact memory entries or
procedural skills, while `write_approval` can stage those writes for review
before they affect future sessions. By default it surfaces a short
`💾 Memory updated` line in chat so you know it happened. Control how chatty
that is:

```yaml
display:
  memory_notifications: on    # off | on (default) | verbose
```

| Value | Behaviour |
|-------|-----------|
| `off` | No chat notification. The review still runs and still writes — you just don't see a line for it. |
| `on` (default) | Generic line, e.g. `💾 Memory updated`, `💾 Skill 'foo' patched`. |
| `verbose` | Includes a compact preview of what changed, e.g. `💾 Memory ➕ User prefers terse replies` or a `"old" → "new"` skill diff snippet. |

> This only governs the **gateway** chat notification. The review itself, and
> writes to your memory/skill stores, are unaffected by this setting. Set it
> per-platform via `display.platforms.<platform>.memory_notifications`.

Successful skill batches name each applied operation in both `on` and `verbose`
mode, including supporting-file writes/removals and skill deletion. Staged writes
awaiting approval and rolled-back batches are not reported as completed changes.
Batch summaries use the applied results rather than assuming requested writes ran.

## Running the review on a cheaper model (`auxiliary.background_review`)

The review runs on your **main chat model** by default, replaying the
conversation — which is already warm in the prompt cache, so it's cheap cache
reads. On an expensive main model you can run the review on a cheaper model
instead:

```yaml
auxiliary:
  background_review:
    provider: openrouter
    model: google/gemini-3-flash-preview   # auto (default) = main chat model
```

When you point it at a model **different** from your main one, the review runs
there for substantially lower cost (~3–5× in benchmarks). Because a different
model can't reuse your main model's prompt cache anyway, the fork automatically
replays a compact **digest** of the conversation (recent turns verbatim + a
summary of older ones) rather than the full transcript — minimizing what it
writes to the new cache. Capture holds: in testing, memory capture was
identical and skill capture near-identical to the main-model review.

Leave it at `auto` (or set it to your main model) and nothing changes — the
review keeps running on the main model with the full warm-cache replay.

### Same-model review reasoning

A review using the same model as the parent **always inherits the parent's reasoning effort**. Setting `auxiliary.background_review.reasoning_effort` does not override it, whether the route is `auto` or explicitly selects the parent provider/model.

Reasoning settings, the system prompt, the full conversation snapshot, and tool definitions stay byte-identical to the parent at fork birth so the review can reuse its prompt-cache prefix. Changing only the review's thinking level would break that parity. There is no independent-effort switch for same-model reviews.

To reduce review work without changing the main conversation's effort, adjust `memory.nudge_interval` / `skills.creation_nudge_interval`, disable automatic reviews as described below, or route reviews to a different model. A different-model route uses a digest and does not share the parent's warm prefix; on that route `auxiliary.background_review.reasoning_effort` IS honored (unset = the routed provider's default). A one-time warning is printed when the key is set but the review stays on the main model. These frequency and routing controls do not decouple same-model reasoning.

### Selective review (`memory.selective_review`)

By default the review counter restarts whenever the model itself saves a memory, so a model that saves often
never triggers a review. With `memory.selective_review: true` the counter counts user turns since the last
check whether or not the model saved, and when it is due the review runs only if the messages since the last
check hold a declarative statement about the user, their team or their project (not a question or an
instruction) in a turn where the model made no memory call. Otherwise the review is skipped and costs nothing.
Default `false`.

### When a review stops (`memory.review_stop`)

Applies to selective, memory-only automatic reviews; skill reviews and `/refine` are unaffected.

- `reply` (default): the review keeps going until the model replies without a tool call.
- `batch`: it also stops after an applied batch of two or more writes, which saves the closing reply.
- `single`: it gets one reply, is asked to put every write in it, and stops whatever that reply does. A write that
  fails in that reply is not retried, except when the memory daemon could not be reached.

### How a review reconciles with stored memory (`memory.review_reconcile`)

Needs the `hermes-memd` provider and `selective_review: true`.

- `heuristic` (default): the review writes entries and the store decides from word overlap and embedding distance
  whether each one repeats, corrects or conflicts with a stored entry.
- `llm`: the review is shown the user messages not yet processed and the stored memories retrieved for them, and
  answers once with a list of operations: insert, update, enrich, skip or conflict. `review_stop` is ignored.

With `llm`:

- The review cannot remove a memory. An update or enrichment replaces the text of one memory it was shown, only if
  that memory has not changed in the meantime, and the earlier text stays in the record's history.
- This applies updates without asking, unlike a tool-calling review, whose `replace` is staged for approval. With
  `memory.write_approval: true` every operation is staged (`/memory pending`) and nothing is written.
- A contradiction the conversation does not settle is stored as a second entry starting `Unconfirmed:`.
- A write that does not fit within the memory limit is kept as a pending proposal.
- Messages count as processed only after their operations are persisted. An unusable reply repeats the review,
  within `auxiliary.background_review.max_retries`; the messages are also picked up by the next review.

The model's judgement of what is the same fact can be wrong; only the structure of its answer is checked.

### Disabling automatic reviews (`enabled`)

The review fork can burn a meaningful share of total tokens on busy hosts.
Operators can disable it without zeroing nudge intervals:

```yaml
auxiliary:
  background_review:
    enabled: true              # false = skip automatic post-turn forks
```

With `enabled: false`, automatic post-turn forks do not spawn; manual
`/refine` still works.

### Capping review cost (`max_input_tokens`)

The review loop replays the conversation on every provider request it makes,
so a single review can multiply input tokens across its tool iterations.
`max_input_tokens` caps the SUM of replayed input tokens for one review; the
loop stops before crossing it. `<= 0` means unlimited.

```yaml
auxiliary:
  background_review:
    max_input_tokens: 48000  # <= 0 = unlimited
```

When the key is unset, the budget is derived from the review model's resolved
context window: 75% of the window, capped at 600,000 tokens — so it also binds
on small local models (a 65,536-token model gets 49,152), where a fixed
cloud-scale default would never bite. If the window cannot be resolved, a
conservative 120,000-token fallback applies. Note the key lives under
`auxiliary:`; a top-level `background_review:` block is not read.

Fork usage is persisted in `session_model_usage` with `task='background_review'`
and a completion line is written to `agent.log`
(`Background review complete: thread=bg-review calls=… in=… out=… result=…`).

### Allowing a narrowly scoped extra review tool (`extra_tools`)

Background review can use memory, skill-management, and read-only file tools
by default. If a profile provides another tool that is safe for unattended
review, opt it in by name:

```yaml
auxiliary:
  background_review:
    extra_tools:
      - propose_shared_memory
```

The tool must already be available to the parent agent; this setting only adds
it to the review fork's runtime whitelist. It does not enable arbitrary tools,
and tools not listed here remain denied. Keep the list narrow and prefer tools
that stage a proposal for human review rather than applying external or
destructive changes directly. The default is an empty list.

### Durable background review scheduling

Automatic reviews enter a persistent, profile-local SQLite queue for every
provider: cloud, local, OAuth and API-key runtimes. A new foreground prompt
can preempt a review without discarding its job. Existing review prompts,
native memory validation, routing and usage accounting remain in use.

```yaml
auxiliary:
  background_review:
    scheduling_mode: auto
    max_concurrency: 1
    max_retries: 3
    retry_backoff_s: 5
    retry_backoff_max_s: 300
```

| Value | Behaviour |
|-------|-----------|
| `auto` (default) | Use idle scheduling when the runtime's concurrency capacity is unknown. This currently applies to all providers. |
| `concurrent` | Allow reviews alongside foreground work, within the configured review concurrency limit. |
| `idle` | Wait until foreground work in the owning profile finishes; also check managed-local server idleness. |

The default limit is one review per profile/runtime endpoint, across processes
sharing that profile. At most eight review workers run in one process. Jobs
from one session never execute simultaneously. Separate profile databases do
not share capacity limits, so configure conservatively when sharing a GPU.

The default retry policy permits an initial attempt plus three retries for
interruptions and transient failures, with bounded exponential backoff and
jitter. Configuration/authentication errors and exhausted jobs remain visible
as permanently failed. A successful review that saves nothing is completed.
Rust native memory writes carry atomic operation receipts to prevent replay of
committed writes after a lost response; exact-content deduplication also remains.

Jobs survive restart and resume when an agent opens their profile. Recovery
reconstructs the runtime from that profile's durable provider configuration
and existing credential mechanisms, including OAuth/auth stores, credential
pools, `.env`, external secrets and command credentials. Its profile secret
scope is rebuilt at execution so rotated credentials take effect; a resumed
foreground session's credentials are not substituted. Queue records store
provider identities and model selectors, without access tokens. Settings that
exist only as transient session overrides need a durable profile configuration
to survive process exit. Non-abortable provider requests may continue until their
normal timeout after preemption; the foreground turn does not wait for them.

The queue is `<active profile home>/review_queue.sqlite3`. Structured
`memory_review` events in the logs report queue length, attempts, duration and
available token usage. For diagnostics, inspect `review_jobs` columns `id`,
`session_id`, `status`, `attempts`, `error`, `next_at`, `lease_until` and `usage`
with SQLite. Completed and permanently failed jobs are retained.

Legacy `defer: never` selects concurrent scheduling when `scheduling_mode` is
`auto`; an explicit scheduling mode takes precedence. The old age-out override
is removed so waiting does not bypass foreground priority. Explicit `/refine`
retains immediate attended execution.

## Controlling skill writes (`skills.write_approval`)

Skills use the same on/off gate, but the review UX differs because a
`SKILL.md` is far too large to read in a chat bubble:

```yaml
skills:
  write_approval: false     # false = write freely (default) | true = require approval
```

When `write_approval: true`, skill writes (create / edit / patch / write_file /
delete) always **stage** regardless of origin. You review the one-line gist
inline, but the full diff stays out-of-band:

```
/skills pending             # list staged skill writes + a one-line gist each
/skills diff <id>           # full unified diff (best viewed in CLI or dashboard)
/skills approve <id>        # apply it (or 'all')
/skills reject <id>         # drop it (or 'all')
/skills approval on         # turn the gate on (or 'off') and persist it
```

On a messaging platform, approve a skill from its gist + metadata, or open
`/skills diff` on the CLI / dashboard / the staged file under
`~/.hermes/pending/skills/<id>.json` when you want to read the whole change.
Full details in [Gating agent skill writes](./skills.md#gating-agent-skill-writes-skillswrite_approval).


## External Memory Providers

For deeper, persistent memory that goes beyond MEMORY.md and USER.md, Hermes ships with 7 external memory provider plugins — Honcho, OpenViking, Mem0, Holographic, RetainDB, ByteRover, and Supermemory — and more, such as Hindsight, are available from the [plugin catalog](plugins.md) via `hermes plugins install <name>`.

External providers run **alongside** built-in memory (never replacing it) and add capabilities like knowledge graphs, semantic search, automatic fact extraction, and cross-session user modeling.

```bash
hermes memory setup      # pick a provider and configure it
hermes memory status     # check what's active
```

See the [Memory Providers](./memory-providers.md) guide for full details on each provider, setup instructions, and comparison.
