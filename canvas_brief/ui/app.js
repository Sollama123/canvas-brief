"use strict";

// Everything on screen is built with h(), which only ever adds text and
// attributes. Titles come from Canvas and must never be parsed as markup.

const SYNC_AFTER = 15 * 60 * 1000;

const $ = (id) => document.getElementById(id);

const state = {
  view: "today",
  week: null, // Monday of the week on show, or null for this week
  open: new Set(), // folded sections the user opened
  drawn: "",
  drawing: "",
  connected: false,
  syncedAt: null,
  syncing: false,
  lastTry: 0,
};

function h(spec, props, ...children) {
  const [tag, ...classes] = spec.split(".");
  const node = document.createElement(tag);
  if (classes.length) node.className = classes.join(" ");
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child || child === 0));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

const button = (spec, label, onclick, props) =>
  h(spec, { type: "button", onclick, ...props }, label);

async function call(name, ...args) {
  try {
    return await window.pywebview.api[name](...args);
  } catch (error) {
    console.error(name, error);
    return { ok: false, error: "The app did not answer. Try again." };
  }
}

/** Run an action; say so if it failed. Resolves to whether it worked. */
async function act(name, ...args) {
  const result = await call(name, ...args);
  if (result.ok === false && !result.cancelled) toast(result.error);
  return result.ok !== false;
}

// ---------------------------------------------------------------- dates

const format = (options) => new Intl.DateTimeFormat(undefined, options);
const TIME = format({ hour: "numeric", minute: "2-digit" });
const DAY = format({ month: "short", day: "numeric" });
const WEEKDAY = format({ weekday: "short" });
const LONG = format({ weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const AGO = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });

/** A plain date such as 2026-12-24 is a day here, not midnight in Greenwich. */
const day = (iso) => new Date(iso + "T12:00");

/** The time column. Under a "Today" or "Tomorrow" heading the clock time is enough. */
function when(item) {
  if (!item.due) return "";
  const due = new Date(item.due);
  if (item.group === "today") return (state.drawing === "today" ? "" : "Today ") + TIME.format(due);
  if (item.group === "tomorrow") return (state.drawing === "today" ? "" : "Tomorrow ") + TIME.format(due);
  if (item.group === "week") return WEEKDAY.format(due) + " " + TIME.format(due);
  if (item.group === "late") return capital(ago(item.due));
  return DAY.format(due);
}

function ago(iso) {
  const minutes = Math.round((new Date(iso) - Date.now()) / 60000);
  if (minutes > -60) return AGO.format(Math.min(0, minutes), "minute");
  if (minutes > -60 * 24) return AGO.format(Math.round(minutes / 60), "hour");
  return AGO.format(Math.round(minutes / 60 / 24), "day");
}

const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const plural = (count, one, many = one + "s") => `${count} ${count === 1 ? one : many}`;

// ---------------------------------------------------------------- pieces

const openItem = (item) => () => act("open_url", item.url);

const title = (item) =>
  item.url
    ? button("button.link.title", item.title, openItem(item), { title: "Open in Canvas" })
    : h("p.title", null, item.title);

const about = (item, ...more) =>
  [item.course, item.points ? plural(item.points, "point") : "", ...more].filter(Boolean).join(" · ");

const files = (item) =>
  (item.files || []).length > 0 &&
  h(
    "div.files",
    null,
    item.files.map((file) =>
      button("button.file", [icon("file"), h("span", null, file.title)], () => act("reveal_doc", file.path), {
        title: file.is_drive ? "Open in Google Drive" : "Show in Finder",
      }),
    ),
  );

function row(item) {
  const away = item.group === "away";
  return h(
    "li.row",
    null,
    away
      ? h("span")
      : button("button.round.check", icon("check"), () => mark(item, "done"), {
          "aria-label": `Mark “${item.title}” done`,
          title: "Mark done here. Canvas is not changed.",
          "data-key": "check " + item.id,
        }),
    h(item.group === "late" ? "span.when.late" : "span.when", { title: item.due && LONG.format(new Date(item.due)) }, when(item)),
    h("div", null, title(item), h("p.meta", null, about(item, item.note)), files(item)),
    away
      ? item.restorable &&
          button("button.round", icon("back"), () => mark(item, "clear"), {
            "aria-label": `Bring back “${item.title}”`,
            title: "Bring back",
          })
      : button("button.round", icon("hide"), () => mark(item, "hidden"), {
          "aria-label": `Hide “${item.title}”`,
          title: "Hide from this list",
        }),
  );
}

