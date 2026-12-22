// App state over the Rust core (compiled to WebAssembly). Every change goes
// back to the encrypted vault; changes made during a write share the next one.
import init, { WebStore, planStudy, priorMinutes } from '../core/canvas_core_wasm.js';
import * as vault from './vault.js';
import { format } from './due.js';
import { parseCanvasIcs, planImport } from './ics.js';

// School work only, as on iOS: a course-code list ("BIO 201") or a task linked to an LMS item.
const isSchool = (t) => /^[A-Z]{2,5}\s?\d{2,4}/.test(t.list) || /^(canvas|classroom|moodle):/.test(t.ref_id ?? '');
const goalsKey = 'canvas.dailyGoals';
export const focusGoals = [0, 15, 30, 45, 60, 90, 120];

function dailyGoals(value) {
  const tasks = Number(value?.tasks);
  const minutes = Number(value?.minutes);
  return {
    tasks: Number.isInteger(tasks) && tasks >= 1 && tasks <= 12 ? tasks : 3,
    minutes: focusGoals.includes(minutes) ? minutes : 30,
  };
}

/** Same task, field by field (arrays compare as text), so unchanged rows keep their object and do not render again. */
const same = (a, b) => Object.keys(b).every((k) => a[k] === b[k] || (typeof b[k] === 'object' && String(a[k]) === String(b[k])));

class App {
  tasks = $state.raw([]);
  refs = $state.raw(new Map()); // Canvas items by id, for their links
  now = $state.raw(new Date()); // moves once a minute, so work turns overdue while you watch
  dialog = $state.raw(null); // {title, text, value, action, danger, done}
  ready = $state(false);
  error = $state(null);
  progress = $state(null);
  goals = $state(dailyGoals());
  toast = $state.raw(null); // {text, undo}
  #store;
  #saving = null; // the write in progress
  #dirty = false;
  #persist;
  kept = $state(true); // false when the browser may clear our storage on its own
  #sync = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('canvas-vault');
  #toastTimer;

