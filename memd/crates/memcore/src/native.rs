//! Native curated-memory edits, applied whole inside one transaction so a save never ships the
//! inventory to the client and back, and the paged listing of that inventory.
use crate::sqlite::{invalid, vector_blob, Result};
use crate::{Embedding, EmbeddingBackend, MemoryKind, MemoryRecord, RetrievalScope, SqliteStore};
use rusqlite::{params, Connection, OptionalExtension, TransactionBehavior};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::HashMap;

/// Hermes renders entries joined by "\n§\n" and counts those characters against the limit.
const DELIMITER_CHARS: usize = 3;
const SCOPE_FILTER: &str = "namespace=?1 AND access_scope=?2 AND agent_id=?3";
/// Indexed as written here; the timestamp stays in the payload, so no schema version changes.
pub(crate) const UPDATED: &str = "julianday(json_extract(payload,'$.updated_at'))";

/// `old_text` selects one entry (whole-entry match first, then substring); `matched_entry` pins
/// the exact entry a staged write was reviewed against.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "action", rename_all = "snake_case")]
pub enum NativeOp {
    /// A complete new record. Content already present is not added again.
    Add { record: Map<String, Value> },
    /// `record` holds only the fields to set on the selected entry; `metadata` is merged.
    Replace {
        #[serde(default)]
        old_text: String,
        matched_entry: Option<String>,
        record: Map<String, Value>,
    },
    Remove {
        #[serde(default)]
        old_text: String,
        matched_entry: Option<String>,
    },
    Clear,
}

