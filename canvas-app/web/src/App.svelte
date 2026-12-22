<script>
  import { onMount, tick } from 'svelte';
  import { app } from './lib/app.svelte.js';
  import { BUCKETS, bucket, format, listColor, parseQuick } from './lib/due.js';
  import TaskRow from './components/TaskRow.svelte';
  import Inspector from './components/Inspector.svelte';
  import StudyPlan from './components/StudyPlan.svelte';
  import Settings from './components/Settings.svelte';
  import Progress from './components/Progress.svelte';
  import ImportCanvas from './components/ImportCanvas.svelte';
  import Ask from './components/Ask.svelte';
  import Icon from './components/Icon.svelte';

  onMount(() => { app.open(); });

  const SMART = [
    { id: 'today', title: 'Today', color: 'var(--blue)' },
    { id: 'scheduled', title: 'Scheduled', color: 'var(--red)' },
    { id: 'all', title: 'All', color: 'var(--gray)' },
    { id: 'completed', title: 'Completed', icon: 'check', color: 'var(--green)' },
  ];
  const PAGES = [
    { id: 'plan', title: 'Study Plan' },
    { id: 'progress', title: 'Progress' },
    { id: 'settings', title: 'Settings' },
  ];

  // The address holds the view (#today, #list/BIO%20201), so Back works. "#lists" is the phone's list of lists.
  let hash = $state(location.hash.slice(1));
  const view = $derived.by(() => {
    if (hash.startsWith('list/')) {
      try { return { kind: 'list', id: decodeURIComponent(hash.slice(5)) }; } catch { /* a damaged address opens Today */ }
    }
    const page = PAGES.find((p) => p.id === hash);
    if (page) return { kind: 'page', ...page };
    return { kind: 'smart', ...(SMART.find((v) => v.id === hash) ?? SMART[0]) };
  });
  const same = (kind, id) => !search && view.kind === kind && view.id === id;

  let selectedId = $state(null);
  let search = $state('');
  let searching = $state(false); // keeps the phone header field mounted while the query is edited to empty
  $effect(() => { if (search) searching = true; });
  let draft = $state('');
  let limit = $state(100);
  let searchEl = $state();
  let newEl = $state();

  const COMING = ['Tomorrow', 'Next 7 Days'];
  /** Everything the sidebar and the views need, from one pass over the tasks. */
  const sorted = $derived.by(() => {
    const open = [], done = [], perList = {};
    let today = 0, scheduled = 0;
    for (const t of app.tasks) {
      if (t.status === 'done') done.push(t);
      if (t.status !== 'open') continue;
      const b = bucket(t.due, app.now);
      open.push({ t, b });
      perList[t.list] = (perList[t.list] ?? 0) + 1;
      if (t.due) scheduled++;
      if (b === 'Overdue' || b === 'Today') today++;
    }
    const order = ({ t: a }, { t: b }) => (a.due ?? '9').localeCompare(b.due ?? '9') || b.priority - a.priority || a.created_at - b.created_at;
    open.sort(order);
    done.sort((a, b) => (b.completed_at ?? 0) - (a.completed_at ?? 0));
    return { open, done, perList, counts: { today, scheduled, all: open.length, completed: done.length } };
  });

  const group = (rows, buckets) => buckets
    .map((title) => ({ title, tasks: rows.filter((r) => r.b === title).map((r) => r.t) }))
    .filter((s) => s.tasks.length);
  const sections = $derived.by(() => {
    if (search) {
      const q = search.toLowerCase();
      const hit = (t) => `${t.title} ${t.notes} ${t.list}`.toLowerCase().includes(q);
      return [
        { title: null, tasks: sorted.open.map((r) => r.t).filter(hit) },
        { title: 'Completed', tasks: sorted.done.filter(hit) },
      ].filter((s) => s.tasks.length);
    }
    if (view.kind === 'page') return [];
    if (view.id === 'completed' && view.kind === 'smart') return [{ title: null, tasks: sorted.done }];
    if (view.kind === 'list') return [{ title: null, tasks: sorted.open.filter((r) => r.t.list === view.id).map((r) => r.t) }];
    if (view.id === 'today') {
      const now = group(sorted.open, ['Overdue', 'Today']);
      const next = sorted.open.filter((r) => COMING.includes(r.b));
      // Not only today: a quiet day before an exam should not look like a free one.
      return [...now, ...group(next, COMING)];
    }
    return group(sorted.open, view.id === 'scheduled' ? BUCKETS.slice(0, -1) : BUCKETS);
  });
  // Rows are cheap to keep but not to build, so a long history is drawn in steps.
  const shown = $derived.by(() => {
    let left = limit;
    return sections.map((s) => {
      const tasks = s.tasks.slice(0, left);
      left -= tasks.length;
      return { ...s, tasks };
    }).filter((s) => s.tasks.length);
  });
  const total = $derived(sections.reduce((n, s) => n + s.tasks.length, 0));
  const title = $derived(search ? 'Results' : view.kind === 'list' ? view.id : view.title);
  const number = $derived(!search && view.kind === 'smart' ? sorted.counts[view.id] : total);
  const selected = $derived(app.tasks.find((t) => t.id === selectedId));
  const isNew = $derived(app.ready && !app.tasks.length);
  const quietToday = $derived(view.kind === 'smart' && view.id === 'today' && !search && !sorted.counts.today && total > 0);
  const empty = $derived(
    search ? [`No results for “${search}”`, 'Try fewer letters or another word.']
    : same('smart', 'completed') ? ['Nothing completed yet', 'Finished work shows up here.']
    : same('smart', 'today') ? ['Nothing due this week', 'Add a task below.']
    : ['Nothing here', 'Add a task below.']);
  const canAdd = $derived(!search && (view.kind === 'list' || (view.kind === 'smart' && view.id !== 'completed')));

  const to = (kind, id) => (kind === 'list' ? `#list/${encodeURIComponent(id)}` : `#${id}`);
  function navigated() {
    hash = location.hash.slice(1);
    clearSearch();
    selectedId = null;
    limit = 100;
  }

  function add(e) {
    e.preventDefault();
    const text = draft.trim();
    if (!text) return;
    const q = parseQuick(text); // "bio lab fri 5pm !!"
    const list = q.list ?? (view.kind === 'list' ? view.id : 'Inbox');
    // Today and Scheduled only show dated tasks, so a new one there starts today.
    const due = q.due ?? (same('smart', 'today') || same('smart', 'scheduled') ? format(new Date(), false) : null);
    const id = app.add(q.title, list, due, q.priority);
    draft = '';
    if (!sections.some((s) => s.tasks.some((t) => t.id === id))) app.notify(`Added to ${list}`);
  }

  function clearSearch() {
    search = '';
    searching = false;
  }
  const focusIfShown = (node) => {
    requestAnimationFrame(() => { // after the phone layout swap has applied
      if (node.offsetParent) { node.focus(); node.setSelectionRange(node.value.length, node.value.length); }
    });
  };

  async function renameList() {
    const from = view.id;
    const name = await app.ask({ title: 'Rename list', value: from, action: 'Rename' });
    if (name && name !== from) {
      app.renameList(from, name);
      location.replace(to('list', name));
    }
  }

  async function closeDetails() {
    const id = selectedId;
    selectedId = null;
    await tick();
    document.querySelector(`[data-task="${id}"]`)?.focus();
  }

  async function keydown(e) {
    if (app.dialog) return;
    const el = e.target;
    const typing = el instanceof HTMLElement && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
    if (e.key === 'Escape') {
      if (el === searchEl) clearSearch();
      if (typing) el.blur(); // commit the field first, keep the inspector open
      else if (selected) closeDetails();
      return;
    }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === 'n' && canAdd) { e.preventDefault(); newEl?.focus(); }
    else if (k === '/') { e.preventDefault(); searchEl?.focus(); }
    else if (['j', 'k', 'ArrowDown', 'ArrowUp'].includes(k)) {
      const rows = shown.flatMap((s) => s.tasks);
      if (!rows.length) return;
      e.preventDefault();
      const i = rows.findIndex((t) => t.id === selectedId);
      const down = k === 'j' || k === 'ArrowDown';
      selectedId = rows[Math.max(0, Math.min(rows.length - 1, i < 0 ? 0 : i + (down ? 1 : -1)))].id;
      await tick();
      document.querySelector(`[data-task="${selectedId}"]`)?.scrollIntoView({ block: 'nearest' });
    } else if ((k === 'x' || (k === ' ' && !/^(BUTTON|A|SUMMARY)$/.test(el.tagName))) && selected) {
      e.preventDefault();
      app.toggle(selected);
    }
  }
