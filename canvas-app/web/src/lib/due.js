// Due dates are local ISO strings, as in the Rust core: "2026-12-05" or "2026-12-05T23:59".

const pad = (n) => String(n).padStart(2, '0');

export const hasTime = (s) => (s?.length ?? 0) >= 16;

export function parse(s) {
  if (!s) return null;
  const [y, m, d] = s.slice(0, 10).split('-').map(Number);
  if (!y || !m || !d) return null;
  const [h, mi] = hasTime(s) ? s.slice(11, 16).split(':').map(Number) : [0, 0];
  return new Date(y, m - 1, d, h, mi);
}

export function format(date, withTime) {
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  return withTime ? `${day}T${pad(date.getHours())}:${pad(date.getMinutes())}` : day;
}

const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const daysFromToday = (d, now = new Date()) => Math.round((startOfDay(d) - startOfDay(now)) / 86400000);

export function isOverdue(s, now = new Date()) {
  const d = parse(s);
  if (!d) return false;
  return hasTime(s) ? d < now : d < startOfDay(now);
}

// Building a formatter costs far more than using one, and every row needs two.
const WEEKDAY_NAME = new Intl.DateTimeFormat(undefined, { weekday: 'long' });
const DATE = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
const TIME = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });

/** "Today, 11:59 PM", "Tomorrow", "Friday", "Dec 9". */
export function label(s, now = new Date()) {
  const d = parse(s);
  if (!d) return null;
  const n = daysFromToday(d, now);
  const day =
    n === 0 ? 'Today'
    : n === 1 ? 'Tomorrow'
    : n === -1 ? 'Yesterday'
    : n > 1 && n < 7 ? WEEKDAY_NAME.format(d)
    : DATE.format(d);
  return hasTime(s) ? `${day}, ${TIME.format(d)}` : day;
}

export const BUCKETS = ['Overdue', 'Today', 'Tomorrow', 'Next 7 Days', 'Later', 'No Date'];

export function bucket(s, now = new Date()) {
  const d = parse(s);
  if (!d) return 'No Date';
  if (isOverdue(s, now)) return 'Overdue';
  const n = daysFromToday(d, now);
  return n <= 0 ? 'Today' : n === 1 ? 'Tomorrow' : n < 7 ? 'Next 7 Days' : 'Later';
}

/** Move a due date `days` forward from today or its current day, whichever is later. */
export function snooze(s, days, now = new Date()) {
  const due = parse(s);
  const from = due && due >= startOfDay(now) ? due : now;
  // Keep the task's time of day; only the day moves.
  const next = new Date(from.getFullYear(), from.getMonth(), from.getDate() + days, due?.getHours() ?? 0, due?.getMinutes() ?? 0);
  return format(next, hasTime(s));
}

// Same palette and hash as ListStyle.color on iOS, so a list keeps its colour everywhere.
const PALETTE = ['blue', 'red', 'orange', 'green', 'purple', 'pink', 'teal', 'indigo', 'brown', 'mint', 'cyan', 'yellow'];
const FIXED = { Inbox: 'gray', Health: 'pink', People: 'orange', Errands: 'green', Home: 'brown', Work: 'indigo', Money: 'mint' };

export function listColor(name) {
  if (FIXED[name]) return `var(--${FIXED[name]})`;
  let sum = 0;
  for (const ch of name) sum = (sum * 31 + ch.codePointAt(0)) & 0xffff;
  return `var(--${PALETTE[sum % PALETTE.length]})`;
}

const DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];
const WEEKDAY = /^(sun|mon|tue|wed|thu|fri|sat)(?:day|sday|nesday|rsday|urday|s|r|rs)?$/i;

/**
 * Quick add: "bio lab fri 5pm !!" -> {title:"bio lab", due, priority:2, list:null}.
 * Only trailing tokens are read (!, !!!, #LIST, 5pm / 17:00, today / tomorrow / weekday / next week / in N days);
 * anything else stays in the title.
 */
export function parseQuick(text, now = new Date()) {
  let s = text.trim();
  let priority = 0, list = null, time = null, date = null;
  const take = (re) => {
    const m = re.exec(s);
    if (!m || m.index === 0) return null; // never swallow the whole title
    s = s.slice(0, m.index).trimEnd();
    return m;
  };
  for (let again = true; again; ) {
    again = false;
    let m;
    if (!priority && (m = take(/\s(!{1,3})$/))) { priority = m[1].length; again = true; continue; }
    if (!list && (m = take(/\s#([A-Za-z]+(?: ?\d{2,4})?)$/))) {
      list = /^[A-Za-z]{2,5} ?\d{2,4}$/.test(m[1]) ? m[1].toUpperCase() : m[1];
      again = true; continue;
    }
    if (!time) {
      const ampm = /\s(?:at\s+)?(\d{1,2})(?::([0-5]\d))?\s*([ap])m$/i.exec(s);
      const h24 = /\s(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)$/.exec(s);
      if (ampm && +ampm[1] >= 1 && +ampm[1] <= 12 && take(/\s(?:at\s+)?\d{1,2}(?::[0-5]\d)?\s*[ap]m$/i)) {
        time = [(+ampm[1] % 12) + (ampm[3].toLowerCase() === 'p' ? 12 : 0), +(ampm[2] ?? 0)];
        again = true; continue;
      }
      if (h24 && take(/\s(?:at\s+)?(?:[01]?\d|2[0-3]):[0-5]\d$/)) { time = [+h24[1], +h24[2]]; again = true; continue; }
    }
    if (!date) {
      const m = /\s(today|tonight|tomorrow|tmrw|next week|in (\d{1,2}) days?|[a-z]+)$/i.exec(s);
      if (m) {
        const w = m[1].toLowerCase();
        const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        let n = null;
        if (w === 'today' || w === 'tonight') n = 0;
        else if (w === 'tomorrow' || w === 'tmrw') n = 1;
        else if (w === 'next week') n = 7;
        else if (m[2]) n = +m[2];
        else if (WEEKDAY.test(w)) n = ((DAYS.indexOf(w.slice(0, 3)) - d.getDay() + 6) % 7) + 1; // always the next one
        if (n !== null && take(/\s(?:today|tonight|tomorrow|tmrw|next week|in \d{1,2} days?|[a-z]+)$/i)) {
          d.setDate(d.getDate() + n);
          date = d;
          again = true;
        }
      }
    }
  }
  let due = null;
  if (date || time) {
    const d = date ?? new Date(now.getFullYear(), now.getMonth(), now.getDate());
    if (time) {
      d.setHours(time[0], time[1]);
      if (!date && d <= now) d.setDate(d.getDate() + 1); // "5pm" said after 5pm means tomorrow
    }
    due = format(d, !!time);
  }
  return { title: s, due, priority, list };
}