impl NativeOp {
    fn new_content(&self) -> Result<Option<&str>> {
        match self {
            Self::Add { record } | Self::Replace { record, .. } => record
                .get("content")
                .and_then(Value::as_str)
                .filter(|content| !content.trim().is_empty())
                .map(Some)
                .ok_or_else(|| invalid("record.content must be a non-empty string")),
            _ => Ok(None),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct NativeEdit {
    pub ops: Vec<NativeOp>,
    /// Which entries `limit` and the returned count cover: standing facts or past events, each
    /// with its own capacity. A replace or remove looks among these first, then among the others.
    #[serde(default)]
    pub kind: MemoryKind,
    /// Character budget for the joined entries of `kind`.
    pub limit: Option<usize>,
    /// The same for the other kind, which only matters when an edit reaches into it.
    #[serde(default)]
    pub other_limit: Option<usize>,
    /// A batch is held to the budget as a whole and may not remove every entry.
    #[serde(default)]
    pub batch: bool,
    /// Write nothing: report, for each add, the most similar stored entry of the same kind.
    #[serde(default)]
    pub dry_run: bool,
    /// A committed record carrying this review receipt means the edit has already been applied.
    pub operation_id: Option<String>,
    /// Character budget for ALL semantic entries of the owner, standing and retrievable together.
    /// `limit` then covers the standing tier alone. Absent: retrievable entries are not counted at all.
    #[serde(default)]
    pub total_limit: Option<usize>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum NativeStatus {
    Committed,
    Unchanged,
    Replayed,
    /// Nothing was written: an entry did not match, or the budget or emptying rule refused it.
    Rejected,
    /// A dry run: nothing was written; `near` says what each add is closest to.
    Checked,
}

/// The stored entry nearest to a new one.
#[derive(Debug, Clone, Serialize)]
pub struct Near {
    pub id: String,
    pub content: String,
    pub distance: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct NativeOutcome {
    pub status: NativeStatus,
    /// Distinct entries and their joined length after the edit (before it, when nothing changed).
    pub count: usize,
    pub chars: usize,
    /// Semantic entries held outside the standing tier, and the joined length of every semantic entry.
    #[serde(default)]
    pub retrievable: usize,
    #[serde(default)]
    pub total_chars: usize,
    /// Per operation: the entry a replace or remove selected, and the record it left behind.
    pub previous: Vec<Option<String>>,
    pub ids: Vec<Option<String>>,
    /// Per operation, for a dry run: the nearest stored entry of an add's kind.
    pub near: Vec<Option<Near>>,
}

/// One distinct entry of one kind.
#[derive(Default)]
struct Slot {
    kind: MemoryKind,
    /// False for a semantic entry of the retrievable tier: stored and searched, never listed at startup
    /// and not counted against the standing budget.
    standing: bool,
    content: String,
    stored: Option<String>,
    ids: Vec<String>,
    fresh: Option<Map<String, Value>>,
    changes: Vec<Map<String, Value>>,
}

const RETRIEVABLE: &str = "retrievable";

fn is_standing(metadata: Option<&Value>) -> bool {
    metadata.and_then(|m| m.get("tier")).and_then(Value::as_str) != Some(RETRIEVABLE)
}

/// Entries and joined length of the entries of `kind` that count against its `limit`: for the semantic
/// kind that is the standing tier.
fn measure(slots: &[Slot], kind: MemoryKind) -> (usize, usize) {
    let (count, text) = slots.iter().filter(|slot| slot.kind == kind && slot.standing)
        .fold((0, 0), |(count, text), slot| (count + 1, text + slot.content.chars().count()));
    (count, text + usize::saturating_sub(count, 1) * DELIMITER_CHARS)
}

/// Every semantic entry, standing or retrievable.
fn measure_total(slots: &[Slot]) -> (usize, usize) {
    let (count, text) = slots.iter().filter(|slot| slot.kind == MemoryKind::Semantic)
        .fold((0, 0), |(count, text), slot| (count + 1, text + slot.content.chars().count()));
    (count, text + usize::saturating_sub(count, 1) * DELIMITER_CHARS)
}

fn kind_of(stored: &str) -> MemoryKind {
    if stored == "episodic" { MemoryKind::Episodic } else { MemoryKind::Semantic }
}

pub(crate) fn owner(scope: &RetrievalScope) -> Result<[&str; 3]> {
    if scope.namespace.trim().is_empty() || scope.access_scope.trim().is_empty()
        || scope.session_id.is_some() || scope.kind.is_some() || scope.tag.is_some() {
        return Err(invalid("inventory requires an ownership scope without search filters"));
    }
    Ok([&scope.namespace, &scope.access_scope, scope.agent_id.as_deref().unwrap_or("")])
}

fn entries(db: &Connection, owner: [&str; 3]) -> Result<Vec<Slot>> {
    let mut statement = db.prepare(&format!("SELECT id,content,kind,coalesce(json_extract(payload,'$.metadata.tier'),'') FROM memories WHERE {SCOPE_FILTER} ORDER BY rowid"))?;
    let rows = statement.query_map(params![owner[0], owner[1], owner[2]], |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?, row.get::<_, String>(3)?))
    })?;
    let mut slots: Vec<Slot> = Vec::new();
    let mut seen: HashMap<(bool, String), usize> = HashMap::new();
    for row in rows {
        let (id, content, kind, tier) = row?;
        let kind = kind_of(&kind);
        let standing = tier != RETRIEVABLE;
        let index = *seen.entry((kind == MemoryKind::Episodic, content.clone())).or_insert_with(|| {
            slots.push(Slot { kind, standing, stored: Some(content.clone()), content, ..Slot::default() });
            slots.len() - 1
        });
        slots[index].ids.push(id);
    }
    Ok(slots)
}

/// The entry selected among those of `kind`; the other kind is searched only when none matches.
fn locate(slots: &[Slot], old_text: &str, matched: Option<&str>, kind: MemoryKind) -> Option<usize> {
    for wanted in [true, false] {
        let among = || slots.iter().enumerate().filter(move |(_, slot)| (slot.kind == kind) == wanted);
        let whole = matched.unwrap_or(old_text);
        if let Some((index, _)) = among().find(|(_, slot)| slot.content == whole) {
            return Some(index);
        }
        if matched.is_some() || old_text.is_empty() {
            continue;
        }
        let mut found = among().filter(|(_, slot)| slot.content.contains(old_text));
        if let Some((index, first)) = found.next() {
            return found.all(|(_, slot)| slot.content == first.content).then_some(index);
        }
    }
    None
}

fn overlay(record: &mut Map<String, Value>, changes: &Map<String, Value>) {
    for (key, value) in changes {
        match (record.get_mut(key), value) {
            (Some(Value::Object(old)), Value::Object(new)) if key == "metadata" => old.extend(new.clone()),
            _ => {
                record.insert(key.clone(), value.clone());
            }
        }
    }
}

fn scoped_record(fields: Map<String, Value>, content: &str, scope: &RetrievalScope) -> Result<MemoryRecord> {
    let mut record: MemoryRecord = serde_json::from_value(Value::Object(fields))?;
    // Refreshes the derived search text, which a caller never supplies.
    record.entry.set_content(content.to_owned());
    record.validate()?;
    if record.namespace != scope.namespace || record.access_scope != scope.access_scope
        || record.agent_id != scope.agent_id {
        return Err(invalid("batch record outside ownership scope or duplicate ID"));
    }
    Ok(record)
}

/// The stored, current entry of `kind` closest in meaning to `embedding`.
fn nearest(db: &Connection, owner: [&str; 3], kind: MemoryKind, embedding: &Embedding) -> Result<Option<Near>> {
    let kind_name = if kind == MemoryKind::Episodic { "episodic" } else { "semantic" };
    Ok(db.query_row(
        "WITH candidates AS MATERIALIZED (SELECT rowid,distance FROM memory_vectors WHERE embedding MATCH ?1 AND k=1
            AND rowid IN (SELECT m.rowid FROM memories m WHERE m.namespace=?2 AND m.access_scope=?3 AND m.agent_id=?4
                AND m.kind=?5 AND m.superseded_by IS NULL) ORDER BY distance)
         SELECT m.id,m.content,c.distance FROM candidates c JOIN memories m ON m.rowid=c.rowid ORDER BY c.distance LIMIT 1",
        params![vector_blob(embedding), owner[0], owner[1], owner[2], kind_name],
        |row| Ok(Near { id: row.get(0)?, content: row.get(1)?, distance: row.get(2)? }),
    ).optional()?)
}

impl SqliteStore {
    /// Records after `after` (a cursor from the previous page, 0 to start), at most about
    /// `max_bytes` of stored JSON. The second value is the cursor of the next page, if any.
    /// With `since` (Unix seconds) only records updated later are read, through an index.
    pub fn inventory_page(
        &self, scope: &RetrievalScope, after: i64, since: Option<f64>, max_bytes: usize,
    ) -> Result<(Vec<MemoryRecord>, Option<i64>)> {
        let owner = owner(scope)?;
        let db = self.db()?;
        let (source, newer) = match since {
            Some(_) => ("memories INDEXED BY memories_updated", format!("AND {UPDATED}>julianday(?5,'unixepoch')")),
            None => ("memories", "AND ?5 IS NULL".to_owned()),
        };
        let mut statement = db.prepare(&format!(
            "SELECT rowid,payload FROM {source} WHERE {SCOPE_FILTER} AND rowid>?4 {newer} ORDER BY rowid"))?;
        let mut rows = statement.query(params![owner[0], owner[1], owner[2], after, since])?;
        let (mut page, mut bytes, mut last) = (Vec::new(), 0, after);
        while let Some(row) = rows.next()? {
            let payload: String = row.get(1)?;
            if !page.is_empty() && bytes + payload.len() > max_bytes {
                return Ok((page, Some(last)));
            }
            bytes += payload.len();
            last = row.get(0)?;
            page.push(serde_json::from_str(&payload)?);
        }
        Ok((page, None))
    }

