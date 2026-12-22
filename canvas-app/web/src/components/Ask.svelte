<script>
  import { untrack } from 'svelte';
  import { app } from '../lib/app.svelte.js';

  // One dialog for every question: a name to type, or a yes to something that cannot be undone.
  let { title, text = '', value, action, danger = false, done } = $props();
  const typing = untrack(() => value !== undefined);
  let draft = $state(untrack(() => value ?? ''));
  let answer = null;

  const show = (node) => {
    node.showModal();
    node.querySelector('input')?.select(); // typing replaces the old name
  };
  function submit() {
    answer = typing ? draft.trim() || null : true;
  }
  function close() {
    done(answer); // before the props go away with the dialog
    app.dialog = null;
  }
</script>

<dialog use:show onclose={close} aria-labelledby="ask-title">
  <form method="dialog" onsubmit={submit}>
    <h2 id="ask-title">{title}</h2>
    {#if text}<p>{text}</p>{/if}
    {#if typing}<input class="field" bind:value={draft} aria-labelledby="ask-title" />{/if}
    <div class="buttons">
      <button type="button" class="button quiet" onclick={(e) => e.currentTarget.closest('dialog').close()}>Cancel</button>
      <button class="button" class:danger>{action}</button>
    </div>
  </form>
</dialog>

<style>
  dialog { border: 0; border-radius: 14px; padding: 20px; width: min(360px, calc(100vw - 32px)); background: var(--raised); color: var(--label); box-shadow: 0 12px 40px rgba(0,0,0,.3); }
  dialog::backdrop { background: rgba(0,0,0,.35); }
  h2 { font: 700 17px/1.3 var(--display); margin: 0 0 6px; }
  p { margin: 0 0 14px; color: var(--secondary); }
  .buttons { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
</style>
