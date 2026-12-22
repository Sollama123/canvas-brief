<script>
  import { app } from '../lib/app.svelte.js';
  import { format, hasTime } from '../lib/due.js';

  let { task, onclose } = $props();

  const REPEAT = [['', 'Never'], ['daily', 'Daily'], ['weekdays', 'Weekdays'], ['weekly', 'Weekly'], ['biweekly', 'Every 2 Weeks'], ['monthly', 'Monthly']];
  const PRIORITY = [[0, 'None'], [1, 'Low'], [2, 'Medium'], [3, 'High']];

  const QUICK = [['Today', 0], ['Tomorrow', 1], ['Weekend', 'weekend'], ['Next Week', 7], ['None', null]];
  function quick(to) {
    if (to === null) return null;
    const d = new Date();
    d.setDate(d.getDate() + (to === 'weekend' ? (d.getDay() ? 6 - d.getDay() : 0) : to));
    return format(d, false);
  }
  const set = (patch) => app.update({ ...task, ...patch });
  const day = $derived(task.due?.slice(0, 10) ?? '');
  const time = $derived(hasTime(task.due) ? task.due.slice(11, 16) : '');
  const estimate = $derived(app.tasks && app.estimate(task.id));

  const link = $derived(app.refs.get(task.ref_id)?.url);

  // On a phone the details cover the list, so the keyboard and screen reader move with them.
  function focusOnPhone(node) {
    if (matchMedia('(max-width: 860px)').matches) node.focus();
  }

  function setDay(value) {
    if (value && value < '2000') return; // a year still being typed
    set({ due: value ? (time ? `${value}T${time}` : value) : null });
  }
  function setTime(value) {
    const d = day || format(new Date(), false);
    set({ due: value ? `${d}T${value}` : d });
  }
  async function setList(e) {
    const el = e.currentTarget;
    if (el.value !== '__new') return set({ list: el.value });
    const name = await app.ask({ title: 'New list', value: '', action: 'Move here' });
    if (name) set({ list: name });
    else el.value = task.list;
  }
  function remove() {
    app.remove(task);
    onclose();
  }
  const mins = (m) => (m >= 60 ? `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}` : `${m} min`);
</script>

<aside class="inspector" aria-label="Task details">
  <header>
    <button class="link" onclick={onclose} use:focusOnPhone>Done</button>
  </header>

  <div class="group">
    <input class="title" value={task.title} aria-label="Title"
           onchange={(e) => {
             const v = e.currentTarget.value.trim();
             if (v) set({ title: v }); else e.currentTarget.value = task.title;
           }} />
    <textarea class="notes" placeholder="Notes" value={task.notes} aria-label="Notes"
              onchange={(e) => set({ notes: e.currentTarget.value })}></textarea>
  </div>

  {#if link}<a class="button" href={link} target="_blank" rel="noreferrer">Open in Canvas</a>{/if}

  {#if task.status === 'open'}
    <div class="chips quick" role="group" aria-label="Due">
      {#each QUICK as [name, to]}
        <button class="chip" class:on={name === 'None' ? !task.due : task.due?.slice(0, 10) === quick(to)}
                aria-pressed={name === 'None' ? !task.due : task.due?.slice(0, 10) === quick(to)}
                onclick={() => set({ due: to === null ? null : hasTime(task.due) ? `${quick(to)}${task.due.slice(10)}` : quick(to) })}>{name}</button>
      {/each}
    </div>
  {/if}

  <h3 class="section-title">Details</h3>
  <div class="group">
    <div class="row"><span class="label">Date</span>
      <input type="date" value={day} onchange={(e) => setDay(e.currentTarget.value)} aria-label="Due date" /></div>
    <div class="row"><span class="label">Time</span>
      <input type="time" value={time} onchange={(e) => setTime(e.currentTarget.value)} aria-label="Due time" /></div>
    <div class="row"><span class="label">Repeat</span>
      <select value={task.recurrence ?? ''} onchange={(e) => set({ recurrence: e.currentTarget.value || null })} aria-label="Repeat">
        {#each REPEAT as [value, name]}<option {value}>{name}</option>{/each}
      </select></div>
    <div class="row"><span class="label">Priority</span>
      <div class="seg" role="group" aria-label="Priority">
        {#each PRIORITY as [value, name]}
          <button class:on={task.priority === value} aria-pressed={task.priority === value} aria-label={name}
                  onclick={() => set({ priority: value })}>{value ? '!'.repeat(value) : 'None'}</button>
        {/each}
      </div></div>
    <div class="row"><span class="label">List</span>
      <select value={task.list} onchange={setList} aria-label="List">
        {#each app.lists.includes(task.list) ? app.lists : [...app.lists, task.list] as name}<option value={name}>{name}</option>{/each}
        <option value="__new">New List…</option>
      </select></div>
  </div>

  <h3 class="section-title">Study Time</h3>
  <div class="group">
    {#if estimate}
      <div class="row"><span class="label">Left</span><span class="value">{mins(estimate.remaining_minutes)}</span></div>
      <div class="row"><span class="label">Logged</span><span class="value">{mins(estimate.logged_minutes)}</span></div>
    {/if}
    <div class="row chips">
      {#each [15, 30, 60] as m}
        <button class="link" onclick={() => app.logStudy(task.id, m)}>+{m} min</button>
      {/each}
    </div>
  </div>
  <p class="footnote">
    {estimate?.learned_from ? `Learned from ${estimate.learned_from} finished task${estimate.learned_from === 1 ? '' : 's'} with logged time.` : 'Log time as you work; finished tasks teach the estimate.'}
  </p>

  <div class="group">
    <button class="link danger delete" onclick={remove}>Delete Task</button>
  </div>
</aside>

<style>
  .inspector { background: var(--bg); border-left: .5px solid var(--separator); overflow-y: auto; padding: 8px 14px 40px; }
  header { display: flex; justify-content: flex-end; position: sticky; top: 0; background: var(--bg); z-index: 1; }
  .quick { flex-wrap: wrap; padding: 4px 0; gap: 6px; }
  .chip { border: 0; background: var(--fill); color: var(--link); border-radius: 16px; padding: 6px 12px; min-height: 32px; }
  .chip.on { background: var(--solid); color: #fff; }
  .seg { display: flex; background: var(--fill); border-radius: 8px; padding: 2px; gap: 2px; }
  .seg button { border: 0; background: none; border-radius: 6px; padding: 4px 10px; min-width: 40px; font-weight: 600; }
  .seg button.on { background: var(--card); box-shadow: 0 1px 2px rgba(0,0,0,.2); }
  .title { width: 100%; border: 0; background: none; font: 600 17px var(--display); padding: 12px 14px; }
  .notes { width: 100%; border: 0; background: none; padding: 10px 14px; min-height: 80px; resize: vertical; }
  .title:focus-visible, .notes:focus-visible { outline-offset: -3px; border-radius: 12px; }
  .button { display: block; text-align: center; margin: 0 0 8px; }
  .value { color: var(--secondary); }
  .chips { display: flex; gap: 4px; padding: 0 10px; border: 0; }
  .delete { width: 100%; text-align: center; }
  .group { margin-bottom: 4px; }
  @media (max-width: 860px) {
    .inspector { position: fixed; inset: 0; z-index: 10; border: 0;
      padding: calc(8px + env(safe-area-inset-top)) calc(14px + env(safe-area-inset-right)) calc(40px + env(safe-area-inset-bottom)) calc(14px + env(safe-area-inset-left)); }
    header { padding-top: 0; }
  }
</style>
