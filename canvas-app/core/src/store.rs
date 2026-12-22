//! Encrypted task store and the change engine that applies model output.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
#[cfg(not(target_arch = "wasm32"))]
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use zeroize::Zeroizing;

use crate::estimate::Estimator;
use crate::model::*;
use crate::{extract_json, vault, CoreError};

#[derive(Serialize, Deserialize, Default, Clone)]
struct ChangeRecord {
    set: Option<ChangeSet>,
    /// Task state before the change set ran (None = did not exist).
    before: Vec<(String, Option<TaskItem>)>,
}

#[derive(Serialize, Deserialize, Clone, Copy)]
struct ArchivedCompletion {
    at: i64,
    school_due: Option<i64>,
}

#[derive(Serialize, Deserialize, Default)]
struct Db {
    version: u32,
    tasks: Vec<TaskItem>,
    messages: Vec<Message>,
    changes: Vec<ChangeRecord>,
    references: Vec<Reference>,
    #[serde(default)]
    sessions: Vec<StudySession>,
    #[serde(default)]
    estimator: Estimator,
    /// Tasks already used as training examples (each counts once).
    #[serde(default)]
    trained: HashSet<String>,
    /// Logged minutes each trained task was last learned at, so later logged time still counts.
    #[serde(default)]
    trained_minutes: HashMap<String, u32>,
    /// Completion facts kept in the vault when a finished task is deleted.
    #[serde(default)]
    archived_completions: BTreeMap<String, ArchivedCompletion>,
}

/// The host's UTC offset in seconds as of its last `progress` call, so undated repeats anchor on the local day.
static LOCAL_OFFSET: std::sync::atomic::AtomicI32 = std::sync::atomic::AtomicI32::new(0);
use std::sync::atomic::Ordering;

/// Host time-zone rules, evaluated at each timestamp rather than at the time of the request.
#[cfg(feature = "ffi")]
#[uniffi::export(callback_interface)]
pub trait ProgressTimeZone: Send + Sync {
    fn offset_seconds(&self, timestamp: i64) -> i32;
}

#[cfg_attr(feature = "ffi", derive(uniffi::Object))]
pub struct Store {
    path: PathBuf,
    key: Zeroizing<Vec<u8>>,
    db: Mutex<Db>,
}

#[cfg(not(target_arch = "wasm32"))]
fn now() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

// SystemTime::now() panics on wasm32-unknown-unknown; ask the browser instead.
#[cfg(target_arch = "wasm32")]
fn now() -> i64 {
    (js_sys::Date::now() / 1000.0) as i64
}

fn new_id(prefix: &str) -> String {
    const ALPHABET: &[u8] = b"0123456789abcdefghijklmnopqrstuvwxyz";
    let bytes = vault::random_bytes(6);
    let tail: String = bytes.iter().map(|b| ALPHABET[(*b as usize) % 36] as char).collect();
    format!("{prefix}{tail}")
}

fn clean(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

const STOPWORDS: &[&str] = &[
    "a", "an", "the", "to", "my", "for", "on", "of", "and", "do", "need", "needs", "i", "me", "about",
    "re", "get", "got", "gotta", "have", "has", "go", "with", "at", "in", "up", "it", "this", "that",
    "some", "also", "really", "just", "finish", "start", "make", "sure",
];

pub(crate) fn tokens(s: &str) -> HashSet<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty() && !STOPWORDS.contains(w))
        .map(|w| if w.len() > 3 { w.trim_end_matches('s').to_string() } else { w.to_string() })
        .collect()
}

/// Similarity used to catch duplicates the model missed: Jaccard, or high
/// containment when one title is a fuller version of the other.
pub fn similarity(a: &str, b: &str) -> f64 {
    let (ta, tb) = (tokens(a), tokens(b));
    if ta.is_empty() || tb.is_empty() {
        return 0.0;
    }
    let inter = ta.intersection(&tb).count() as f64;
    let jaccard = inter / ta.union(&tb).count() as f64;
    let min = ta.len().min(tb.len()) as f64;
    let containment = if min >= 2.0 { inter / min } else { 0.0 };
    jaccard.max(containment * 0.9)
}

const DUPLICATE_THRESHOLD: f64 = 0.72;

impl Db {
    /// The next copy of a finished repeating task, unless it already exists.
    fn next_occurrence(&self, id: &str) -> Option<TaskItem> {
        let t = self.tasks.iter().find(|t| t.id == id)?;
        let anchor = match t.due.as_deref() {
            Some(d) => d.to_string(),
            None => local_day(t.completed_at.unwrap_or_else(now)),
        };
        let rule = t.recurrence.as_deref()?;
        let mut due = advance_due(&anchor, rule)?;
        // A repeat that was missed for a while comes back once, not once per missed day.
        let today = local_day(now());
        while due.get(..10)? < today.as_str() {
            due = advance_due(&due, rule)?;
        }
        if self.tasks.iter().any(|o| o.status == TaskStatus::Open && o.title == t.title && o.due.as_deref() == Some(due.as_str())) {
            return None;
        }
        let ts = now();
        Some(TaskItem {
            id: new_id("t"),
            status: TaskStatus::Open,
            due: Some(due),
            external_ids: vec![],
            mentions: 1,
            created_at: ts,
            updated_at: ts,
            completed_at: None,
            ..t.clone()
        })
    }

    /// Vaults saved before `trained_minutes` existed: count what was already learned so a re-save does not train twice.
    fn migrate(&mut self) {
        for id in self.trained.iter() {
            if !self.trained_minutes.contains_key(id) {
                let logged = self.sessions.iter().filter(|s| &s.task_id == id).map(|s| s.minutes).sum();
                self.trained_minutes.insert(id.clone(), logged);
            }
        }
    }

    fn logged_minutes(&self, task_id: &str) -> u32 {
        self.sessions.iter().filter(|s| s.task_id == task_id).map(|s| s.minutes).sum()
    }

    /// A finished task with logged time becomes one training example.
    fn learn_from(&mut self, task_id: &str) {
        let logged = self.logged_minutes(task_id);
        let Some(t) = self.tasks.iter().find(|t| t.id == task_id && t.status == TaskStatus::Done) else { return };
        let already = self.trained_minutes.get(task_id).copied().unwrap_or(0);
        // Once per task: SGD has no untrain, so a second pass would count the same task twice.
        if logged == 0 || already > 0 {
            return;
        }
        let (title, list, priority) = (t.title.clone(), t.list.clone(), t.priority);
        self.estimator.train(&title, &list, priority, f64::from(logged));
        self.trained.insert(task_id.to_string());
        self.trained_minutes.insert(task_id.to_string(), logged);
    }

    fn task_mut(&mut self, id: &str) -> Option<&mut TaskItem> {
        self.tasks.iter_mut().find(|t| t.id == id)
    }

    /// An open task the model should have referenced instead of adding. Tasks added in the same
    /// reply are skipped (the model listed them as separate), and so are tasks due on another day
    /// ("math homework" due Monday and due Wednesday are two tasks).
    fn find_duplicate(&self, title: &str, ref_id: Option<&str>, due: Option<&str>, same_reply: &HashSet<String>) -> Option<String> {
        let day = |d: &str| d.get(..10).map(str::to_string);
        let open = self.tasks.iter().filter(|t| {
            t.status == TaskStatus::Open
                && !same_reply.contains(&t.id)
                && (due.is_none() || t.due.is_none() || t.due.as_deref().and_then(day) == due.and_then(day))
        });
        if let Some(r) = ref_id {
            if let Some(t) = open.clone().find(|t| t.ref_id.as_deref() == Some(r)) {
                return Some(t.id.clone());
            }
        }
        open.map(|t| (similarity(&t.title, title), t))
            .filter(|(s, _)| *s >= DUPLICATE_THRESHOLD)
            .max_by(|a, b| a.0.total_cmp(&b.0))
            .map(|(_, t)| t.id.clone())
    }
}

