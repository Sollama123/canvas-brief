<script>
  import { app } from '../lib/app.svelte.js';

  let { compact = false } = $props();
  let note = $state('');

  async function pick(e) {
    const file = e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (file) note = app.importCanvas(await file.text());
  }
</script>

<div class="import" class:compact>
  <h2>{compact ? 'Canvas' : 'Bring in your Canvas deadlines'}</h2>
  <p>In Canvas, open Calendar, choose <b>Calendar Feed</b> and open the link to download a file ending in .ics. Then pick it here. It is read in this browser and not uploaded.</p>
  <label class="button">Choose .ics file<input class="sr-only" type="file" accept=".ics,text/calendar" onchange={pick} /></label>
  <p class="note" role="status">{note}</p>
  {#if compact}
    <p class="small">Pick a newer file at any time: moved dates are updated, and work you finished or deleted stays that way. The feed does not say what you handed in, so work that was already past due is left out.</p>
  {/if}
</div>

<style>
  .import { border: .5px solid var(--separator); border-radius: 14px; padding: 18px; margin: 18px 0; }
  h2 { font: 700 17px var(--display); margin: 0 0 4px; }
  p { margin: 0 0 12px; color: var(--secondary); max-width: 60ch; }
  .note { margin: 10px 0 0; color: var(--label); }
  .note:empty { display: none; }
  .small { font-size: 13px; margin: 12px 0 0; }
  .button:focus-within { outline: 3px solid var(--focus); outline-offset: 2px; }
</style>