</script>

<svelte:window onkeydown={keydown} onhashchange={navigated} onfocus={() => app.tick()} />
<svelte:head><title>{title} · Canvas App</title></svelte:head>

{#if app.error}
  <div class="banner" role="alert">{app.error}</div>
{/if}

<div class="shell" class:main-open={hash !== 'lists' || !!search} class:inspecting={!!selected}>
  <aside class="sidebar" aria-label="Lists">
    <h1 class="phone-title">Canvas App</h1>
    <input class="field search" type="search" placeholder="Search" bind:value={search} bind:this={searchEl} aria-label="Search tasks" />

    <nav class="views" aria-label="Views">
      {#each SMART as s}
        <a class="list-row" href={to('smart', s.id)} aria-current={same('smart', s.id) ? 'page' : undefined}>
          <span class="dot" style:background={s.color}><Icon name={s.icon ?? s.id} size={16} /></span>
          <span class="list-name">{s.title}</span>
          <span class="list-count">{app.ready && s.id !== 'completed' ? sorted.counts[s.id] : ''}</span>
        </a>
      {/each}
    </nav>

    <h2 class="sidebar-heading">Lists</h2>
    <nav class="views" aria-label="Lists">
      {#each app.lists as name (name)}
        <a class="list-row" href={to('list', name)} aria-current={same('list', name) ? 'page' : undefined}>
          <span class="dot" style:background={listColor(name)}><Icon name="list" size={16} /></span>
          <span class="list-name">{name}</span>
          <span class="list-count">{sorted.perList[name] ?? 0}</span>
        </a>
      {/each}
    </nav>

    <nav class="views foot" aria-label="More">
      {#each PAGES as p}
        <a class="list-row" href={to('page', p.id)} aria-current={same('page', p.id) ? 'page' : undefined}>
          <span class="plain-icon"><Icon name={p.id} /></span>
          <span class="list-name">{p.title}</span>
        </a>
      {/each}
    </nav>
  </aside>

  <main class="main" class:narrow={view.kind === 'page' && !search}>
    <header class="main-head">
      <a class="link back" href="#lists"><Icon name="back" /> Lists</a>
      <h1>{title}</h1>
      {#if view.kind === 'list' && view.id !== 'Inbox' && !search}
        <button class="link" onclick={renameList}>Rename</button>
      {/if}
      {#if (view.kind !== 'page' || search) && app.ready}
        <span class="head-count" aria-label="{number} tasks">{number}</span>
      {/if}
      {#if searching}
        <!-- phones hide the sidebar once results show, so search is editable here too -->
        <input class="field search head-search" type="search" placeholder="Search" bind:value={search}
               use:focusIfShown aria-label="Search tasks" />
      {/if}
    </header>

    {#if !app.ready}
      {#if !app.error}<p class="empty">Opening your tasks…</p>{/if}
    {:else if view.kind === 'page' && !search}
      {#if view.id === 'plan'}<StudyPlan />
      {:else if view.id === 'progress'}<Progress />
      {:else}<ImportCanvas compact /><Settings />{/if}
    {:else}
      {#if canAdd}
        <form class="new" onsubmit={add}>
          <span class="new-circle" aria-hidden="true"></span>
          <input bind:value={draft} bind:this={newEl} placeholder="Add a task, like “bio lab fri 5pm”" aria-label="New task" enterkeyhint="done" />
        </form>
      {/if}
      {#if quietToday}<p class="quiet">Nothing due today.</p>{/if}
      {#key hash + (search ? '?' : '')}
        {#each shown as section (section.title)}
          <section>
            {#if section.title}
              <h2 class="bucket" class:overdue={section.title === 'Overdue'}>{section.title}</h2>
            {/if}
            <ul class="tasks">
              {#each section.tasks as task (task.id)}
                <TaskRow {task} selected={task.id === selectedId} showList={view.kind !== 'list' || !!search}
                         onselect={() => (selectedId = task.id)} />
              {/each}
            </ul>
          </section>
        {/each}
      {/key}
      {#if total > limit}
        <p><button class="button quiet" onclick={() => (limit += 200)}>Show more ({total - limit} left)</button></p>
      {/if}
      {#if isNew && !search}
        <ImportCanvas />
      {:else if total === 0}
        <div class="empty">
          <p class="empty-title">{empty[0]}</p>
          <p>{empty[1]}</p>
        </div>
      {/if}
      {#if same('smart', 'today') && app.tasks.length}
        <Progress compact />
      {/if}
    {/if}
  </main>

  {#if selected}
    <Inspector task={selected} onclose={closeDetails} />
  {/if}
</div>

{#if app.dialog}
  <Ask {...app.dialog} />
{/if}

<div class="toasts" role="status">
  {#if app.toast}
    <div class="toast">
      <span>{app.toast.text}</span>
      {#if app.toast.undo}
        <button class="link" onclick={() => { const { undo } = app.toast; app.toast = null; undo(); }}>Undo</button>
      {/if}
    </div>
  {/if}
</div>

<style>
  .banner { background: var(--solid-red); color: #fff; padding: 10px 16px; font-weight: 600; }
  .shell { display: grid; grid-template-columns: 260px 1fr; height: 100dvh; }
  .shell.inspecting { grid-template-columns: 260px 1fr 330px; }

  .sidebar { background: var(--bg); padding: 14px 10px; overflow-y: auto; display: flex; flex-direction: column; gap: 14px; border-right: .5px solid var(--separator); }
  .sidebar-heading { font: 600 13px var(--display); color: var(--secondary); margin: 6px 10px -8px; }
  .phone-title { display: none; }
  .views { display: flex; flex-direction: column; gap: 1px; }
  .foot { margin-top: auto; padding-top: 10px; }
  .list-row { display: flex; align-items: center; gap: 10px; border-radius: 9px; padding: 5px 10px; min-height: 36px; color: inherit; text-decoration: none; }
  .list-row:hover { background: var(--fill); }
  .list-row[aria-current] { background: var(--selected); font-weight: 600; }
  .dot { width: 24px; height: 24px; border-radius: 50%; flex: none; display: grid; place-items: center; color: #fff; }
  .plain-icon { width: 24px; display: grid; place-items: center; color: var(--secondary); }
  .list-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .list-count { color: var(--secondary); font-weight: 400; }

  .main { background: var(--card); overflow-y: auto; padding: 18px 28px 80px; }
  .main > :global(*) { max-width: 760px; margin-inline: auto; }
  .main-head { display: flex; align-items: baseline; gap: 12px; margin-bottom: 8px; }
  .main-head h1 { font: 700 32px/1.15 var(--display); margin: 0; flex: 1; letter-spacing: -.01em; overflow-wrap: anywhere; }
  .head-count { font: 500 24px var(--display); color: var(--secondary); }
  .back { display: none; }
  .bucket { font: 700 17px var(--display); margin: 22px 0 4px; }
  .bucket.overdue { color: var(--late); }
  .quiet:is(p) { margin-block: 14px 0; color: var(--secondary); }
  .tasks { list-style: none; margin: 0; padding: 0; }
  .empty { color: var(--secondary); text-align: center; padding-top: 12vh; }
  .empty p { margin: 2px 0; }
  .empty-title { color: var(--label); font: 600 17px var(--display); }
  .head-search { display: none; order: 3; flex-basis: 100%; }
  .toasts { position: fixed; left: 50%; bottom: calc(20px + env(safe-area-inset-bottom)); transform: translateX(-50%); z-index: 20; }
  .toast {
    display: flex; align-items: center; gap: 12px; padding: 4px 10px 4px 18px; min-height: 44px; border-radius: 22px;
    background: var(--label); color: var(--card); box-shadow: 0 4px 16px rgba(0,0,0,.25);
  }
  .toast .link { color: var(--card); font-weight: 700; text-decoration: underline; }
  @media (prefers-reduced-motion: no-preference) { .toast { animation: toast-in .2s ease-out; } }
  @keyframes toast-in { from { opacity: 0; translate: 0 8px; } }
  .new { display: flex; align-items: center; gap: 12px; padding: 4px 12px; border-radius: 10px; background: var(--fill); }
  .new:focus-within { outline: 3px solid var(--focus); outline-offset: 1px; }
  .new-circle { width: 18px; height: 18px; border-radius: 50%; border: 1.5px dashed var(--control); flex: none; }
  .new input { flex: 1; min-width: 0; border: 0; background: none; padding: 6px 0; min-height: 40px; outline: none; }
  .new input::placeholder { color: var(--secondary); opacity: 1; }

  @media (max-width: 860px) {
    .shell, .shell.inspecting { grid-template-columns: 1fr; }
    .main { display: none; padding: calc(10px + env(safe-area-inset-top)) calc(16px + env(safe-area-inset-right)) calc(80px + env(safe-area-inset-bottom)) calc(16px + env(safe-area-inset-left)); }
    .sidebar { padding: calc(14px + env(safe-area-inset-top)) calc(12px + env(safe-area-inset-right)) calc(14px + env(safe-area-inset-bottom)) calc(12px + env(safe-area-inset-left)); }
    .list-row { min-height: 44px; }
    .phone-title { display: block; font: 700 32px/1.15 var(--display); margin: 4px 10px 0; }
    .head-search { display: block; }
    .shell.main-open .sidebar { display: none; }
    .shell.main-open .main { display: block; }
    .back { display: inline-flex; align-items: center; padding-left: 0; margin-left: -4px; }
    .main-head { flex-wrap: wrap; }
    .main-head h1 { flex-basis: 100%; order: 2; }
    .head-count { margin-left: auto; }
  }
</style>