#[cfg_attr(feature = "ffi", uniffi::export)]
impl Store {
    /// Open (or create) the vault at `path` with a 32-byte key.
    #[cfg_attr(feature = "ffi", uniffi::constructor)]
    pub fn open(path: String, key: Vec<u8>) -> Result<Arc<Self>, CoreError> {
        let key = Zeroizing::new(key);
        let path = PathBuf::from(path);
        let mut db: Db = match std::fs::read(&path) {
            Ok(bytes) => {
                let plain = Zeroizing::new(vault::open(&key, &bytes)?);
                serde_json::from_slice(&plain).map_err(|e| CoreError::Parse(e.to_string()))?
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Db { version: 1, ..Default::default() },
            Err(e) => return Err(CoreError::Io(e.to_string())),
        };
        db.migrate();
        Ok(Arc::new(Self { path, key, db: Mutex::new(db) }))
    }

    pub fn tasks(&self) -> Vec<TaskItem> {
        self.db.lock().unwrap().tasks.clone()
    }

    pub fn messages(&self) -> Vec<Message> {
        self.db.lock().unwrap().messages.clone()
    }

    pub fn change_sets(&self) -> Vec<ChangeSet> {
        self.db.lock().unwrap().changes.iter().filter_map(|c| c.set.clone()).collect()
    }

    /// The newest `limit` messages, oldest first (keeps the UI's memory flat
    /// however long the history grows).
    pub fn recent_messages(&self, limit: u32) -> Vec<Message> {
        let db = self.db.lock().unwrap();
        let skip = db.messages.len().saturating_sub(limit as usize);
        db.messages[skip..].to_vec()
    }

    /// The newest `limit` change sets.
    pub fn recent_change_sets(&self, limit: u32) -> Vec<ChangeSet> {
        let db = self.db.lock().unwrap();
        let skip = db.changes.len().saturating_sub(limit as usize);
        db.changes[skip..].iter().filter_map(|c| c.set.clone()).collect()
    }

    pub fn references(&self) -> Vec<Reference> {
        self.db.lock().unwrap().references.clone()
    }

    pub fn add_message(
        &self,
        role: Role,
        text: String,
        sent_payload: Option<String>,
        model: Option<String>,
        change_set_id: Option<String>,
    ) -> Result<Message, CoreError> {
        let msg = Message { id: new_id("m"), role, text, created_at: now(), change_set_id, sent_payload, model };
        self.mutate(|db| db.messages.push(msg.clone()))?;
        Ok(msg)
    }

    /// Apply a model's JSON envelope `{"reply": "...", "ops": [...]}`.
    /// Exact duplicates the model missed are merged here, not added twice.
    pub fn apply_ops(&self, ops_json: String) -> Result<ApplyResult, CoreError> {
        let body = extract_json(&ops_json);
        let env: OpsEnvelope = serde_json::from_str(body)
            // Output cut off mid-list: keep every op that arrived whole.
            .or_else(|e| serde_json::from_str(&format!("{body}]}}")).map_err(|_| e))
            .map_err(|e| CoreError::Parse(format!("model output is not valid ops JSON: {e}")))?;
        let mut skipped = 0u32;
        let ops: Vec<Op> = env.ops.into_iter().filter_map(|v| serde_json::from_value(v).map_err(|_| skipped += 1).ok()).collect();
        let ts = now();
        let mut changes = Vec::new();
        let mut before: Vec<(String, Option<TaskItem>)> = Vec::new();
        let mut added: HashSet<String> = HashSet::new();
        let mut db = self.db.lock().unwrap();

        let remember = |db: &Db, before: &mut Vec<(String, Option<TaskItem>)>, id: &str| {
            if !before.iter().any(|(b, _)| b == id) {
                before.push((id.to_string(), db.tasks.iter().find(|t| t.id == id).cloned()));
            }
        };

        for op in ops {
            let exists = |id: &str| db.tasks.iter().any(|t| t.id == id);
            let op = match op {
                // A made-up id with a title is a new task the model mislabelled.
                Op::Update { id, title: Some(title), notes, due, priority, list, ref_id, recurrence } if !exists(&id) => {
                    Op::Add { title, notes, due, priority, list, tags: None, ref_id, recurrence }
                }
                Op::Update { ref id, .. } | Op::Mention { ref id } | Op::Complete { ref id } | Op::Reopen { ref id } | Op::Cancel { ref id }
                    if !exists(id) =>
                {
                    skipped += 1;
                    continue;
                }
                op => op,
            };
            match op {
                Op::Add { title, notes, due, priority, list, tags, ref_id, recurrence } => {
                    let title = clean(&title);
                    if title.is_empty() {
                        skipped += 1;
                        continue;
                    }
                    let due = valid_due(due);
                    // Only links to items the app actually knows; models invent refs like "none" or "lease-2026".
                    let ref_id = ref_id.filter(|r| db.references.iter().any(|x| x.id == *r));
                    if let Some(id) = db.find_duplicate(&title, ref_id.as_deref(), due.as_deref(), &added) {
                        remember(&db, &mut before, &id);
                        let t = db.task_mut(&id).unwrap();
                        t.mentions += 1;
                        t.updated_at = ts;
                        if t.due.is_none() { t.due = due; }
                        if t.ref_id.is_none() { t.ref_id = ref_id; }
                        if t.recurrence.is_none() { t.recurrence = recurrence.as_deref().and_then(normalize_recurrence); }
                        if let Some(p) = priority { t.priority = t.priority.max(p.min(3)); }
                        if let Some(n) = notes.filter(|n| !n.trim().is_empty() && !t.notes.contains(n.trim())) {
                            if !t.notes.is_empty() { t.notes.push('\n'); }
                            t.notes.push_str(n.trim());
                        }
                        changes.push(Change {
                            kind: ChangeKind::Merged,
                            task_id: id.clone(),
                            title: t.title.clone(),
                            detail: format!("mentioned {}×", t.mentions),
                        });
                        continue;
                    }
                    let task = TaskItem {
                        id: new_id("t"),
                        title: title.clone(),
                        notes: notes.unwrap_or_default().trim().to_string(),
                        status: TaskStatus::Open,
                        priority: priority.unwrap_or(0).min(3),
                        due,
                        list: list.map(|l| clean(&l)).filter(|l| !l.is_empty()).unwrap_or_else(|| "Inbox".into()),
                        tags: tags.unwrap_or_default(),
                        ref_id,
                        external_ids: vec![],
                        recurrence: recurrence.as_deref().and_then(normalize_recurrence),
                        mentions: 1,
                        created_at: ts,
                        updated_at: ts,
                        completed_at: None,
                    };
                    before.push((task.id.clone(), None));
                    added.insert(task.id.clone());
                    changes.push(Change { kind: ChangeKind::Added, task_id: task.id.clone(), title, detail: String::new() });
                    db.tasks.push(task);
                }
                Op::Update { id, title, notes, due, priority, list, ref_id, recurrence } => {
                    // "none" clears the date, like repeat; a JSON null can't be told apart from "unchanged".
                    let clear_due = due.as_deref().map(str::trim) == Some("none");
                    let due = valid_due(due);
                    let ref_id = ref_id.filter(|r| db.references.iter().any(|x| x.id == *r));
                    remember(&db, &mut before, &id);
                    let t = db.task_mut(&id).unwrap();
                    let mut what = Vec::new();
                    if let Some(v) = title.map(|v| clean(&v)).filter(|v| !v.is_empty() && *v != t.title) { t.title = v; what.push("title"); }
                    if let Some(v) = notes { t.notes = v.trim().to_string(); what.push("notes"); }
                    if due.is_some() && due != t.due { t.due = due; what.push("due"); }
                    if clear_due && t.due.is_some() { t.due = None; what.push("due"); }
                    if let Some(p) = priority.map(|p| p.min(3)).filter(|p| *p != t.priority) { t.priority = p; what.push("priority"); }
                    if let Some(l) = list.map(|l| clean(&l)).filter(|l| !l.is_empty() && *l != t.list) { t.list = l; what.push("list"); }
                    if ref_id.is_some() && ref_id != t.ref_id { t.ref_id = ref_id; what.push("link"); }
                    if let Some(r) = recurrence {
                        let r = normalize_recurrence(&r);
                        if r != t.recurrence { t.recurrence = r; what.push("repeat"); }
                    }
                    if what.is_empty() { continue; }
                    t.updated_at = ts;
                    changes.push(Change { kind: ChangeKind::Updated, task_id: id, title: t.title.clone(), detail: what.join(", ") });
                }
                Op::Mention { id } => {
                    remember(&db, &mut before, &id);
                    let t = db.task_mut(&id).unwrap();
                    t.mentions += 1;
                    t.updated_at = ts;
                    changes.push(Change { kind: ChangeKind::Merged, task_id: id, title: t.title.clone(), detail: format!("mentioned {}×", t.mentions) });
                }
                Op::Complete { id } => {
                    remember(&db, &mut before, &id);
                    let t = db.task_mut(&id).unwrap();
                    if t.status == TaskStatus::Done { continue; }
                    t.status = TaskStatus::Done;
                    t.completed_at = Some(ts);
                    t.updated_at = ts;
                    changes.push(Change { kind: ChangeKind::Completed, task_id: id.clone(), title: t.title.clone(), detail: String::new() });
                    db.learn_from(&id);
                    if let Some(next) = db.next_occurrence(&id) {
                        before.push((next.id.clone(), None));
                        changes.push(Change {
                            kind: ChangeKind::Added,
                            task_id: next.id.clone(),
                            title: next.title.clone(),
                            detail: format!("repeats {}", next.recurrence.as_deref().unwrap_or_default()),
                        });
                        db.tasks.push(next);
                    }
                }
                Op::Reopen { id } => {
                    remember(&db, &mut before, &id);
                    let t = db.task_mut(&id).unwrap();
                    if t.status == TaskStatus::Open { continue; }
                    t.status = TaskStatus::Open;
                    t.completed_at = None;
                    t.updated_at = ts;
                    changes.push(Change { kind: ChangeKind::Reopened, task_id: id, title: t.title.clone(), detail: String::new() });
                }
                Op::Cancel { id } => {
                    remember(&db, &mut before, &id);
                    let t = db.task_mut(&id).unwrap();
                    if t.status == TaskStatus::Cancelled { continue; }
                    t.status = TaskStatus::Cancelled;
                    t.updated_at = ts;
                    changes.push(Change { kind: ChangeKind::Cancelled, task_id: id, title: t.title.clone(), detail: String::new() });
                }
            }
        }

        let set = ChangeSet { id: new_id("c"), created_at: ts, changes, undone: false };
        db.changes.push(ChangeRecord { set: Some(set.clone()), before });
        self.persist(&db)?;
        Ok(ApplyResult { change_set: set, reply: env.reply.trim().to_string(), skipped })
    }

    /// Revert a change set to the task states captured before it ran.
    // shortcut: restores whole-task snapshots, so manual edits made to the same tasks after the change set are reverted too; track per-field diffs if that bites.
    pub fn undo(&self, change_set_id: String) -> Result<(), CoreError> {
        self.mutate(|db| {
            let Some(idx) = db.changes.iter().position(|c| c.set.as_ref().is_some_and(|s| s.id == change_set_id && !s.undone)) else {
                return;
            };
            let before = db.changes[idx].before.clone();
            for (id, prior) in before.into_iter().rev() {
                db.tasks.retain(|t| t.id != id);
                db.archived_completions.remove(&id);
                if let Some(t) = prior {
                    db.tasks.push(t);
                }
            }
            if let Some(s) = db.changes[idx].set.as_mut() {
                s.undone = true;
            }
        })
    }

    pub fn create_task(&self, title: String, list: String) -> Result<TaskItem, CoreError> {
        let ts = now();
        let task = TaskItem {
            id: new_id("t"),
            title: clean(&title),
            notes: String::new(),
            status: TaskStatus::Open,
            priority: 0,
            due: None,
            list: if clean(&list).is_empty() { "Inbox".into() } else { clean(&list) },
            tags: vec![],
            ref_id: None,
            external_ids: vec![],
            recurrence: None,
            mentions: 1,
            created_at: ts,
            updated_at: ts,
            completed_at: None,
        };
        self.mutate(|db| db.tasks.push(task.clone()))?;
        Ok(task)
    }

    /// Save a task edited in the UI (matched by id).
    pub fn update_task(&self, task: TaskItem) -> Result<(), CoreError> {
        self.mutate(|db| {
            if let Some(t) = db.task_mut(&task.id) {
                let mut task = task;
                // Same cleaning as apply_ops, so UI edits and model edits store the same shapes.
                task.title = match clean(&task.title) {
                    c if c.is_empty() => t.title.clone(),
                    c => c,
                };
                task.list = match clean(&task.list) {
                    c if c.is_empty() => "Inbox".into(),
                    c => c,
                };
                task.due = valid_due(task.due.take());
                task.updated_at = now();
                task.completed_at = match task.status {
                    TaskStatus::Done => task.completed_at.or(Some(now())),
                    _ => None,
                };
                let id = task.id.clone();
                let finished = t.status != TaskStatus::Done && task.status == TaskStatus::Done;
                task.recurrence = task.recurrence.as_deref().and_then(normalize_recurrence);
                *t = task;
                db.learn_from(&id);
                if finished {
                    if let Some(next) = db.next_occurrence(&id) {
                        db.tasks.push(next);
                    }
                }
            }
        })
    }

    /// Move every task in one list to another (merging if it exists).
    pub fn rename_list(&self, from: String, to: String) -> Result<u32, CoreError> {
        let to = clean(&to);
        let mut moved = 0;
        if to.is_empty() || to == from {
            return Ok(0);
        }
        self.mutate(|db| {
            for t in db.tasks.iter_mut().filter(|t| t.list == from) {
                t.list = to.clone();
                t.updated_at = now();
                moved += 1;
            }
        })?;
        Ok(moved)
    }

    /// Record time spent on a task (from the timer or entered by hand).
    pub fn log_study(&self, task_id: String, minutes: u32) -> Result<StudySession, CoreError> {
        let session = StudySession { id: new_id("s"), task_id: task_id.clone(), minutes: minutes.min(24 * 60), at: now() };
        self.mutate(|db| {
            db.sessions.push(session.clone());
            db.learn_from(&task_id); // logged after finishing still teaches the model
        })?;
        Ok(session)
    }

    /// Minutes studied since a unix time, e.g. the start of the week.
    pub fn study_minutes_since(&self, since: i64) -> u32 {
        self.db.lock().unwrap().sessions.iter().filter(|s| s.at >= since).map(|s| s.minutes).sum()
    }

    /// Learned estimate for a task: total, already logged and still to go.
    pub fn estimate(&self, task_id: String) -> Option<Estimate> {
        let db = self.db.lock().unwrap();
        let t = db.tasks.iter().find(|t| t.id == task_id)?;
        let total = db.estimator.predict(&t.title, &t.list, t.priority).round() as u32;
        let logged = db.logged_minutes(&task_id);
        Some(Estimate {
            total_minutes: total,
            logged_minutes: logged,
            // Running over the estimate still leaves a short session to finish.
            remaining_minutes: total.saturating_sub(logged).max(if t.status == TaskStatus::Open { 15 } else { 0 }),
            learned_from: db.estimator.samples,
        })
    }

    /// Remember where a task was pushed (Reminders, Google Tasks, Notion...).
    pub fn set_external_ids(&self, task_id: String, ids: Vec<String>) -> Result<(), CoreError> {
        self.mutate(|db| {
            if let Some(t) = db.task_mut(&task_id) {
                t.external_ids = ids;
            }
        })
    }

    pub fn delete_task(&self, id: String) -> Result<(), CoreError> {
        self.mutate(|db| {
            if let Some(index) = db.tasks.iter().position(|t| t.id == id) {
                let task = db.tasks.remove(index);
                if let Some(completion) = task.completion() {
                    db.archived_completions.insert(id, completion);
                }
            }
        })
    }

    /// Take back a `delete_task`: the task as it was, unless its id is in use again.
    pub fn restore_task(&self, task: TaskItem) -> Result<(), CoreError> {
        self.mutate(|db| {
            if db.task_mut(&task.id).is_none() {
                db.archived_completions.remove(&task.id);
                db.tasks.push(task);
            }
        })
    }

    /// Replace every reference from one source (e.g. "canvas") in one go.
    pub fn replace_references(&self, source: String, refs: Vec<Reference>) -> Result<(), CoreError> {
        self.mutate(|db| {
            db.references.retain(|r| r.source != source);
            db.references.extend(refs);
        })
    }

    /// Compact, line-based context for the model: open tasks, recent
    /// completions and references. Ids are opaque; titles still need redaction.
    pub fn context_for_model(&self, max_tasks: u32, today: String) -> String {
        let db = self.db.lock().unwrap();
        let mut open: Vec<&TaskItem> = db.tasks.iter().filter(|t| t.status == TaskStatus::Open).collect();
        // Dated tasks first, earliest due first, so overdue work survives the max_tasks cut.
        open.sort_by(|a, b| {
            (a.due.is_none(), a.due.as_deref()).cmp(&(b.due.is_none(), b.due.as_deref())).then(b.updated_at.cmp(&a.updated_at))
        });
        let week_ago = now() - 7 * 86_400;
        let done: Vec<&TaskItem> = db
            .tasks
            .iter()
            .filter(|t| t.status == TaskStatus::Done && t.completed_at.unwrap_or(0) > week_ago)
            .take(30)
            .collect();
        let line = |t: &TaskItem| {
            format!(
                "{} | {} | due {} | {} | p{} | {}",
                t.id,
                t.title,
                t.due.as_deref().unwrap_or("-"),
                t.list,
                t.priority,
                t.ref_id.as_deref().unwrap_or("-")
            )
        };
        // Time so far against the learned estimate; omitted until there is something to say.
        let timing = |t: &TaskItem| {
            let logged = db.logged_minutes(&t.id);
            if logged == 0 && db.estimator.samples == 0 {
                return String::new();
            }
            let total = db.estimator.predict(&t.title, &t.list, t.priority).round() as u32;
            format!(" | logged {logged}m of ~{total}m")
        };
        let mut out = format!("TODAY: {today}\n\nOPEN TASKS (id | title | due | list | priority | ref | time):\n");
        for t in open.iter().take(max_tasks as usize) {
            out.push_str(&line(t));
            out.push_str(&timing(t));
            out.push('\n');
        }
        if open.is_empty() {
            out.push_str("(none)\n");
        }
        out.push_str("\nDONE IN LAST 7 DAYS:\n");
        for t in &done {
            out.push_str(&line(t));
            out.push('\n');
        }
        let refs: Vec<&Reference> = db.references.iter().filter(|r| !r.submitted).take(120).collect();
        if !refs.is_empty() {
            out.push_str("\nITEMS FROM CONNECTED APPS (ref | source | kind | course or list | title | due):\n");
            for r in refs {
                out.push_str(&format!(
                    "{} | {} | {} | {} | {} | {}\n",
                    r.id, r.source, r.kind, r.course, r.title, r.due.as_deref().unwrap_or("-")
                ));
            }
        }
        out
    }

    pub fn export_markdown(&self) -> String {
        let db = self.db.lock().unwrap();
        let live = || db.tasks.iter().filter(|t| t.status != TaskStatus::Cancelled);
        let mut lists: Vec<&str> = live().map(|t| t.list.as_str()).collect();
        lists.sort();
        lists.dedup();
        let mut out = String::from("# Canvas App export\n");
        for l in lists {
            out.push_str(&format!("\n## {l}\n\n"));
            for t in live().filter(|t| t.list == l) {
                let mark = if t.status == TaskStatus::Done { "x" } else { " " };
                let due = t.due.as_deref().map(|d| format!(" (due {d})")).unwrap_or_default();
                let bang = match t.priority {
                    0 => "",
                    1 => " !",
                    2 => " !!",
                    _ => " !!!",
                };
                out.push_str(&format!("- [{mark}] {}{due}{bang}\n", t.title));
                for line in t.notes.lines().map(str::trim).filter(|l| !l.is_empty()) {
                    out.push_str(&format!("  {line}\n"));
                }
            }
        }
        out
    }

    pub fn clear_conversation(&self) -> Result<(), CoreError> {
        self.mutate(|db| {
            db.messages.clear();
            db.changes.clear();
        })
    }

    /// Delete every task, message, change and reference.
    pub fn wipe(&self) -> Result<(), CoreError> {
        self.mutate(|db| *db = Db { version: 1, ..Default::default() })
    }
}

/// For hosts that persist the database themselves (the web app seals it with WebCrypto).
impl Store {
    pub fn in_memory(json: Option<&str>) -> Result<Arc<Self>, CoreError> {
        let mut db: Db = match json {
            Some(j) => serde_json::from_str(j).map_err(|e| CoreError::Parse(e.to_string()))?,
            None => Db { version: 1, ..Default::default() },
        };
        db.migrate();
        Ok(Arc::new(Self { path: PathBuf::new(), key: Zeroizing::new(vec![]), db: Mutex::new(db) }))
    }

