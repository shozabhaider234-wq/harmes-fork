//! Move a memory database to another embedding model without ever mixing vectors of two models.
//!
//! The source is held under an exclusive lock for the whole run, so a daemon using it makes this
//! fail instead of losing writes. A complete new database is built beside it; only then is the
//! caller's pointer file switched and the source retired, so a process that still has the old
//! location cannot open it and write where nothing reads.
use crate::sqlite::{invalid, register_vec, Result};
use crate::{sqlite::vector_blob, EmbeddingBackend};
use rusqlite::{params, Connection, OpenFlags};
use std::path::{Path, PathBuf};
use std::time::Duration;

/// Prefixed to a retired database's model identity, which no backend ever reports.
const RETIRED: &str = "retired:";

fn sibling(path: &Path, suffix: &str) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(suffix);
    name.into()
}

fn rebuild(copy: &Path, provider: &dyn EmbeddingBackend) -> Result<usize> {
    let mut db = Connection::open(copy)?;
    let dimension = provider.dim();
    let tx = db.transaction()?;
    tx.execute_batch(&format!(
        "DROP TABLE memory_vectors;
         CREATE VIRTUAL TABLE memory_vectors USING vec0(embedding float[{dimension}] distance_metric=cosine);"
    ))?;
    tx.execute("UPDATE embedding_space SET model_id=?1,dimension=?2", params![provider.model_id(), dimension])?;
    let mut written = 0;
    {
        let mut rows = tx.prepare("SELECT rowid,content FROM memories ORDER BY rowid")?;
        let mut insert = tx.prepare("INSERT INTO memory_vectors(rowid,embedding) VALUES(?1,?2)")?;
        let mut rows = rows.query([])?;
        while let Some(row) = rows.next()? {
            let content: String = row.get(1)?;
            let embedding = provider.embed_passage(&content)?;
            if embedding.model_id() != provider.model_id() || embedding.dim() != dimension {
                return Err(invalid("embedding model or dimension mismatch"));
            }
            insert.execute(params![row.get::<_, i64>(0)?, vector_blob(&embedding)])?;
            written += 1;
        }
    }
    let stored: usize = tx.query_row("SELECT COUNT(*) FROM memory_vectors", [], |row| row.get(0))?;
    if stored != written {
        return Err(invalid("the new database does not hold one vector per record"));
    }
    tx.commit()?;
    let check: String = db.query_row("PRAGMA integrity_check", [], |row| row.get(0))?;
    if check != "ok" {
        return Err(invalid("the new database failed its integrity check"));
    }
    Ok(written)
}

/// Write `target` as `source` re-embedded by `provider` and return the number of records.
/// `pointer` is `(path, contents)` of the file that says which database is current.
pub fn reembed(
    source: &Path, target: &Path, provider: &dyn EmbeddingBackend, pointer: Option<(&Path, &str)>,
) -> Result<usize> {
    register_vec();
    if target.exists() {
        return Err(invalid("the target database already exists"));
    }
    let held = Connection::open_with_flags(source, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    held.busy_timeout(Duration::from_millis(200))?;
    held.execute_batch("PRAGMA locking_mode=EXCLUSIVE; BEGIN EXCLUSIVE; COMMIT;")
        .map_err(|error| invalid(&format!("the database is in use; stop its memd process ({error})")))?;
    let model: String = held.query_row("SELECT model_id FROM embedding_space", [], |row| row.get(0))?;
    let version: u32 = held.query_row("PRAGMA user_version", [], |row| row.get(0))?;
    if model.starts_with(RETIRED) || version != 3 {
        return Err(invalid("the source is retired or not a current memory database"));
    }
    let partial = sibling(target, ".partial");
    if partial.exists() {
        std::fs::remove_file(&partial)?;
    }
    held.execute("VACUUM INTO ?1", [partial.to_string_lossy().as_ref()])?;
    let written = rebuild(&partial, provider).inspect_err(|_| {
        let _ = std::fs::remove_file(&partial);
    })?;
    std::fs::rename(&partial, target)?;
    if let Some((path, contents)) = pointer {
        let staged = sibling(path, ".partial");
        std::fs::write(&staged, contents)?;
        std::fs::File::options().write(true).open(&staged)?.sync_all()?;
        std::fs::rename(&staged, path)?;
    }
    held.execute("UPDATE embedding_space SET model_id=?1||model_id", [RETIRED])?;
    Ok(written)
}
