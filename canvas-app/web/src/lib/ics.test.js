import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildIcs, fold } from './ics.js';

test('builds events with UTC times, escaping and CRLF', () => {
  const ics = buildIcs([{ item_id: 'a', title: 'Essay, draft; v1', start: 1796400000, end: 1796403000 }, { item_id: 'b', title: 'bad', start: 5, end: 5 }], new Date(1796000000000));
  assert.ok(ics.startsWith('BEGIN:VCALENDAR\r\n') && ics.endsWith('END:VCALENDAR\r\n'));
  assert.equal(ics.match(/BEGIN:VEVENT/g).length, 1);
  assert.match(ics, /DTSTART:\d{8}T\d{6}Z\r\n/);
  assert.match(ics, /SUMMARY:Essay\\, draft\; v1\r\n/);
});

test('folds long lines at 75 octets without splitting characters', () => {
  const folded = fold('SUMMARY:' + 'é'.repeat(100));
  for (const l of folded.split('\r\n')) assert.ok(new TextEncoder().encode(l).length <= 75);
  assert.equal(folded.replace(/\r\n /g, ''), 'SUMMARY:' + 'é'.repeat(100));
});

test('escapes every character iCalendar reserves', () => {
  const ics = buildIcs([{ item_id: 'a', title: 'a;b,c\\d\ne', start: 0, end: 60 }]);
  assert.ok(ics.includes('SUMMARY:a\;b\\,c\\\\d\\ne\r\n'), ics);
});

import { parseCanvasIcs, planImport } from './ics.js';

// Shape of a Canvas calendar feed; the school, courses and work are made up.
const FEED = [
  'BEGIN:VCALENDAR', 'VERSION:2.0',
  'BEGIN:VEVENT', 'DTSTART:20261210T045900Z', 'UID:event-assignment-501', 'SUMMARY:Essay\\, draft 1 with a long name that the feed fol', ' ds [ENG 101-02]',
  'URL:https://school.example/calendar?include_contexts=course_77&month=12&year=2026#assignment_501', 'END:VEVENT',
  'BEGIN:VEVENT', 'DTSTART;VALUE=DATE:20261211', 'UID:event-assignment-502', 'SUMMARY:Quiz [ENG 101-02]', 'URL:javascript:alert(1)', 'END:VEVENT',
  'BEGIN:VEVENT', 'DTSTART:20261101T120000Z', 'UID:event-assignment-503', 'SUMMARY:Old work [ENG 101-02]', 'END:VEVENT',
  'BEGIN:VEVENT', 'DTSTART:20261209T150000Z', 'UID:event-calendar-event-9', 'SUMMARY:Lecture [ENG 101-02]', 'END:VEVENT',
  'END:VCALENDAR',
].join('\r\n');
const now = new Date(2026, 11, 4, 15, 0);

test('reads assignments from a Canvas feed and counts the rest', () => {
  const { items, events } = parseCanvasIcs(FEED);
  assert.equal(events, 1);
  assert.deepEqual(items.map((i) => i.id), ['canvas:assignment:501', 'canvas:assignment:502', 'canvas:assignment:503']);
  assert.equal(items[0].title, 'Essay, draft 1 with a long name that the feed folds');
  assert.equal(items[0].course, 'ENG 101-02');
  assert.equal(items[0].url, 'https://school.example/courses/77/assignments/501');
  const local = new Date(Date.UTC(2026, 11, 10, 4, 59));
  assert.equal(new Date(items[0].due).getTime(), local.getTime());
  assert.equal(items[1].due, '2026-12-11');
  assert.equal(items[1].url, null);
  assert.deepEqual(parseCanvasIcs('<html>Log in</html>'), { items: [], events: 0 });
});

test('a second import follows Canvas but keeps what you changed', () => {
  const { items } = parseCanvasIcs(FEED);
  const first = planImport(items, [], new Map(), now);
  assert.deepEqual(first.add.map((t) => t.ref_id), ['canvas:assignment:501', 'canvas:assignment:502']); // not the old one

  const known = new Map(items.map((i) => [i.id, i]));
  const tasks = first.add.map((t, i) => ({ ...t, id: `t${i}`, status: 'open', list: 'English' }));
  assert.deepEqual(planImport(items, tasks, known, now), { add: [], change: [] });

  const mine = [{ ...tasks[0], due: '2026-12-08' }, { ...tasks[1], status: 'done' }];
  assert.deepEqual(planImport(items, mine, known, now).change, []); // my earlier date stays
  const moved = items.map((i) => ({ ...i, due: '2026-12-20' }));
  assert.deepEqual(planImport(moved, mine, known, now).change, [{ ...mine[0], due: '2026-12-20' }]); // Canvas moved it; done stays done

  assert.deepEqual(planImport(items, [], known, now).add, []); // deleted here, so it stays deleted
  const extra = { ...items[1], id: 'canvas:assignment:600' };
  assert.equal(planImport([extra], tasks, known, now).add[0].list, 'English'); // follows a renamed list
});