/** A folded list. Its rows are only built once it is opened. */
function fold(key, spec, head, items, make = row) {
  const list = h("ul");
  const fill = () => list.childElementCount || list.append(...items.map(make));
  const open = state.open.has(key);
  if (open) fill();
  const node = h(spec, { open }, h("summary", { "data-key": "fold " + key }, icon("next"), head), list);
  node.addEventListener("toggle", () => {
    if (node.open) {
      state.open.add(key);
      fill();
    } else state.open.delete(key);
  });
  return node;
}

const heading = (label, count, late) =>
  h(late ? "h2.late" : "h2", null, label, h("span.count", null, String(count)));

const empty = (head, text, ...more) => h("div.empty", null, h("h2", null, head), h("p", null, text), more);

async function mark(item, action) {
  // The row is about to go, so keep keyboard users in place on the next one.
  const checks = [...document.querySelectorAll(".check")];
  const at = checks.findIndex((node) => node.dataset.key === "check " + item.id);
  const next = checks[at + 1] || checks[at - 1];
  if (!(await act("set_action", item.id, action))) return;
  await load();
  if (document.activeElement === document.body) {
    (next && focusable(next.dataset.key) ? focusable(next.dataset.key) : $("main")).focus();
  }
  if (action === "clear") return;
  toast(action === "done" ? "Marked done" : "Hidden", "Undo", () => mark(item, "clear"));
}

const focusable = (key) => document.querySelector(`[data-key="${CSS.escape(key)}"]`);

// ---------------------------------------------------------------- today

function drawToday(data) {
  state.connected = data.connected;
  state.syncedAt = data.synced_at;
  drawSync();
  if (!data.connected) {
    return [
      h("h1", null, "Connect your Canvas"),
      h("p.lead", null, "Then this page shows what is due, what is late and what to do next."),
      connectForm(data.canvas_url),
    ];
  }

  const { groups, focus } = data;
  const problems = [...data.problems];
  const left = data.token_days_left;
  if (left !== null && left <= 7) {
    problems.push(left < 0 ? "Your Canvas token has run out." : `Your Canvas token runs out ${AGO.format(left, "day")}.`);
  }
  const section = (key, label) =>
    groups[key].length > 0 &&
    h("section.group", null, heading(label, groups[key].length, key === "late"), h("ul", null, groups[key].map(row)));
  const folded = (key, label) =>
    groups[key].length > 0 && fold(key, "details.group.fold", heading(label, groups[key].length), groups[key]);

  if (!data.synced_at) {
    return [
      h("h1", null, state.syncing ? "Reading your courses" : "Nothing here yet"),
      h("p.lead", null, state.syncing ? "The first sync takes a few seconds." : "Sync once to see your work."),
      notice(problems),
    ];
  }
  return [
    h("h1", null, data.headline),
    data.detail && h("p.lead", null, data.detail),
    notice(problems),
    focus &&
      h(
        "section.next",
        null,
        h("h2", null, "Do next"),
        title(focus),
        h("p.meta", null, about(focus, focus.due && LONG.format(new Date(focus.due)))),
        h("p.why", null, capital(focus.reasons.join(", ")) + "."),
        files(focus),
        h(
          "div.buttons",
          null,
          focus.url && button("button.button", "Open in Canvas", openItem(focus)),
          button("button.button.quiet", "I did it", () => mark(focus, "done")),
        ),
      ),
    section("late", "Late"),
    section("today", "Today"),
    section("tomorrow", "Tomorrow"),
    section("week", "Next 7 days"),
    h("div.group", null),
    folded("later", "Later"),
    folded("check", "Past due, worth checking"),
    folded("undated", "No due date"),
    folded("away", "Done or hidden here"),
  ];
}

function notice(problems) {
  if (!problems.length) return null;
  return h(
    "div.notice",
    null,
    h("ul", null, problems.map((problem) => h("li", null, problem))),
    problems.some((problem) => /token/i.test(problem)) &&
      button("button.button.quiet", "New token", () => {
        state.open.add("connect");
        show("settings");
      }),
  );
}