    /// The whole database as JSON (plaintext: the caller must encrypt it before storing).
    pub fn to_json(&self) -> String {
        serde_json::to_string(&*self.db.lock().unwrap()).unwrap_or_default()
    }
}

#[cfg(feature = "ffi")]
#[uniffi::export]
impl Store {
    pub fn progress(&self, now: i64, time_zone: Box<dyn ProgressTimeZone>, goal_tasks: u32, goal_minutes: u32) -> crate::DailyProgress {
        LOCAL_OFFSET.store(time_zone.offset_seconds(now), Ordering::Relaxed);
        self.progress_with_offsets(now, |at| time_zone.offset_seconds(at), goal_tasks, goal_minutes)
    }
}

impl TaskItem {
    fn completion(&self) -> Option<ArchivedCompletion> {
        if self.status != TaskStatus::Done { return None; }
        Some(ArchivedCompletion {
            at: self.completed_at?,
            school_due: self.ref_id.as_ref().and(self.due.as_deref()).and_then(local_seconds),
        })
    }
}

impl Store {
    pub fn progress_with_offsets(&self, now: i64, offset: impl Fn(i64) -> i32, goal_tasks: u32, goal_minutes: u32) -> crate::DailyProgress {
        let local = |ts: i64| ts.saturating_add(i64::from(offset(ts)));
        let day_of = |ts: i64| local(ts).div_euclid(86_400);
        let today = day_of(now);
        let db = self.db.lock().unwrap();
        let mut days: BTreeMap<i64, crate::progress::Day> = BTreeMap::new();
        let completions = db.tasks.iter().filter_map(TaskItem::completion);
        for ArchivedCompletion { at, school_due } in completions.chain(db.archived_completions.values().copied()) {
            let local_time = local(at);
            let day = days.entry(local_time.div_euclid(86_400)).or_default();
            day.tasks += 1;
            if (4 * 3600..8 * 3600).contains(&local_time.rem_euclid(86_400)) {
                day.early += 1;
            }
            if school_due.is_some_and(|due| local_time <= due - 86_400) {
                day.ahead += 1;
            }
        }
        for s in &db.sessions {
            days.entry(day_of(s.at)).or_default().minutes += s.minutes;
        }
        crate::progress::compute(&days, today, goal_tasks, goal_minutes)
    }

