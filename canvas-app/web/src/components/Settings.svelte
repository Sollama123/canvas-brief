<script>
  import { app } from '../lib/app.svelte.js';

  let note = $state('');

  function download(text, type, name) {
    const url = URL.createObjectURL(new Blob([text], { type }));
    Object.assign(document.createElement('a'), { href: url, download: name }).click();
    URL.revokeObjectURL(url);
  }

  const exportMarkdown = () => download(app.exportMarkdown(), 'text/markdown', 'Canvas App tasks.md');
  const backup = () => download(app.backup(), 'application/json', 'canvas-app-backup.json');

  async function restore(e) {
    const file = e.currentTarget.files[0];
    e.currentTarget.value = ''; // so the same file can be picked again
    if (!file) return;
    const ok = await app.ask({ title: 'Replace what is here?', text: `Everything in this browser is replaced with “${file.name}”.`, action: 'Replace', danger: true });
    if (!ok) return;
    try {
      await app.restore(await file.text());
      note = 'Backup restored.';
    } catch {
      note = 'That file is not a Canvas App backup. Nothing was changed.';
    }
  }

  async function erase() {
    const ok = await app.ask({ title: 'Erase everything?', text: 'All tasks, lists and progress in this browser are deleted, and so is the key that unlocks them. This cannot be undone.', action: 'Erase', danger: true });
    if (ok) app.eraseEverything();
  }
</script>

<h2 class="section-title">Your data</h2>
<div class="group">
  <button class="link wide" onclick={backup}>Save a backup</button>
  <label class="link wide file">Restore a backup<input class="sr-only" type="file" accept=".json,application/json" onchange={restore} /></label>
  <button class="link wide" onclick={exportMarkdown}>Export as Markdown</button>
  <button class="link danger wide" onclick={erase}>Erase everything</button>
</div>
<p class="footnote" role="status">{note}</p>
<p class="footnote">
  Your tasks live only in this browser. There is no account and no sync, and nothing is sent anywhere.
  {#if !app.kept}This browser may clear them by itself when space runs low or after some time without a visit, so save a backup now and then.{/if}
  A backup file is not encrypted.
</p>

<h2 class="section-title">Privacy</h2>
<p class="footnote">In this browser your tasks are encrypted (AES-256-GCM) with a key that scripts can use but not read. That protects a copied profile folder, not a computer someone else can unlock. Voice and AI exist only in the iPhone, iPad and Mac app, because a browser cannot hide names, courses and grades as reliably.</p>

<style>
  .group { background: var(--bg); }
  .wide { width: 100%; text-align: left; padding-inline: 14px; }
  .file { display: flex; align-items: center; cursor: pointer; }
  .file:focus-within { outline: 3px solid var(--focus); outline-offset: -3px; }
</style>