  async open() {
    try {
      await init();
      const json = await vault.load();
      this.#store = new WebStore(json ?? undefined);
      try { this.goals = dailyGoals(JSON.parse(localStorage.getItem(goalsKey))); } catch { /* use defaults */ }
      if (!json && new URLSearchParams(location.search).has('demo')) this.#seed();
      // Another tab saved: reload its data so our next save doesn't overwrite it.
      if (this.#sync) this.#sync.onmessage = (e) => (e.data === 'wiped' ? location.reload() : this.#reload());
      this.#refresh();
      this.#readRefs();
      this.ready = true;
      setInterval(() => this.tick(), 60000);
    } catch (e) {
      this.error = `Couldn't open your encrypted data: ${e.message ?? e}`;
    }
  }

  /** Inbox, then every list with open work. */
  lists = $derived.by(() => {
    const names = new Set(this.tasks.filter((t) => t.status === 'open').map((t) => t.list));
    names.delete('Inbox');
    return ['Inbox', ...[...names].sort((a, b) => a.localeCompare(b))];
  });

  /** Re-read the clock: once a minute, and when the window comes back. */
  tick() {
    this.now = new Date();
    this.refreshProgress();
  }

  /** Ask in the app's own dialog. Resolves to the text typed, true for a plain yes, or null. */
  ask(options) {
    return new Promise((done) => { this.dialog = { ...options, done }; });
  }

  add(title, list, due, priority = 0) {
    const task = JSON.parse(this.#store.createTask(title, list));
    if (due || priority) this.#store.updateTask(JSON.stringify({ ...task, ...(due && { due }), priority }));
    this.#commit();
    return task.id;
  }

  update(task) {
    this.#store.updateTask(JSON.stringify(task));
    this.#commit();
  }

  toggle(task) {
    const before = new Set(this.tasks.map((t) => t.id));
    this.update({ ...task, status: task.status === 'done' ? 'open' : 'done' });
    if (task.status !== 'open') return;
    // Completing a repeating task makes core add the next occurrence; undo removes it too.
    const spawned = this.tasks.filter((t) => !before.has(t.id)).map((t) => t.id);
    this.notify('Completed', () => {
      spawned.forEach((id) => this.#store.deleteTask(id));
      const cur = this.tasks.find((t) => t.id === task.id); // current copy, so edits made meanwhile survive
      if (cur) this.update({ ...cur, status: 'open' });
      else this.#commit();
    });
  }

  notify(text, undo) {
    clearTimeout(this.#toastTimer);
    this.toast = { text, undo };
    this.#toastTimer = setTimeout(() => (this.toast = null), 8000);
  }

  remove(task) {
    this.#store.deleteTask(task.id);
    this.#commit();
    this.notify('Deleted', () => {
      this.#store.restoreTask(JSON.stringify(task));
      this.#commit();
    });
  }

  /** Bring in a Canvas calendar feed file. Importing a newer one updates what changed. */
  importCanvas(text) {
    const { items, events } = parseCanvasIcs(text);
    if (!items.length) {
      return events ? 'That calendar has no Canvas assignments in it.' : 'That is not a Canvas calendar file. It should end in .ics.';
    }
    const { add, change } = planImport(items, this.tasks, this.refs);
    for (const t of add) {
      const task = JSON.parse(this.#store.createTask(t.title, t.list));
      this.#store.updateTask(JSON.stringify({ ...task, due: t.due, ref_id: t.ref_id }));
    }
    for (const t of change) this.#store.updateTask(JSON.stringify(t));
    // Items that left the feed stay known, or a deleted one would come back.
    this.#store.replaceReferences('canvas', JSON.stringify([...new Map([...this.refs, ...items.map((i) => [i.id, i])]).values()]));
    this.#readRefs();
    this.#commit();
    const parts = [add.length && `${add.length} added`, change.length && `${change.length} updated`].filter(Boolean);
    return parts.length ? `Canvas: ${parts.join(', ')}.` : 'Canvas: nothing new.';
  }

  renameList(from, to) {
    this.#store.renameList(from, to);
    this.#commit();
  }

  logStudy(id, minutes) {
    this.#store.logStudy(id, minutes);
    this.#commit();
  }

  refreshProgress() {
    if (this.#store) {
      this.progress = JSON.parse(this.#store.progress(Math.floor(Date.now() / 1000), this.goals.tasks, this.goals.minutes));
    }
  }

  setGoals(goals) {
    this.goals = dailyGoals(goals);
    this.refreshProgress();
    try {
      localStorage.setItem(goalsKey, JSON.stringify(this.goals));
    } catch {
      this.error = 'Couldn’t save your daily goals in this browser.';
    }
  }

  /** {total_minutes, logged_minutes, remaining_minutes, learned_from} */
  estimate(id) {
    const e = this.#store.estimate(id);
    return e ? JSON.parse(e) : null;
  }

  /** Earliest-deadline-first plan for school work over evenings (4–9 PM) of the next `days` days. */
  plan(days = 7, sessionMinutes = 50, breakMinutes = 10) {
    const now = this.now / 1000;
    const items = this.tasks
      .filter((t) => t.status === 'open' && t.due && isSchool(t))
      .map((t) => {
        const due = new Date(t.due.length > 10 ? t.due : `${t.due}T23:59`).getTime() / 1000;
        const e = this.estimate(t.id);
        return { id: t.id, title: t.title, list: t.list, due, priority: t.priority,
                 minutes: e?.remaining_minutes ?? priorMinutes(t.title, t.priority) };
      })
      .filter((i) => i.due > now && i.due < now + 14 * 86400 && i.minutes > 0);
    const windows = [];
    for (let d = 0; d < days; d++) {
      const day = new Date(this.now);
      day.setDate(day.getDate() + d);
      const start = new Date(day.getFullYear(), day.getMonth(), day.getDate(), 16).getTime() / 1000;
      const end = start + 5 * 3600;
      if (end > now) windows.push({ start: Math.max(start, Math.ceil(now / 900) * 900), end });
    }
    return JSON.parse(planStudy(JSON.stringify(items), JSON.stringify(windows), sessionMinutes, breakMinutes));
  }

  exportMarkdown() {
    return this.#store.exportMarkdown();
  }

  backup() {
    return this.#store.toJson();
  }

  /** Replace everything with a backup. Throws, changing nothing, if the file is not one. */
  async restore(json) {
    if (!Array.isArray(JSON.parse(json)?.tasks)) throw new Error('no tasks in it');
    this.#store = new WebStore(json);
    this.#readRefs();
    this.#commit();
    await this.#saving;
  }

  async eraseEverything() {
    this.#store.wipe();
    await this.#saving;
    await vault.wipe();
    this.#sync?.postMessage('wiped'); // other tabs must not write their old data back
    try { localStorage.removeItem(goalsKey); } catch { /* storage unavailable */ }
    location.reload();
  }

  #refresh() {
    const old = new Map(this.tasks.map((t) => [t.id, t]));
    this.tasks = JSON.parse(this.#store.tasks()).map((t) => {
      const before = old.get(t.id);
      return before && same(before, t) ? before : t;
    });
    this.refreshProgress();
  }

  #readRefs() {
    this.refs = new Map(JSON.parse(this.#store.references()).map((r) => [r.id, r]));
  }

  async #reload() {
    try {
      await this.#saving;
      const json = await vault.load();
      if (!json) return;
      this.#store = new WebStore(json);
      this.#refresh();
      this.#readRefs();
    } catch (e) {
      this.error = `Changed in another tab. Reload this page. (${e.message ?? e})`;
    }
  }

  #commit() {
    this.#refresh();
    this.#dirty = true;
    this.#saving ??= this.#write().finally(() => (this.#saving = null));
  }

  /** One write at a time, always of the newest state, so an older one can never land last. */
  async #write() {
    try {
      while (this.#dirty) {
        this.#dirty = false;
        await vault.save(this.#store.toJson());
      }
      this.error = null;
      this.#sync?.postMessage(1);
      this.#persist ??= navigator.storage?.persist?.().then((kept) => (this.kept = kept)); // once there is something to keep
    } catch (e) {
      this.#dirty = false;
      this.error = `Not saved: ${e.message ?? e}. Your change is only in this tab. Save a backup in Settings before you close it.`;
    }
  }

  // Synthetic sample data for screenshots (?demo on first run). None of it is real.
  #seed() {
    const day = (n, h) => {
      const d = new Date();
      d.setDate(d.getDate() + n);
      if (h !== undefined) d.setHours(h, 0, 0, 0);
      return format(d, h !== undefined);
    };
    const ops = [
      { op: 'add', title: 'Finish enzyme kinetics lab report', due: `${day(0)}T23:59`, priority: 3, list: 'BIO 201' },
      { op: 'add', title: 'Email Professor Alvarez about extension', due: day(0, 17), priority: 2, list: 'ECON 102' },
      { op: 'add', title: 'Finish recursion problem set', due: day(1, 9), priority: 2, list: 'CS 161', notes: '2 of 5 done' },
      { op: 'add', title: 'Read chapter 12 before section', due: day(2, 14), list: 'ECON 102' },
      { op: 'add', title: 'Call Mom about Christmas flights', list: 'People' },
      { op: 'add', title: 'Return library books', due: day(3), list: 'Errands' },
      { op: 'add', title: 'Go to the gym', due: day(1, 7), list: 'Health', repeat: 'weekdays' },
      { op: 'add', title: 'Pick up prescription', list: 'Health' },
    ];
    this.#store.applyOps(JSON.stringify({ reply: 'Sample data', ops }));
    const rx = JSON.parse(this.#store.tasks()).find((t) => t.title === 'Pick up prescription');
    if (rx) this.#store.updateTask(JSON.stringify({ ...rx, status: 'done' }));
    this.#commit();
  }
}

export const app = new App();
