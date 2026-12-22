//! The web app's copy of the core. Same store, change engine and planner as
//! iOS; the browser persists `to_json()` itself, sealed with WebCrypto.
//! Values cross the boundary as JSON strings to keep the wrapper thin.

use std::sync::Arc;

use canvas_core::{Reference, StudyItem, StudyWindow, TaskItem};
use wasm_bindgen::prelude::*;

fn err(e: impl std::fmt::Display) -> JsError {
    JsError::new(&e.to_string())
}

fn json<T: serde::Serialize>(v: &T) -> String {
    serde_json::to_string(v).unwrap_or_else(|_| "null".into())
}

#[wasm_bindgen]
pub struct WebStore(Arc<canvas_core::Store>);

#[wasm_bindgen]
impl WebStore {
    /// `db` is a previous `toJson()` (already decrypted), or undefined for a new store.
    #[wasm_bindgen(constructor)]
    pub fn new(db: Option<String>) -> Result<WebStore, JsError> {
        canvas_core::Store::in_memory(db.as_deref()).map(WebStore).map_err(err)
    }

    #[wasm_bindgen(js_name = toJson)]
    pub fn to_json(&self) -> String {
        self.0.to_json()
    }

    pub fn tasks(&self) -> String {
        json(&self.0.tasks())
    }

    pub fn progress(&self, now_seconds: f64, goal_tasks: u32, goal_minutes: u32) -> String {
        let offset = |at| {
            let date = js_sys::Date::new(&JsValue::from_f64(at as f64 * 1000.0));
            (-date.get_timezone_offset() * 60.0) as i32
        };
        json(&self.0.progress_with_offsets(now_seconds as i64, offset, goal_tasks, goal_minutes))
    }

    pub fn references(&self) -> String {
        json(&self.0.references())
    }

    #[wasm_bindgen(js_name = replaceReferences)]
    pub fn replace_references(&self, source: String, refs: String) -> Result<(), JsError> {
        let refs: Vec<Reference> = serde_json::from_str(&refs).map_err(err)?;
        self.0.replace_references(source, refs).map_err(err)
    }

    #[wasm_bindgen(js_name = applyOps)]
    pub fn apply_ops(&self, ops: String) -> Result<String, JsError> {
        self.0.apply_ops(ops).map(|r| json(&r)).map_err(err)
    }

    #[wasm_bindgen(js_name = createTask)]
    pub fn create_task(&self, title: String, list: String) -> Result<String, JsError> {
        self.0.create_task(title, list).map(|t| json(&t)).map_err(err)
    }

    #[wasm_bindgen(js_name = updateTask)]
    pub fn update_task(&self, task: String) -> Result<(), JsError> {
        let task: TaskItem = serde_json::from_str(&task).map_err(err)?;
        self.0.update_task(task).map_err(err)
    }

    #[wasm_bindgen(js_name = deleteTask)]
    pub fn delete_task(&self, id: String) -> Result<(), JsError> {
        self.0.delete_task(id).map_err(err)
    }

    #[wasm_bindgen(js_name = restoreTask)]
    pub fn restore_task(&self, task: String) -> Result<(), JsError> {
        let task: TaskItem = serde_json::from_str(&task).map_err(err)?;
        self.0.restore_task(task).map_err(err)
    }

    #[wasm_bindgen(js_name = renameList)]
    pub fn rename_list(&self, from: String, to: String) -> Result<u32, JsError> {
        self.0.rename_list(from, to).map_err(err)
    }

    #[wasm_bindgen(js_name = logStudy)]
    pub fn log_study(&self, task_id: String, minutes: u32) -> Result<(), JsError> {
        self.0.log_study(task_id, minutes).map(|_| ()).map_err(err)
    }

    /// JSON Estimate, or undefined for an unknown task.
    pub fn estimate(&self, task_id: String) -> Option<String> {
        self.0.estimate(task_id).map(|e| json(&e))
    }

    #[wasm_bindgen(js_name = exportMarkdown)]
    pub fn export_markdown(&self) -> String {
        self.0.export_markdown()
    }

    pub fn wipe(&self) -> Result<(), JsError> {
        self.0.wipe().map_err(err)
    }
}

/// Earliest-deadline-first study plan. Inputs and output are JSON.
#[wasm_bindgen(js_name = planStudy)]
pub fn plan_study(items: String, windows: String, max_session_minutes: u32, break_minutes: u32) -> Result<String, JsError> {
    let items: Vec<StudyItem> = serde_json::from_str(&items).map_err(err)?;
    let windows: Vec<StudyWindow> = serde_json::from_str(&windows).map_err(err)?;
    Ok(json(&canvas_core::plan_study(items, windows, max_session_minutes, break_minutes)))
}

#[wasm_bindgen(js_name = priorMinutes)]
pub fn prior_minutes(title: String, priority: u8) -> u32 {
    canvas_core::prior_minutes(title, priority)
}
