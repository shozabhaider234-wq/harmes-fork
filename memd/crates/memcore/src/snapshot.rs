//! The facts a startup snapshot may list, filtered, ranked and cut off where they are stored.
//! The eligibility and order mirror `_eligible` and `_candidates` in the Python plugin's
//! `initial_context.py`, which a differential test holds them to.
use crate::native::owner;
use crate::sqlite::Result;
use crate::{RetrievalScope, SqliteStore};
use chrono::Utc;
use rusqlite::params;
use serde::Serialize;
use std::collections::HashSet;

const SENSITIVE: [&str; 4] = ["sensitive", "secret", "credential", "token"];

#[derive(Debug, Clone, Serialize)]
pub struct SnapshotFact {
    pub id: String,
    /// The entry on one line, so stored text cannot add its own header or status line.
    pub content: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Snapshot {
    /// The first facts in listing order.
    pub entries: Vec<SnapshotFact>,
    /// How many eligible distinct facts there are, listed or not.
    pub total: usize,
    /// Eligible distinct facts of the retrievable tier: stored and searchable, never listed.
    pub retrievable: usize,
}

struct Row {
    importance: f64,
    updated_at: String,
    fact: SnapshotFact,
}

impl SqliteStore {
    /// Current, durable, non-sensitive facts of `scopes` (earlier scopes first; within one, by
    /// importance then recency), without repeats, at most `limit` of them and about `max_bytes`.
    pub fn snapshot_candidates(&self, scopes: &[RetrievalScope], limit: usize, max_bytes: usize) -> Result<Snapshot> {
        let mut db = self.db()?;
        let tx = db.transaction()?;
        let now = Utc::now().timestamp();
        let (mut entries, mut total, mut retrievable, mut bytes, mut seen) = (Vec::new(), 0, 0, 0, HashSet::new());
        for scope in scopes {
            let owner = owner(scope)?;
            let mut statement = tx.prepare(
                "SELECT id,content,tags,coalesce(json_extract(payload,'$.category'),''),
                    coalesce(json_extract(payload,'$.importance'),0.5),coalesce(json_extract(payload,'$.updated_at'),''),
                    coalesce(json_extract(payload,'$.metadata.tier'),'')
                 FROM memories WHERE namespace=?1 AND access_scope=?2 AND agent_id=?3 AND kind='semantic'
                    AND superseded_by IS NULL AND coalesce(json_extract(payload,'$.metadata.superseded_by'),'')=''
                    AND (expires_at IS NULL OR expires_at>?4)",
            )?;
            let mut rows = statement.query(params![owner[0], owner[1], owner[2], now])?;
            let mut found = Vec::new();
            while let Some(row) = rows.next()? {
                let labels = format!("{} {}", row.get::<_, String>(3)?, row.get::<_, String>(2)?).to_lowercase();
                if SENSITIVE.iter().any(|word| labels.contains(word)) {
                    continue;
                }
                let content = row.get::<_, String>(1)?.split_whitespace().collect::<Vec<_>>().join(" ");
                if row.get::<_, String>(6)? == "retrievable" {
                    if !content.is_empty() && seen.insert(format!("r:{}", content.to_lowercase())) { retrievable += 1; }
                    continue;
                }
                if !content.is_empty() {
                    found.push(Row { importance: row.get(4)?, updated_at: row.get(5)?,
                        fact: SnapshotFact { id: row.get(0)?, content } });
                }
            }
            found.sort_by(|a, b| b.importance.total_cmp(&a.importance)
                .then_with(|| b.updated_at.cmp(&a.updated_at))
                .then_with(|| b.fact.id.cmp(&a.fact.id)));
            for row in found {
                if seen.insert(row.fact.content.to_lowercase()) {
                    total += 1;
                    if entries.len() < limit && bytes < max_bytes {
                        bytes += row.fact.content.len() + row.fact.id.len();
                        entries.push(row.fact);
                    }
                }
            }
        }
        Ok(Snapshot { entries, total, retrievable })
    }
}
