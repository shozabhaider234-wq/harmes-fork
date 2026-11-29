# Hermes Memory

The words this project uses for what a session remembers and what the model is told about it.

## Language

**Compact memory snapshot**:
A small set of remembered facts for one session, frozen when created. A valid one may be empty.
_Avoid_: memory snapshot (on its own), initial context

**Snapshot unavailable**:
A **Compact memory snapshot** is needed, and no valid one can be used or created. An empty but valid one does not count.
_Avoid_: empty snapshot

**Unavailable notice**:
The text shown to the model in place of a **Compact memory snapshot** while it is a case of **Snapshot unavailable**. It is not itself a snapshot.
_Avoid_: placeholder snapshot, stored placeholder

**Extraction record**:
A note that a run of memory extraction was started for a session, and how it ended. It belongs to that session and is not a memory.
_Avoid_: receipt, extracted memory
