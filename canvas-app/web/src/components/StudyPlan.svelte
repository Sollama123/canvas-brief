<script>
  import { app } from '../lib/app.svelte.js';
  import { listColor } from '../lib/due.js';
  import { buildIcs } from '../lib/ics.js';

  const plan = $derived(app.tasks && app.plan());
  const days = $derived.by(() => {
    const out = new Map();
    for (const b of plan.blocks) {
      const d = new Date(b.start * 1000);
      const key = d.toDateString();
      if (!out.has(key)) out.set(key, { label: dayLabel(d), blocks: [] });
      out.get(key).blocks.push(b);
    }
    return [...out.values()];
  });
  // Logged time lowers the task's remaining estimate, so the plan re-fits itself and the block shrinks or goes.
  // Never log past the estimate: the 15 min floor on open tasks would otherwise keep adding time.
  const unlogged = (b) => { const e = app.estimate(b.item_id); return e ? Math.max(0, e.total_minutes - e.logged_minutes) : Infinity; };
  const mins = (b) => Math.min(Math.max(1, Math.round((b.end - b.start) / 60)), unlogged(b));
  const log = (b) => app.logStudy(b.item_id, mins(b));
  const colorOf = (id) => listColor(app.tasks.find((t) => t.id === id)?.list ?? 'Inbox');
  const TIME = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
  const clock = (t) => TIME.format(t * 1000);

  function download() {
    const url = URL.createObjectURL(new Blob([buildIcs(plan.blocks)], { type: 'text/calendar' }));
    Object.assign(document.createElement('a'), { href: url, download: 'study-plan.ics' }).click();
    URL.revokeObjectURL(url);
  }

  function dayLabel(d) {
    const today = new Date();
    const n = Math.round((new Date(d.toDateString()) - new Date(today.toDateString())) / 86400000);
    return n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : d.toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
  }
</script>

<p class="footnote intro">School work due in the next two weeks, fitted into 4–9 PM each evening, earliest deadline first. It does not know your calendar, so move what clashes.</p>

{#if plan.blocks.length}
  <p class="intro"><button class="button quiet" onclick={download}>Download for your calendar (.ics)</button></p>
{/if}

{#if plan.at_risk.length}
  <h2 class="section-title risk">Won't fit before it's due</h2>
  <div class="group">
    {#each plan.at_risk as r}
      <div class="row"><span class="label">{r.title}</span><span class="risk">{r.unscheduled_minutes} min short</span></div>
    {/each}
  </div>
{/if}

{#each days as day}
  <h2 class="section-title">{day.label}</h2>
  <div class="group">
    {#each day.blocks as b}
      <div class="row">
        <span class="bar" style:background={colorOf(b.item_id)} aria-hidden="true"></span>
        <span class="label">{b.title}</span>
        <span class="time">{clock(b.start)} – {clock(b.end)}</span>
        {#if mins(b) > 0}
          <button class="link" onclick={() => log(b)} aria-label="Log {mins(b)} min on {b.title}">Log {mins(b)} min</button>
        {/if}
      </div>
    {/each}
  </div>
{:else}
  <p class="empty">No school work due in the next two weeks. Work counts as school work when it came from Canvas or its list is named like a course, for example BIO 201.</p>
{/each}

<style>
  .intro { margin: 0 0 8px; }
  .group { background: var(--bg); }
  .bar { width: 4px; align-self: stretch; border-radius: 2px; }
  .time { color: var(--secondary); font-size: 13px; white-space: nowrap; }
  .risk { color: var(--late); }
  .empty { color: var(--secondary); text-align: center; margin-top: 14vh; }
</style>