    /// Apply every operation or none. Writers are serialized by the transaction, so concurrent
    /// edits of one inventory all succeed unless their own operation no longer applies.
    pub fn edit_native(
        &self, scope: &RetrievalScope, edit: &NativeEdit, provider: &dyn EmbeddingBackend,
    ) -> Result<NativeOutcome> {
        let owner = owner(scope)?;
        // Embeddings are prepared outside the lock.
        let mut embeddings: HashMap<&str, Embedding> = HashMap::new();
        for op in &edit.ops {
            if let Some(content) = op.new_content()? {
                let embedding = provider.embed_passage(content)?;
                self.check_embedding(&embedding)?;
                embeddings.insert(content, embedding);
            }
        }
        let mut db = self.db()?;
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let mut slots = entries(&tx, owner)?;
        let before = measure(&slots, edit.kind);
        let mut previous = vec![None; edit.ops.len()];
        let mut ids = vec![None; edit.ops.len()];
        let (total_count, total_chars) = measure_total(&slots);
        let retrievable = total_count - slots.iter().filter(|s| s.kind == MemoryKind::Semantic && s.standing).count();
        let outcome = |status, (count, chars), previous, ids| NativeOutcome {
            status, count, chars, retrievable, total_chars, previous, ids, near: Vec::new() };
        if edit.dry_run {
            let mut near = Vec::with_capacity(edit.ops.len());
            for op in &edit.ops {
                near.push(match op {
                    NativeOp::Add { record } => {
                        let kind = kind_of(record.get("kind").and_then(Value::as_str).unwrap_or_default());
                        let content = op.new_content()?.unwrap_or_default();
                        match embeddings.get(content) {
                            Some(embedding) => nearest(&tx, owner, kind, embedding)?,
                            None => None,
                        }
                    }
                    _ => None,
                });
            }
            let mut checked = outcome(NativeStatus::Checked, before, previous, ids);
            checked.near = near;
            return Ok(checked);
        }
        if let Some(operation) = &edit.operation_id {
            let applied: bool = tx.query_row(&format!(
                "SELECT EXISTS(SELECT 1 FROM memories WHERE {SCOPE_FILTER}
                    AND json_extract(payload,'$.metadata.review_operation_id')=?4)"),
                params![owner[0], owner[1], owner[2], operation], |row| row.get(0))?;
            if applied {
                for (index, op) in edit.ops.iter().enumerate() {
                    if let NativeOp::Add { .. } = op {
                        let content = op.new_content()?;
                        ids[index] = slots.iter().find(|s| Some(s.content.as_str()) == content)
                            .and_then(|s| s.ids.first().cloned());
                    }
                }
                return Ok(outcome(NativeStatus::Replayed, before, previous, ids));
            }
        }
        let mut removed = Vec::new();
        let index_of = |kind: MemoryKind| usize::from(kind == MemoryKind::Episodic);
        let mut touched = [false; 2];
        let mut touched_total = false;
        touched[index_of(edit.kind)] = edit.batch;
        for (index, op) in edit.ops.iter().enumerate() {
            match op {
                NativeOp::Add { record } => {
                    let content = op.new_content()?.unwrap_or_default();
                    let kind = kind_of(record.get("kind").and_then(Value::as_str).unwrap_or_default());
                    if let Some(slot) = slots.iter().find(|slot| slot.kind == kind && slot.content == content) {
                        ids[index] = slot.ids.first().cloned();
                        continue;
                    }
                    ids[index] = record.get("id").and_then(Value::as_str).map(str::to_owned);
                    let standing = is_standing(record.get("metadata"));
                    slots.push(Slot { kind, standing, content: content.to_owned(), fresh: Some(record.clone()), ..Slot::default() });
                    if standing || kind == MemoryKind::Episodic { touched[index_of(kind)] = true; }
                    touched_total = true;
                }
                NativeOp::Replace { old_text, matched_entry, record } => {
                    let Some(found) = locate(&slots, old_text, matched_entry.as_deref(), edit.kind) else {
                        return Ok(outcome(NativeStatus::Rejected, before, previous, ids));
                    };
                    let slot = &mut slots[found];
                    if let Some(metadata) = record.get("metadata") {
                        if metadata.get("tier").is_some() { slot.standing = is_standing(Some(metadata)); }
                    }
                    touched[index_of(slots[found].kind)] = true;
                    touched_total = true;
                    let slot = &mut slots[found];
                    let content = op.new_content()?.unwrap_or_default().to_owned();
                    previous[index] = Some(std::mem::replace(&mut slot.content, content));
                    match &mut slot.fresh {
                        Some(fresh) => overlay(fresh, record),
                        None => slot.changes.push(record.clone()),
                    }
                    ids[index] = slot.ids.first().cloned().or_else(|| {
                        slot.fresh.as_ref()?.get("id")?.as_str().map(str::to_owned)
                    });
                }
                NativeOp::Remove { old_text, matched_entry } => {
                    let Some(found) = locate(&slots, old_text, matched_entry.as_deref(), edit.kind) else {
                        return Ok(outcome(NativeStatus::Rejected, before, previous, ids));
                    };
                    let slot = slots.remove(found);
                    previous[index] = Some(slot.content);
                    removed.extend(slot.ids);
                }
                NativeOp::Clear => removed.extend(slots.drain(..).flat_map(|slot| slot.ids)),
            }
        }
        let after = measure(&slots, edit.kind);
        let after_total = measure_total(&slots);
        let standing_after = slots.iter().filter(|s| s.kind == MemoryKind::Semantic && s.standing).count();
        let over = [MemoryKind::Semantic, MemoryKind::Episodic].into_iter().any(|kind| {
            let limit = if kind == edit.kind { edit.limit } else { edit.other_limit };
            touched[index_of(kind)] && limit.is_some_and(|limit| measure(&slots, kind).1 > limit)
        });
        // The total cap refuses growth, not repair: an edit that does not add characters (a same-size or shorter replace, a removal) must still
        // work on a store that is already over the cap (a lowered limit, an imported database), or its owner could never shrink it.
        let over_total = touched_total && edit.total_limit.is_some_and(|limit| after_total.1 > limit && after_total.1 > total_chars);
        if over || over_total || (edit.batch && before.0 > 0 && after.0 == 0) {
            return Ok(outcome(NativeStatus::Rejected, before, previous, ids));
        }
        let mut writes = Vec::new();
        for slot in slots {
            if let Some(fresh) = slot.fresh {
                let record = scoped_record(fresh, &slot.content, scope)?;
                if tx.query_row("SELECT EXISTS(SELECT 1 FROM memories WHERE id=?1)", [&record.entry.id],
                    |row| row.get::<_, bool>(0))? {
                    return Err(invalid("batch ID already exists outside inventory"));
                }
                writes.push(record);
            } else if slot.stored.as_deref() != Some(slot.content.as_str()) || !slot.changes.is_empty() {
                let mut copies = slot.ids.into_iter();
                let id = copies.next().ok_or_else(|| invalid("entry has no stored record"))?;
                removed.extend(copies);
                let payload: Option<String> = tx.query_row("SELECT payload FROM memories WHERE id=?1", [&id],
                    |row| row.get(0)).optional()?;
                let mut fields: Map<String, Value> =
                    serde_json::from_str(&payload.ok_or_else(|| invalid("entry has no stored record"))?)?;
                for changes in &slot.changes {
                    overlay(&mut fields, changes);
                }
                fields.insert("id".into(), Value::String(id));
                writes.push(scoped_record(fields, &slot.content, scope)?);
            }
        }
        if writes.is_empty() && removed.is_empty() {
            return Ok(outcome(NativeStatus::Unchanged, before, previous, ids));
        }
        for id in &removed {
            Self::delete_in_transaction(&tx, id)?;
        }
        // Vacate dedup keys first, so two entries may exchange text within one batch.
        for record in &writes {
            Self::vacate_in_transaction(&tx, &record.entry.id)?;
        }
        for record in &writes {
            let content = record.entry.content();
            let embedding = embeddings.get(content).ok_or_else(|| invalid("entry has no embedding"))?;
            let normalized = content.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase();
            if self.save_in_transaction(&tx, record, embedding, false, &normalized)? != record.entry.id {
                return Err(invalid("batch contains duplicate normalized content"));
            }
        }
        for record in &writes {
            Self::validate_supersession(&tx, record)?;
        }
        tx.commit()?;
        let mut committed = outcome(NativeStatus::Committed, after, previous, ids);
        committed.total_chars = after_total.1;
        committed.retrievable = after_total.0 - standing_after;
        Ok(committed)
    }
}
