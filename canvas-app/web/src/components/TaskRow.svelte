<script>
  import { slide } from 'svelte/transition';
  import { app } from '../lib/app.svelte.js';
  import { isOverdue, label, listColor } from '../lib/due.js';
  import Icon from './Icon.svelte';

  let { task, selected = false, showList = true, onselect } = $props();
  const done = $derived(task.status === 'done');
  const color = $derived(listColor(task.list));
  const due = $derived(label(task.due, app.now));
  const ms = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 180;
  const marks = $derived('!'.repeat(task.priority >= 3 ? 3 : task.priority));
</script>

<li class:selected class:done out:slide={{ duration: ms }}>
  <button class="check" class:on={done} style:--c={color} role="checkbox" aria-checked={done}
          aria-label={done ? `Mark “${task.title}” as not done` : `Complete “${task.title}”`}
          onclick={() => app.toggle(task)}></button>
  <button class="body plain" onclick={onselect} aria-current={selected} data-task={task.id}>
    <span class="title">{#if marks}<span class="marks" aria-label="priority {task.priority}">{marks}</span> {/if}{task.title}</span>
    {#if task.notes}<span class="notes">{task.notes}</span>{/if}
    {#if showList || due || task.recurrence}
      <span class="meta">
        {#if showList}<span class="list" style:--c={color}>{task.list}</span>{/if}
        {#if due}<span class:late={!done && isOverdue(task.due, app.now)}>{due}</span>{/if}
        {#if task.recurrence}<span class="repeat"><Icon name="repeat" size={13} /><span class="sr-only">repeats {task.recurrence}</span></span>{/if}
        {#if task.ref_id}<span>{app.refs.get(task.ref_id)?.source === 'canvas' ? 'Canvas' : 'Linked'}</span>{/if}
      </span>
    {/if}
  </button>
</li>

<style>
  li { content-visibility: auto; contain-intrinsic-size: auto 56px; display: flex; align-items: flex-start; gap: 12px; padding: 9px 0 9px 2px; border-bottom: .5px solid var(--separator); }
  li.selected { background: var(--selected); border-radius: 10px; margin: 0 -8px; padding-left: 10px; padding-right: 8px; }
  .check {
    width: 22px; height: 22px; border-radius: 50%; flex: none; margin-top: 1px; padding: 0;
    border: 1.5px solid var(--control); background: none; position: relative; transition: border-color .15s;
  }
  .check::before { content: ''; position: absolute; inset: -11px; } /* 44pt hit area */
  .check:hover { border-color: var(--c); }
  .check.on { border-color: var(--c); }
  .check.on::after { content: ''; position: absolute; inset: 3px; border-radius: 50%; background: var(--c); }
  .check:active::after { content: ''; position: absolute; inset: 3px; border-radius: 50%; background: var(--c); opacity: .5; }
  @media (prefers-reduced-motion: no-preference) { .check.on::after { animation: pop .2s ease-out; } }
  @keyframes pop { from { transform: scale(.3); } to { transform: scale(1); } }
  .body { flex: 1; display: flex; flex-direction: column; gap: 2px; min-height: 26px; min-width: 0; }
  .title { overflow-wrap: anywhere; }
  .done .title { color: var(--secondary); }
  .marks { color: var(--link); font-weight: 700; margin-right: .3em; }
  .notes { color: var(--secondary); font-size: 13px; white-space: pre-line; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .meta { display: flex; flex-wrap: wrap; gap: 0 8px; font-size: 13px; color: var(--secondary); }
  .meta > * + *::before { content: '·'; margin-right: 8px; color: var(--tertiary); }
  .list { color: var(--c); color: color-mix(in srgb, var(--c) 55%, var(--label)); }
  .repeat { display: inline-flex; align-items: center; }
  .meta > .late { color: var(--late); }
</style>
