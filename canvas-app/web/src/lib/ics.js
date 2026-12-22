import { format } from './due.js';

const escape = (t) => String(t ?? '').replace(/\\/g, '\\\\').replace(/;/g, '\;').replace(/,/g, '\\,').replace(/\r\n|\n|\r/g, '\\n');
const utc = (secs) => new Date(secs * 1000).toISOString().replace(/[-:]|\.\d{3}/g, '');
const enc = new TextEncoder();

// Fold at 75 octets (continuations carry a leading space), never splitting a character.
export function fold(line) {
  if (enc.encode(line).length <= 75) return line;
  const out = [];
  let cur = '', size = 0, limit = 75;
  for (const ch of line) {
    const n = enc.encode(ch).length;
    if (size + n > limit) { out.push(cur); cur = ''; size = 0; limit = 74; }
    cur += ch; size += n;
  }
  out.push(cur);
  return out.join('\r\n ');
}

/** An iCalendar file from study blocks ({ item_id, title, start, end } in epoch seconds). Mirrors canvas_brief/ics.py. */
export function buildIcs(blocks, now = new Date()) {
  const stamp = utc(now.getTime() / 1000);
  const lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//canvas-app//study sessions//EN', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH'];
  for (const b of blocks) {
    if (!(b.end > b.start)) continue;
    lines.push('BEGIN:VEVENT', `UID:${b.item_id}-${utc(b.start)}@canvas-app`, `DTSTAMP:${stamp}`, `DTSTART:${utc(b.start)}`, `DTEND:${utc(b.end)}`,
      `SUMMARY:${escape(b.title || 'Study session')}`, 'DESCRIPTION:Suggested study time from Canvas App.', 'TRANSP:OPAQUE', 'END:VEVENT');
  }
  lines.push('END:VCALENDAR');
  return lines.map(fold).join('\r\n') + '\r\n';
}

const unescape = (t) => t.replace(/\\([\;,nN])/g, (_, c) => (/n/i.test(c) ? '\n' : c));

/** Local due string from "20261205", "20261205T235900Z" or a floating "20261205T235900". */
function due(value) {
  const m = /^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z?))?$/.exec(value);
  if (!m) return null;
  const [y, mo, d, h, mi] = m.slice(1, 6).map(Number);
  // shortcut: a TZID is read as this device's zone (Canvas always writes UTC); map zones if another feed needs it.
  const date = m[7] ? new Date(Date.UTC(y, mo - 1, d, h, mi)) : new Date(y, mo - 1, d, h || 0, mi || 0);
  return format(date, m[4] !== undefined);
}

/**
 * The assignments in a Canvas calendar feed, as core references. Class meetings and other
 * events are only counted: they are appointments, not work to hand in.
 */
export function parseCanvasIcs(text) {
  const items = [];
  let events = 0, event = null;
  for (const line of String(text).replace(/\r?\n[ \t]/g, '').split(/\r?\n/)) {
    if (line === 'BEGIN:VEVENT') event = {};
    else if (line === 'END:VEVENT') {
      const id = /^event-(assignment(?:-override)?)-(\d+)/.exec(event?.UID ?? '');
      if (!id) events++;
      else {
        const [, title, course] = /^(.*?)\s*(?:\[([^\]]*)\])?$/s.exec(unescape(event.SUMMARY ?? '').trim());
        const link = /^(https:\/\/[^/]+)\/calendar\?.*course_(\d+)/.exec(event.URL ?? '');
        // Overrides carry their own id, so only a plain assignment has a page we can name.
        const url = link && id[1] === 'assignment' ? `${link[1]}/courses/${link[2]}/assignments/${id[2]}` : event.URL;
        items.push({
          id: `canvas:${id[1]}:${id[2]}`, source: 'canvas', kind: 'assignment', title: title || 'Assignment', course: course || 'Canvas',
          due: due(event.DTSTART ?? ''), url: /^https:\/\//.test(url ?? '') ? url : null, points: null, submitted: false,
        });
      }
      event = null;
    } else if (event) {
      const m = /^([A-Z-]+)(?:;[^:]*)?:(.*)$/s.exec(line);
      if (m) event[m[1]] ??= m[2];
    }
  }
  return { items, events };
}

/**
 * What an import changes. Only what Canvas itself moved since the last import is taken over, so a
 * date or title you changed stays. Work that is finished, that you deleted, or that was already
 * past due when first seen is left alone: the feed does not say what was handed in.
 */
export function planImport(items, tasks, known, now = new Date()) {
  const byRef = new Map(tasks.filter((t) => t.ref_id).map((t) => [t.ref_id, t]));
  const lists = new Map(tasks.filter((t) => known.has(t.ref_id)).map((t) => [known.get(t.ref_id).course, t.list]));
  const today = format(now, false);
  const add = [], change = [];
  for (const item of items) {
    const task = byRef.get(item.id), before = known.get(item.id);
    if (task) {
      const patch = {};
      if (item.due !== before?.due && item.due !== task.due) patch.due = item.due;
      if (item.title !== before?.title && item.title !== task.title) patch.title = item.title;
      if (task.status === 'open' && Object.keys(patch).length) change.push({ ...task, ...patch });
    } else if (!before && item.due && item.due.slice(0, 10) >= today) {
      add.push({ title: item.title, list: lists.get(item.course) ?? item.course, due: item.due, ref_id: item.id });
    }
  }
  return { add, change };
}