function connectForm(url, onDone) {
  const field = (name, label, props, ...help) => {
    const input = h("input", { id: "f-" + name, "aria-describedby": "h-" + name, autocomplete: "off", spellcheck: "false", ...props });
    const error = h("p.error", { role: "alert" });
    const node = h("div.field", null, h("label", { for: "f-" + name }, label), input, h("p.meta", { id: "h-" + name }, help), error);
    return { node, input, error };
  };
  const fields = {
    url: field("url", "Your school's Canvas address", { type: "text", value: url, placeholder: "school.instructure.com" }, "The address you see when Canvas is open in your browser."),
    token: field(
      "token",
      "Access token",
      { type: "password" },
      "In Canvas, open Account, Settings, then New Access Token. ",
      button("button.link.go", "Open that page", () => act("open_token_page", fields.url.input.value)),
    ),
    expires: field("expires", "Token expiry date (optional)", { type: "date" }, "If you chose one in Canvas, this app reminds you in time."),
  };
  const submit = h("button.button", { type: "submit" }, "Connect");
  const form = h(
    "form.form",
    {
      onsubmit: async (event) => {
        event.preventDefault();
        submit.disabled = true;
        submit.textContent = "Checking with Canvas";
        const result = await call("connect", fields.url.input.value, fields.token.input.value, fields.expires.input.value);
        submit.disabled = false;
        submit.textContent = "Connect";
        for (const { input, error } of Object.values(fields)) {
          input.removeAttribute("aria-invalid");
          error.textContent = "";
        }
        if (!result.ok) {
          const { input, error } = fields[result.field] || fields.url;
          input.setAttribute("aria-invalid", "true");
          error.textContent = result.error;
          input.focus();
          return;
        }
        fields.token.input.value = "";
        toast(result.name ? `Connected as ${result.name}` : "Connected");
        state.connected = true;
        state.open.delete("connect");
        show("today");
        sync();
      },
    },
    fields.url.node,
    fields.token.node,
    fields.expires.node,
    h("div.buttons", null, submit, onDone && button("button.button.quiet", "Cancel", onDone)),
    h("p.meta", null, "The token is kept in your Mac's Keychain and only ever sent to your Canvas. This app reads; it never changes anything there. Some schools do not let students make tokens. If the button is missing, ask your school's IT team."),
  );
  return form;
}

// ---------------------------------------------------------------- week

function drawWeek(data) {
  const first = day(data.start);
  const last = day(data.days[6].date);
  const go = (start) => () => {
    state.week = start;
    load();
  };
  return [
    h(
      "div.bar.wide",
      null,
      h("h1", null, DAY.formatRange(first, last)),
      h(
        "div.buttons",
        null,
        h(
          "div.steps",
          null,
          button("button.round", icon("back"), go(data.prev), { "aria-label": "Previous week", "data-key": "prev" }),
          button("button.button.quiet", "This week", go(null)),
          button("button.round", icon("next"), go(data.next), { "aria-label": "Next week", "data-key": "next" }),
        ),
        button("button.button", "Plan work time", planSessions),
        data.session_count > 0 &&
          button("button.button.quiet", "Add to Calendar", async () => {
            if (await act("export_sessions")) toast("Calendar asks before it adds anything.");
          }),
      ),
    ),
    h(
      "p.lead.wide",
      null,
      data.session_count
        ? "Dashed blocks are suggested work time. Drag one to another day, or click it to change it."
        : "“Plan work time” suggests 45-minute blocks after school for what is due soon. They stay on this Mac.",
    ),
    h("div.week.wide", null, data.days.map(drawDay)),
  ];
}

async function planSessions() {
  const result = await call("suggest_sessions");
  if (result.ok === false) return toast(result.error);
  await load();
  toast(result.created ? `${plural(result.created, "block")} suggested` : "Everything due soon already has time planned, or there is none left before it is due.");
}

function drawDay(data) {
  const date = day(data.date);
  const node = h(
    data.is_today ? "section.day.now" : "section.day",
    {
      ondragover: (event) => {
        event.preventDefault();
        node.classList.add("over");
      },
      ondragleave: () => node.classList.remove("over"),
      ondrop: (event) => {
        event.preventDefault();
        node.classList.remove("over");
        const [id, time] = event.dataTransfer.getData("text/plain").split(" ");
        if (id && time) moveSession(id, `${data.date}T${time}`);
      },
    },
    h("h2", null, `${WEEKDAY.format(date)} ${date.getDate()}`),
    data.items.map((item) =>
      h(
        "button.entry",
        { type: "button", onclick: item.url && openItem(item), title: item.url && "Open in Canvas" },
        h(item.group === "late" ? "small.late" : "small", null, item.group === "late" ? "Late" : TIME.format(new Date(item.due)), item.course && ` · ${item.course}`),
        item.title,
      ),
    ),
    data.sessions.map((session) => {
      const start = new Date(session.start_at);
      return h(
        "button.entry.session",
        {
          type: "button",
          draggable: "true",
          onclick: () => editSession(session),
          ondragstart: (event) => event.dataTransfer.setData("text/plain", `${session.id} ${localTime(start).slice(11)}`),
        },
        h("small", null, TIME.formatRange(start, new Date(session.end_at))),
        session.title,
      );
    }),
  );
  return node;
}