    fn mutate(&self, f: impl FnOnce(&mut Db)) -> Result<(), CoreError> {
        let mut db = self.db.lock().unwrap();
        f(&mut db);
        self.persist(&db)
    }

    fn persist(&self, db: &Db) -> Result<(), CoreError> {
        use std::io::Write;
        if self.path.as_os_str().is_empty() {
            return Ok(()); // in-memory store: the host persists to_json()
        }
        // shortcut: rewrites the whole sealed file per change; fine to ~10 MB of tasks/transcripts, move to an encrypted SQLite page store beyond that.
        let plain = Zeroizing::new(serde_json::to_vec(db).map_err(|e| CoreError::Parse(e.to_string()))?);
        let sealed = vault::seal(&self.key, &plain)?;
        let tmp = self.path.with_extension("tmp");
        let io = |e: std::io::Error| CoreError::Io(e.to_string());
        // The data must be on disk before the rename, or a power cut can leave an empty vault.
        let mut file = std::fs::File::create(&tmp).map_err(io)?;
        file.write_all(&sealed).and_then(|_| file.sync_all()).map_err(io)?;
        drop(file);
        std::fs::rename(&tmp, &self.path).map_err(io)?;
        // Best effort: make the rename itself durable where the platform allows a directory fsync.
        if let Some(dir) = self.path.parent().and_then(|d| std::fs::File::open(d).ok()) {
            let _ = dir.sync_all();
        }
        Ok(())
    }
}

/// Accept the model's and the UI's spellings of a repeat rule.
pub(crate) fn normalize_recurrence(r: &str) -> Option<String> {
    let r = r.trim().to_lowercase().replace(['-', '_'], " ");
    let rule = match r.as_str() {
        "daily" | "every day" | "day" => "daily",
        "weekdays" | "every weekday" | "weekday" => "weekdays",
        "weekly" | "every week" | "week" => "weekly",
        "biweekly" | "every 2 weeks" | "every other week" | "fortnightly" => "biweekly",
        "monthly" | "every month" | "month" => "monthly",
        _ => return None,
    };
    Some(rule.to_string())
}

/// "2026-12-05" or "2026-12-05T14:30" ("2026-12-05 14:30" and seconds are accepted); anything
/// else, including "", is no date.
fn valid_due(due: Option<String>) -> Option<String> {
    let mut d = due?.trim().to_string();
    if d.len() >= 16 && d.as_bytes()[10] == b' ' {
        d.replace_range(10..11, "T");
    }
    let d = if d.len() > 16 && d.as_bytes()[10] == b'T' { d.get(..16).map(str::to_string).unwrap_or(d) } else { d };
    let shape = d.len() == 10 || (d.len() == 16 && d.as_bytes()[10] == b'T' && d.as_bytes()[13] == b':');
    (shape && d.is_char_boundary(10) && local_seconds(&d).is_some()).then_some(d)
}

// Civil-date arithmetic (Howard Hinnant's algorithms), so the core needs no date crate.
/// "2026-12-05" (end of day) or "2026-12-05T14:30" as local seconds since the epoch.
fn local_seconds(due: &str) -> Option<i64> {
    let n = |r: std::ops::Range<usize>| due.get(r).and_then(|x| x.parse::<i64>().ok());
    let day = days_from_civil(n(0..4)?, n(5..7)?, n(8..10)?);
    let (h, m) = if due.len() >= 16 { (n(11..13)?, n(14..16)?) } else { (23, 59) };
    Some(day * 86_400 + h * 3600 + m * 60)
}

pub(crate) fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let doy = (153 * ((m + 9) % 12) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

/// The host's local date at a timestamp.
// shortcut: the offset is the one the host last passed to `progress`; 0 (UTC) until then.
fn local_day(ts: i64) -> String {
    let (y, m, d) = civil_from_days((ts + i64::from(LOCAL_OFFSET.load(Ordering::Relaxed))).div_euclid(86_400));
    format!("{y:04}-{m:02}-{d:02}")
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(m <= 2), m, d)
}

/// Next due string for a repeat rule, keeping any time part ("T09:00").
// shortcut: monthly clamps to the month's last day and keeps the clamped day (Jan 31 → Feb 28 → Mar 28); store the anchor day if that matters.
pub(crate) fn advance_due(due: &str, rule: &str) -> Option<String> {
    let date = due.get(..10)?;
    let rest = &due[10..];
    let mut parts = date.split('-').map(|p| p.parse::<i64>().ok());
    let (y, m, d) = (parts.next()??, parts.next()??, parts.next()??);
    let day = days_from_civil(y, m, d);
    let next = match rule {
        "daily" => day + 1,
        "weekly" => day + 7,
        "biweekly" => day + 14,
        "weekdays" => {
            let mut n = day + 1;
            while matches!((n + 4).rem_euclid(7), 0 | 6) {
                n += 1;
            }
            n
        }
        "monthly" => {
            let (ny, nm) = if m == 12 { (y + 1, 1) } else { (y, m + 1) };
            let last = days_from_civil(if nm == 12 { ny + 1 } else { ny }, if nm == 12 { 1 } else { nm + 1 }, 1) - days_from_civil(ny, nm, 1);
            days_from_civil(ny, nm, d.min(last))
        }
        _ => return None,
    };
    let (ny, nm, nd) = civil_from_days(next);
    Some(format!("{ny:04}-{nm:02}-{nd:02}{rest}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_seconds_parses_due_strings() {
        let day = days_from_civil(2026, 12, 5) * 86_400;
        assert_eq!(local_seconds("2026-12-05T14:30"), Some(day + 14 * 3600 + 30 * 60));
        assert_eq!(local_seconds("2026-12-05"), Some(day + 23 * 3600 + 59 * 60));
        assert_eq!(local_seconds("soon"), None);
    }

    #[test]
    fn progress_counts_completions_today() {
        let store = Store::in_memory(None).unwrap();
        let t = store.create_task("Read".into(), "Inbox".into()).unwrap();
        store.update_task(TaskItem { status: TaskStatus::Done, ..t }).unwrap();
        let p = store.progress_with_offsets(now(), |_| 0, 1, 0);
        assert_eq!((p.streak, p.today_tasks, p.goal_met_today), (1, 1, true));
    }

    #[test]
    fn progress_uses_the_offset_at_each_activity() {
        let store = Store::in_memory(None).unwrap();
        let march_eighth = days_from_civil(2026, 3, 8);
        let midnight_utc = march_eighth * 86_400;
        // Denver at 11:30 PM on March 7 and 12:30 AM on March 8, then after the DST switch.
        let before_midnight = midnight_utc + 6 * 3600 + 1800;
        let after_midnight = before_midnight + 3600;
        let transition = midnight_utc + 9 * 3600;
        let mut task = store.create_task("Finish assignment".into(), "Inbox".into()).unwrap();
        task.status = TaskStatus::Done;
        task.completed_at = Some(before_midnight);
        store.update_task(task.clone()).unwrap();
        store.mutate(|db| db.sessions.push(StudySession { id: "s1".into(), task_id: task.id, minutes: 30, at: after_midnight })).unwrap();

        let offset = |at| if at < transition { -7 * 3600 } else { -6 * 3600 };
        let p = store.progress_with_offsets(transition + 60, offset, 1, 30);
        assert_eq!((p.streak, p.today_tasks, p.today_minutes), (2, 0, 30));
        assert_eq!((p.week[5].day, p.week[5].tasks, p.week[5].minutes), (march_eighth - 1, 1, 0));
        assert!(!p.goal_met_today);
    }

    #[test]
    fn deleting_a_finished_task_keeps_progress_across_reopen_and_wipe() {
        let store = Store::in_memory(None).unwrap();
        let at = days_from_civil(2026, 12, 4) * 86_400 + 6 * 3600;
        let mut task = store.create_task("Finished school task".into(), "Inbox".into()).unwrap();
        task.status = TaskStatus::Done;
        task.completed_at = Some(at);
        task.due = Some("2026-12-05T09:00".into());
        task.ref_id = Some("canvas:test".into());
        store.update_task(task.clone()).unwrap();
        let expected = store.progress_with_offsets(at, |_| 0, 1, 0);
        store.delete_task(task.id.clone()).unwrap();
        store.delete_task(task.id).unwrap();
        let snapshot = store.to_json();
        assert!(!snapshot.contains("Finished school task"));
        let reopened = Store::in_memory(Some(&snapshot)).unwrap();
        assert!(reopened.tasks().is_empty());
        assert_eq!(reopened.progress_with_offsets(at, |_| 0, 1, 0), expected);
        reopened.wipe().unwrap();
        assert_eq!(reopened.progress_with_offsets(at, |_| 0, 1, 0).total_tasks, 0);
    }

    fn temp_store() -> (Arc<Store>, String, Vec<u8>) {
        let dir = std::env::temp_dir().join(new_id("canvas-core-test-"));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("store.cva").to_string_lossy().to_string();
        let key = vault::random_bytes(32);
        (Store::open(path.clone(), key.clone()).unwrap(), path, key)
    }

    #[test]
    fn similarity_catches_rephrasings_only() {
        assert!(similarity("Lab report enzyme kinetics", "finish the enzyme kinetics lab report") >= DUPLICATE_THRESHOLD);
        assert!(similarity("Email professor about extension", "email my professor about the extension") >= DUPLICATE_THRESHOLD);
        assert!(similarity("Buy milk", "Buy printer ink") < DUPLICATE_THRESHOLD);
        assert!(similarity("Problem set 7", "Problem set 8") < DUPLICATE_THRESHOLD);
    }

    #[test]
    fn apply_merges_completes_undoes_and_persists() {
        let (store, path, key) = temp_store();
        let r = store
            .apply_ops(r#"Sure! ```json
            {"reply":"Added 2.","ops":[
              {"op":"add","title":"Lab report enzyme kinetics","due":"2026-12-04T23:59","list":"BIO 201","priority":3},
              {"op":"add","title":"Buy milk","list":"Home"},
              {"op":"complete","id":"t_does_not_exist"}
            ]}```"#.into())
            .unwrap();
        assert_eq!(r.reply, "Added 2.");
        assert_eq!(r.change_set.changes.len(), 2);
        let lab = store.tasks().into_iter().find(|t| t.list == "BIO 201").unwrap();

        // Same task said again in other words merges instead of duplicating.
        let r2 = store
            .apply_ops(format!(
                r#"{{"ops":[{{"op":"add","title":"finish the enzyme kinetics lab report","notes":"needs graphs"}},
                           {{"op":"complete","id":"{}"}}]}}"#,
                store.tasks().iter().find(|t| t.title == "Buy milk").unwrap().id
            ))
            .unwrap();
        assert_eq!(store.tasks().len(), 2);
        assert_eq!(r2.change_set.changes[0].kind, ChangeKind::Merged);
        let lab2 = store.tasks().into_iter().find(|t| t.id == lab.id).unwrap();
        assert_eq!(lab2.mentions, 2);
        assert_eq!(lab2.notes, "needs graphs");
        assert!(store.tasks().iter().any(|t| t.status == TaskStatus::Done));

        store.undo(r2.change_set.id.clone()).unwrap();
        let after: Vec<TaskItem> = store.tasks();
        assert!(after.iter().all(|t| t.status == TaskStatus::Open));
        assert_eq!(after.iter().find(|t| t.id == lab.id).unwrap().mentions, 1);

        store.undo(r.change_set.id.clone()).unwrap();
        assert!(store.tasks().is_empty());

        // Reopen from disk: same data, and the file is ciphertext.
        store.create_task("Call [the] pharmacy".into(), "".into()).unwrap();
        drop(store);
        let raw = std::fs::read(&path).unwrap();
        assert!(!String::from_utf8_lossy(&raw).contains("pharmacy"));
        let again = Store::open(path.clone(), key).unwrap();
        assert_eq!(again.tasks()[0].title, "Call [the] pharmacy");
        assert_eq!(again.tasks()[0].list, "Inbox");
        assert!(Store::open(path, vault::random_bytes(32)).is_err());
    }

    #[test]
    fn recent_messages_are_capped() {
        let (store, _, _) = temp_store();
        for i in 0..5 {
            store.add_message(Role::User, format!("m{i}"), None, None, None).unwrap();
        }
        let recent = store.recent_messages(2);
        assert_eq!(recent.iter().map(|m| m.text.as_str()).collect::<Vec<_>>(), ["m3", "m4"]);
        assert_eq!(store.recent_messages(50).len(), 5);
    }

    #[test]
    fn completing_with_logged_time_trains_the_estimate() {
        let (store, path, key) = temp_store();
        let a = store.create_task("Problem set 3".into(), "CS 161".into()).unwrap();
        let b = store.create_task("Problem set 4".into(), "CS 161".into()).unwrap();
        assert_eq!(store.estimate(b.id.clone()).unwrap().total_minutes, 120);

        store.log_study(a.id.clone(), 200).unwrap();
        store.log_study(a.id.clone(), 40).unwrap();
        assert_eq!(store.estimate(a.id.clone()).unwrap().logged_minutes, 240);
        assert_eq!(store.estimate(b.id.clone()).unwrap().learned_from, 0, "open tasks do not train");

        let mut done = store.tasks().into_iter().find(|t| t.id == a.id).unwrap();
        done.status = TaskStatus::Done;
        store.update_task(done.clone()).unwrap();
        store.update_task(done).unwrap(); // re-saving must not train twice
        let e = store.estimate(b.id.clone()).unwrap();
        assert_eq!(e.learned_from, 1);
        assert!(e.total_minutes > 140, "got {}", e.total_minutes);
        assert_eq!(e.remaining_minutes, e.total_minutes);

        // The model and the sessions survive a reopen.
        drop(store);
        let again = Store::open(path, key).unwrap();
        assert_eq!(again.estimate(b.id).unwrap().learned_from, 1);
        assert_eq!(again.study_minutes_since(0), 240);
    }

    #[test]
    fn advances_repeat_rules() {
        assert_eq!(advance_due("2026-12-31", "daily").unwrap(), "2027-01-01");
        assert_eq!(advance_due("2026-12-04T09:00", "weekdays").unwrap(), "2026-12-07T09:00"); // Fri → Mon
        assert_eq!(advance_due("2026-12-28", "weekly").unwrap(), "2027-01-04");
        assert_eq!(advance_due("2026-01-31", "monthly").unwrap(), "2026-02-28");
        assert_eq!(advance_due("2024-01-31", "monthly").unwrap(), "2024-02-29");
        assert_eq!(advance_due("2026-12-15T23:59", "monthly").unwrap(), "2027-01-15T23:59");
        assert_eq!(advance_due("2026-12-04", "biweekly").unwrap(), "2026-12-18");
        assert!(advance_due("2026-12-04", "hourly").is_none());
        assert_eq!(normalize_recurrence("Every week").as_deref(), Some("weekly"));
        assert!(normalize_recurrence("never").is_none());
    }

    #[test]
    fn completing_a_repeating_task_schedules_the_next_one() {
        let (store, _, _) = temp_store();
        store
            .apply_ops(r#"{"ops":[{"op":"add","title":"Water plants","due":"2126-12-04","repeat":"every week","list":"Home"}]}"#.into())
            .unwrap();
        let first = store.tasks()[0].clone();
        assert_eq!(first.recurrence.as_deref(), Some("weekly"));

        let r = store.apply_ops(format!(r#"{{"ops":[{{"op":"complete","id":"{}"}}]}}"#, first.id)).unwrap();
        let open: Vec<TaskItem> = store.tasks().into_iter().filter(|t| t.status == TaskStatus::Open).collect();
        assert_eq!(open.len(), 1);
        assert_eq!(open[0].due.as_deref(), Some("2126-12-11"));
        assert_eq!(r.change_set.changes[1].detail, "repeats weekly");

        // Undo removes the new copy and reopens the original.
        store.undo(r.change_set.id).unwrap();
        assert_eq!(store.tasks().len(), 1);
        assert_eq!(store.tasks()[0].status, TaskStatus::Open);

        // Completing from the UI also repeats, once.
        let mut t = store.tasks()[0].clone();
        t.status = TaskStatus::Done;
        store.update_task(t.clone()).unwrap();
        store.update_task(t).unwrap();
        assert_eq!(store.tasks().iter().filter(|t| t.status == TaskStatus::Open).count(), 1);
    }

    #[test]
    fn renames_and_merges_lists() {
        let (store, _, _) = temp_store();
        store.create_task("Read ch. 3".into(), "Inbox".into()).unwrap();
        store.create_task("Lab".into(), "BIO 201".into()).unwrap();
        assert_eq!(store.rename_list("Inbox".into(), " BIO 201 ".into()).unwrap(), 1);
        assert!(store.tasks().iter().all(|t| t.list == "BIO 201"));
        assert_eq!(store.rename_list("BIO 201".into(), "".into()).unwrap(), 0);
    }

    #[test]
    fn keeps_every_item_from_a_long_list() {
        let (store, _, _) = temp_store();
        store.create_task("Math homework".into(), "Home".into()).unwrap();
        // Shapes real free models returned: same title on two days, "" and "none" for missing
        // fields, priority as text, a made-up ref, an alias op, one bad op, and a cut-off end.
        let r = store
            .apply_ops(r#"{"reply":"Got it.","ops":[
              {"op":"add","title":"Do math homework","due":"2026-12-07","priority":"3","ref":"none"},
              {"op":"add","title":"Do math homework","due":"2026-12-09","priority":2.0,"ref":"lease-agreement-2026"},
              {"op":"create","title":"Renew passport","due":"","repeat":"none"},
              {"op":"add","title":"Dentist","due":"2026-12-08 15:00:00"},
              {"op":"add"},
              {"op":"update","id":"t_made_up","title":"Text Sam about group project"},
              {"op":"complete","id":"t_also_made_up"},
              {"op":"add","title":"Return library bo"#.into())
            .unwrap();
        let tasks = store.tasks();
        let titles: Vec<&str> = tasks.iter().map(|t| t.title.as_str()).collect();
        // The first math item is the undated one already on the list; the second is another day.
        assert_eq!(r.change_set.changes.iter().filter(|c| c.kind == ChangeKind::Added).count(), 4, "{titles:?}");
        assert_eq!(r.change_set.changes.iter().filter(|c| c.kind == ChangeKind::Merged).count(), 1);
        assert_eq!(r.skipped, 2);
        let mut math: Vec<_> = tasks.iter().filter(|t| t.title.to_lowercase().contains("math")).filter_map(|t| t.due.clone()).collect();
        math.sort();
        assert_eq!(math, ["2026-12-07", "2026-12-09"]);
        let passport = tasks.iter().find(|t| t.title == "Renew passport").unwrap();
        assert_eq!((passport.due.clone(), passport.recurrence.clone()), (None, None));
        assert_eq!(tasks.iter().find(|t| t.title == "Dentist").unwrap().due.as_deref(), Some("2026-12-08T15:00"));
        assert!(tasks.iter().all(|t| t.ref_id.is_none()));
        assert_eq!(tasks.iter().find(|t| t.title == "Math homework").unwrap().priority, 3);
        // An undated mention of an existing task still merges.
        let r2 = store.apply_ops(r#"{"ops":[{"op":"add","title":"math homework"}]}"#.into()).unwrap();
        assert_eq!(r2.change_set.changes[0].kind, ChangeKind::Merged);
    }

    #[test]
    fn due_none_clears_the_date() {
        let store = Store::in_memory(None).unwrap();
        store.apply_ops(r#"{"ops":[{"op":"add","title":"Lab report","due":"2026-12-11"}]}"#.into()).unwrap();
        let id = store.tasks()[0].id.clone();
        let r = store.apply_ops(format!(r#"{{"ops":[{{"op":"update","id":"{id}","due":"none"}}]}}"#)).unwrap();
        assert_eq!(r.change_set.changes.len(), 1);
        assert_eq!(store.tasks()[0].due, None);
    }

    #[test]
    fn tolerates_non_ascii_due_strings_from_the_model() {
        let store = Store::in_memory(None).unwrap();
        let r = store.apply_ops(r#"{"ops":[{"op":"add","title":"Office hours","due":"2026-12-05T9:30–10:00"}]}"#.into()).unwrap();
        assert_eq!(r.change_set.changes.len(), 1);
        assert_eq!(store.tasks()[0].due, None);
    }

    #[test]
    fn overdue_tasks_survive_a_long_open_list() {
        let (store, _, _) = temp_store();
        let old = store.create_task("Old overdue reading".into(), "ECON 102".into()).unwrap();
        store
            .mutate(|db| {
                let t = db.task_mut(&old.id).unwrap();
                t.due = Some("2026-11-01".into());
                t.updated_at = 1;
            })
            .unwrap();
        for i in 0..60 {
            store.create_task(format!("Filler errand {i}"), "Home".into()).unwrap();
        }
        let ctx = store.context_for_model(50, "2026-12-04".into());
        assert!(ctx.contains(&old.id), "earliest-due task missing from context");
    }

    #[test]
    fn repeating_task_without_due_repeats_from_completion() {
        let (store, _, _) = temp_store();
        store
            .apply_ops(r#"{"ops":[{"op":"add","title":"Water plants","repeat":"weekly","list":"Home"}]}"#.into())
            .unwrap();
        let first = store.tasks()[0].clone();
        assert_eq!(first.due, None);
        store.apply_ops(format!(r#"{{"ops":[{{"op":"complete","id":"{}"}}]}}"#, first.id)).unwrap();
        let open: Vec<TaskItem> = store.tasks().into_iter().filter(|t| t.status == TaskStatus::Open).collect();
        assert_eq!(open.len(), 1);
        assert_eq!(open[0].recurrence.as_deref(), Some("weekly"));
        assert!(open[0].due.is_some());
    }

    #[test]
    fn undated_repeat_anchors_on_the_local_day() {
        let store = Store::in_memory(None).unwrap();
        let t = store.create_task("Water plants".into(), "Home".into()).unwrap();
        // 2126-12-06 04:00 UTC is still Dec 5 at UTC-8. (Past dates would be moved up to today.)
        let at = 4_952_203_200;
        LOCAL_OFFSET.store(-8 * 3600, Ordering::Relaxed);
        let anchor = {
            let mut db = store.db.lock().unwrap();
            let task = db.task_mut(&t.id).unwrap();
            task.recurrence = Some("daily".into());
            task.status = TaskStatus::Done;
            task.completed_at = Some(at);
            db.next_occurrence(&t.id).unwrap().due
        };
        LOCAL_OFFSET.store(0, Ordering::Relaxed);
        assert_eq!(anchor.as_deref(), Some("2126-12-06"));
    }

    #[test]
    fn a_long_missed_repeat_comes_back_once_and_not_in_the_past() {
        let store = Store::in_memory(None).unwrap();
        let mut t = store.create_task("Stretch".into(), "Health".into()).unwrap();
        t.due = Some("2026-01-02T07:00".into());
        t.recurrence = Some("daily".into());
        t.status = TaskStatus::Done;
        store.update_task(t).unwrap();
        let open: Vec<TaskItem> = store.tasks().into_iter().filter(|t| t.status == TaskStatus::Open).collect();
        assert_eq!(open.len(), 1);
        let due = open[0].due.clone().unwrap();
        // A day of slack: another test moves the shared UTC offset.
        assert!(due[..10] >= local_day(now() - 86_400)[..], "{due}");
        assert!(due.ends_with("T07:00"));
    }

    #[test]
    fn a_deleted_task_can_be_restored_with_its_completion() {
        let store = Store::in_memory(None).unwrap();
        let t = store.create_task("Essay".into(), "ENG 1".into()).unwrap();
        store.update_task(TaskItem { status: TaskStatus::Done, ..t.clone() }).unwrap();
        let done = store.tasks()[0].clone();
        store.delete_task(t.id.clone()).unwrap();
        store.restore_task(done.clone()).unwrap();
        store.restore_task(done.clone()).unwrap();
        assert_eq!(store.tasks(), vec![done]);
        assert_eq!(store.progress_with_offsets(now(), |_| 0, 3, 0).total_tasks, 1);
    }

    #[test]
    fn legacy_trained_task_does_not_retrain_on_resave() {
        let store = Store::in_memory(None).unwrap();
        let a = store.create_task("Problem set 3".into(), "CS 161".into()).unwrap();
        store.log_study(a.id.clone(), 60).unwrap();
        let done = TaskItem { status: TaskStatus::Done, ..a.clone() };
        store.update_task(done.clone()).unwrap();
        // Simulate a pre-migration vault: trained set filled, trained_minutes missing.
        let mut v: serde_json::Value = serde_json::from_str(&store.to_json()).unwrap();
        v.as_object_mut().unwrap().remove("trained_minutes");
        let legacy = Store::in_memory(Some(&v.to_string())).unwrap();
        legacy.update_task(done).unwrap();
        assert_eq!(legacy.estimate(a.id.clone()).unwrap().learned_from, 1);
    }

    #[test]
    fn a_finished_task_trains_the_estimator_once() {
        let store = Store::in_memory(None).unwrap();
        let a = store.create_task("Problem set 3".into(), "CS 161".into()).unwrap();
        store.log_study(a.id.clone(), 60).unwrap();
        store.update_task(TaskItem { status: TaskStatus::Done, ..a.clone() }).unwrap();
        assert_eq!(store.estimate(a.id.clone()).unwrap().learned_from, 1);
        store.log_study(a.id.clone(), 90).unwrap();
        assert_eq!(store.estimate(a.id.clone()).unwrap().learned_from, 1);
    }

    #[test]
    fn update_task_cleans_fields_and_ignores_unknown_ids() {
        let store = Store::in_memory(None).unwrap();
        let t = store.create_task("Read".into(), "BIO 201".into()).unwrap();
        store.update_task(TaskItem { list: "  ".into(), due: Some("2026-12-05 14:30".into()), ..t.clone() }).unwrap();
        let got = store.tasks()[0].clone();
        assert_eq!((got.list.as_str(), got.due.as_deref()), ("Inbox", Some("2026-12-05T14:30")));
        store.update_task(TaskItem { id: "t_missing".into(), ..t }).unwrap();
        assert_eq!(store.tasks().len(), 1);
    }

    #[test]
    fn markdown_export_skips_cancelled_only_lists_and_keeps_priority_and_notes() {
        let store = Store::in_memory(None).unwrap();
        let c = store.create_task("Old idea".into(), "Someday".into()).unwrap();
        store.update_task(TaskItem { status: TaskStatus::Cancelled, ..c }).unwrap();
        let t = store.create_task("Lab report".into(), "BIO 201".into()).unwrap();
        store.update_task(TaskItem { priority: 3, notes: "Graphs first\nthen discussion".into(), ..t }).unwrap();
        let md = store.export_markdown();
        assert!(!md.contains("Someday"), "{md}");
        assert!(md.contains("- [ ] Lab report !!!") && md.contains("  Graphs first\n  then discussion"), "{md}");
    }

    #[test]
    fn context_shows_logged_time_against_the_estimate() {
        let store = Store::in_memory(None).unwrap();
        let t = store.create_task("Lab 6 write-up".into(), "BIO 201".into()).unwrap();
        store.log_study(t.id.clone(), 30).unwrap();
        let ctx = store.context_for_model(50, "2026-12-04".into());
        assert!(ctx.contains("| logged 30m of ~"), "{ctx}");
    }

    #[test]
    fn rejects_garbage() {
        let (store, _, _) = temp_store();
        assert!(store.apply_ops("no json here".into()).is_err());
    }

    #[test]
    fn context_lists_open_tasks_and_refs() {
        let (store, _, _) = temp_store();
        store.create_task("Read ch. 12".into(), "ECON 102".into()).unwrap();
        store
            .replace_references(
                "canvas".into(),
                vec![Reference {
                    id: "canvas:assignment:9".into(),
                    source: "canvas".into(),
                    kind: "assignment".into(),
                    title: "Problem Set 7".into(),
                    course: "CS 161".into(),
                    due: Some("2026-12-05T09:00".into()),
                    url: None,
                    points: Some(10.0),
                    submitted: false,
                }],
            )
            .unwrap();
        let ctx = store.context_for_model(50, "2026-12-04".into());
        assert!(ctx.contains("Read ch. 12") && ctx.contains("canvas:assignment:9 | canvas | assignment | CS 161 | Problem Set 7"));
    }
}