/** 2026-12-24T16:00 as this Mac's clock shows it, the way date inputs want it. */
function localTime(date) {
  return new Date(date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

async function moveSession(id, start) {
  if (await act("move_session", Number(id), start)) load();
}

function editSession(session) {
  const input = h("input", { type: "datetime-local", id: "sessionStart", value: localTime(new Date(session.start_at)) });
  openDialog(
    "Work time",
    [h("p", null, session.title), h("div.field", null, h("label", { for: "sessionStart" }, "Starts"), input)],
    [
      ["button.button.quiet", "Remove", async () => {
        if (!(await act("dismiss_session", session.id))) return;
        await load();
        toast("Removed", "Undo", async () => (await act("restore_session", session.id)) && load());
      }],
      ["button.button", "Save", () => input.value && moveSession(session.id, input.value)],
    ],
  );
}

// ---------------------------------------------------------------- courses

function drawCourses({ courses }) {
  if (!courses.length) return [h("h1", null, "Courses"), empty("No courses yet", "They appear after the first sync.")];
  return [
    h("h1", null, "Courses"),
    h(
      "div.group",
      null,
      courses.map((course) => {
        const facts = [
          course.late && h("span.late", null, `${course.late} late`),
          course.open - course.late > 0 && `${course.open - course.late} coming up`,
        ].filter(Boolean);
        return fold(
          "course " + course.id,
          "details.course",
          [
            h(
              "div",
              null,
              h("h2", null, course.name),
              h("p.meta", null, facts.length ? facts.flatMap((fact, i) => (i ? [", ", fact] : [fact])) : "Nothing open"),
            ),
            course.score !== null &&
              h(
                "span.grade",
                { title: course.estimated && `Worked out from ${plural(course.graded, "graded assignment")}. Your teacher does not publish a total, and weighting is not known.` },
                Math.round(course.score * 10) / 10 + "%",
                course.estimated && h("small", null, "estimate"),
              ),
          ],
          course.items.map((item) => ({ ...item, course: "" })),
        );
      }),
    ),
  ];
}

// ---------------------------------------------------------------- search

function drawSearch({ work, files: found, indexed }) {
  const query = $("search").value.trim();
  if (!work.length && !found.length) {
    return [
      h("h1", null, "Search"),
      empty(
        `Nothing matches “${query}”`,
        indexed ? `Searched your open work and ${plural(indexed, "file")}.` : "Only Canvas work was searched. Add a folder in Settings to find your own files too.",
      ),
    ];
  }
  return [
    h("h1", null, "Search"),
    work.length > 0 && h("section.group", null, heading("Work", work.length), h("ul", null, work.map(row))),
    found.length > 0 &&
      h(
        "section.group",
        null,
        heading("Files", found.length),
        h(
          "ul",
          null,
          found.map((file) =>
            h(
              "li.row.plain",
              null,
              h("span.when.muted", null, file.is_drive ? "Google Drive" : "This Mac"),
              h(
                "div",
                null,
                button("button.link.title", file.title, () => act("reveal_doc", file.path)),
                h("p.meta", null, file.snippet || file.folder),
              ),
            ),
          ),
        ),
      ),
  ];
}

// ---------------------------------------------------------------- settings

function drawSettings(data) {
  const panel = (label, ...body) => h("section.panel", null, h("h2", null, label), body);
  const again = async (promise) => {
    await promise;
    load();
  };
  const connecting = state.open.has("connect");
  const toggleConnect = () => {
    if (!state.open.delete("connect")) state.open.add("connect");
    load(true);
  };
  const left = data.token_days_left;
  const token = !data.token_present
    ? "No token saved"
    : left === null
      ? "Token saved in your Keychain"
      : left < 0
        ? "Token has run out"
        : `Token runs out ${AGO.format(left, "day")}`;

  const time = h("input", {
    type: "time",
    "aria-label": "Time of the daily sync",
    value: [data.schedule_hour, data.schedule_minute].map((n) => String(n).padStart(2, "0")).join(":"),
    onchange: () => data.schedule_on && setSchedule(true),
  });
  const setSchedule = (on) => {
    const [hour, minute] = (time.value || "07:30").split(":").map(Number);
    return again(act("set_schedule", on, hour, minute));
  };
  const toggle = (label, checked, onchange, extra) =>
    h("div.switch", null, h("input", { type: "checkbox", id: "s-" + label, checked, onchange: (e) => onchange(e.target.checked) }), h("label", { for: "s-" + label }, label), extra);

  return [
    h("h1", null, "Settings"),
    panel(
      "Canvas",
      !connecting &&
        h(
          "div.line",
          null,
          h("div", null, h("p", null, data.canvas_url.replace(/^https?:\/\//, "") || "Not connected"), h(data.token_present && !(left < 0) ? "p.meta" : "p.meta.late", null, token)),
          h(
            "div.buttons",
            null,
            data.token_present && button("button.button.quiet", "Remove token", () => again(act("forget_token"))),
            button("button.button.quiet", data.canvas_url ? "Change" : "Connect", toggleConnect),
          ),
        ),
      connecting && connectForm(data.canvas_url, toggleConnect),
    ),
    panel(
      "Every morning",
      h("p.muted", null, "Syncs in the background while this app is closed, if the Mac is awake."),
      toggle("Sync every day at", data.schedule_on, setSchedule, time),
      toggle("Then send a notification with what to do next", data.notify, (on) => again(act("set_notify", on))),
    ),
    panel(
      "Your files",
      h("p.muted", null, "Add the folder with your school files, or your Google Drive folder. Matching files then show up next to your work. They are only read, and stay on this Mac."),
      data.folders.map((folder) =>
        h(
          "div.line",
          null,
          h("div", null, h("p", null, folder.path), h(folder.exists ? "p.meta" : "p.meta.late", null, folder.exists ? plural(folder.count, "file") : "This folder is not there right now")),
          button("button.button.quiet", "Remove", () => again(act("remove_folder", folder.path)), { "aria-label": "Remove folder " + folder.path }),
        ),
      ),
      data.drive_links > 0 && h("p.meta", null, plural(data.drive_links, "Google document") + " found as links"),
      data.copies_from.length > 0 && data.copies_to && h("p.meta", null, `New files are copied from ${data.copies_from.join(", ")} to ${data.copies_to}.`),
      h(
        "div.line",
        null,
        h(
          "div.buttons",
          null,
          button("button.button.quiet", "Add folder", async () => (await act("add_folder")) && rescan()),
          (data.folders.length > 0 || data.copies_from.length > 0) && button("button.button.quiet", "Look for new files", rescan),
        ),
      ),
    ),
    panel(
      "Your data",
      data.recovered && h("p.late", null, `The database was damaged and has been replaced. The old one was kept: ${data.recovered}`),
      h("p.muted", null, "Everything is stored on this Mac, in ", button("button.link", data.home, () => act("reveal_data")), "."),
      h(
        "div.line",
        null,
        h(
          "div.buttons",
          null,
          button("button.button.quiet", "Delete Canvas data", () =>
            confirmDelete("Delete Canvas data?", "Courses, assignments and grades stored on this Mac are removed. The next sync brings them back. What you marked done or hidden stays.", "synced"),
          ),
          button("button.button.quiet", "Delete everything", () =>
            confirmDelete("Delete everything?", "All data and settings of this app on this Mac are removed, and the daily sync is turned off. This cannot be undone. Canvas, your files and the token in your Keychain are not touched.", "all"),
          ),
        ),
      ),
    ),
    h("p.meta.panel", null, `Canvas Brief ${data.version}. Not made by or connected to Instructure.`),
  ];
}

async function rescan() {
  toast("Looking through your folders");
  const result = await call("rescan_docs");
  await load();
  toast(result.error || (result.problems.length ? result.problems[0] : `${plural(result.scanned + result.links, "file")} found, ${result.new} new`));
}

function confirmDelete(head, text, scope) {
  openDialog(head, [h("p", null, text)], [
    ["button.button.quiet", "Cancel", () => {}],
    ["button.button.danger", "Delete", async () => {
      if (!(await act("delete_data", scope))) return;
      state.syncedAt = null;
      toast("Deleted");
      show(scope === "all" ? "today" : "settings");
    }],
  ]);
}

// ---------------------------------------------------------------- toast and dialog

let toastTimer;

function toast(text, action, run) {
  const node = $("toast");
  const hide = () => (node.hidden = true);
  node.replaceChildren(text, action ? button("button.link", action, () => (hide(), run())) : "");
  node.hidden = false;
  clearTimeout(toastTimer);
  const wait = () => {
    toastTimer = setTimeout(() => (node.matches(":hover, :focus-within") ? wait() : hide()), action ? 7000 : 4000);
  };
  wait();
}

function openDialog(head, body, actions) {
  const dialog = $("dialog");
  dialog.replaceChildren(
    h("h2", { id: "dialogTitle" }, head),
    ...body,
    h("div.buttons", null, actions.map(([spec, label, run]) => button(spec, label, () => (dialog.close(), run())))),
  );
  dialog.showModal();
}

// ---------------------------------------------------------------- sync

function drawSync() {
  $("sync").hidden = !state.connected;
  $("syncButton").disabled = state.syncing;
  $("syncButton").classList.toggle("busy", state.syncing);
  if (!state.syncing) $("syncText").textContent = state.syncedAt ? `Synced ${ago(state.syncedAt)}` : "Not synced yet";
}

async function sync(asked = false) {
  if (state.syncing || !state.connected) return;
  state.syncing = true;
  state.lastTry = Date.now();
  drawSync();
  const poll = setInterval(async () => {
    const text = await call("progress");
    if (state.syncing && typeof text === "string") $("syncText").textContent = text || "Syncing";
  }, 400);
  const result = await call("refresh");
  clearInterval(poll);
  state.syncing = false;
  if (result.finished_at) state.syncedAt = result.finished_at;
  drawSync();
  await load();
  if (result.error && (asked || state.view !== "today")) toast(result.error);
  else if (asked) toast(result.problems.length ? "Synced, but not everything answered" : "Up to date");
}

/** Bring a window that was left open, or a Mac that was asleep, up to date. */
function catchUp() {
  if (document.hidden) return;
  load();
  const newest = Math.max(state.lastTry, state.syncedAt ? Date.parse(state.syncedAt) : 0);
  if (Date.now() - newest > SYNC_AFTER) sync();
}

// ---------------------------------------------------------------- views

const DRAW = { today: drawToday, week: drawWeek, courses: drawCourses, settings: drawSettings, search: drawSearch };
let ticket = 0;

async function load(force = false) {
  const mine = ++ticket;
  const query = $("search").value.trim();
  const view = query ? "search" : state.view;
  const argument = { search: query, week: state.week }[view];
  const data = await call(view, ...(argument === undefined ? [] : [argument]));
  if (mine !== ticket) return; // a newer request is on its way
  if (data.error) return toast(data.error);

  // Redraw only when something changed. hours and score move with every call.
  const drawn = JSON.stringify([view, state.syncing, data], (key, value) => (key === "hours" || key === "score" && view !== "courses" ? undefined : value));
  if (drawn === state.drawn && !force) return;
  // Never pull a half-filled form out from under someone.
  if (!force && document.querySelector("form.form input:focus") && $("main").dataset.view === view) return;
  state.drawn = drawn;

  const main = $("main");
  const key = document.activeElement.dataset.key;
  state.drawing = view;
  main.replaceChildren(...DRAW[view](data).filter(Boolean));
  main.removeAttribute("aria-busy");
  if (main.dataset.view !== view) main.scrollTop = 0;
  main.dataset.view = view;
  if (key && focusable(key)) focusable(key).focus();
}

function show(view) {
  state.view = view;
  state.week = null;
  $("search").value = "";
  for (const node of document.querySelectorAll("[data-view]")) {
    if (node.dataset.view === view) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  return load(true);
}

async function start() {
  for (const node of document.querySelectorAll("nav [data-view]")) node.addEventListener("click", () => show(node.dataset.view));
  $("syncButton").addEventListener("click", () => sync(true));
  let typing;
  $("search").addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(load, 120);
  });
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "f") {
      event.preventDefault();
      $("search").select();
    } else if (event.metaKey && "1234".includes(event.key)) {
      event.preventDefault();
      show(["today", "week", "courses", "settings"][event.key - 1]);
    } else if (event.key === "Escape" && $("search").value) {
      $("search").value = "";
      load();
    }
  });
  window.addEventListener("focus", catchUp);
  setInterval(() => {
    drawSync();
    catchUp();
  }, 5 * 60 * 1000);

  await show("today");
  catchUp();
}

if (window.pywebview?.api?.today) start();
else window.addEventListener("pywebviewready", start, { once: true });
