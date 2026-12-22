<script>
  import { app, focusGoals } from '../lib/app.svelte.js';
  import Icon from './Icon.svelte';

  let { compact = false } = $props();
  const art = import.meta.glob('../../../art/award-*.svg', { eager: true, query: '?url', import: 'default' });
  const awardArt = (id) => art[`../../../art/award-${id}.svg`];
  const dayDate = (day) => new Date(day * 86400000);
  const weekday = new Intl.DateTimeFormat(undefined, { weekday: 'short', timeZone: 'UTC' });
  const date = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' });
  const progress = $derived(app.progress);
  const tasksLeft = $derived(Math.max(0, app.goals.tasks - (progress?.today_tasks ?? 0)));
  const remaining = $derived(progress?.goal_met_today ? 'Rings closed' : tasksLeft > 0
    ? `${tasksLeft} more ${tasksLeft === 1 ? 'task' : 'tasks'} today`
    : `${app.goals.minutes - (progress?.today_minutes ?? 0)} more minutes of focus`);
  const percent = (value, target) => `${Math.min(100, 100 * value / target)}%`;
  const taskUnit = $derived(app.goals.tasks === 1 ? 'task' : 'tasks');
</script>

{#snippet rings()}
  <div class="rings" aria-hidden="true">
    <span class="ring tasks" style:--closed={percent(progress.today_tasks, app.goals.tasks)}></span>
    {#if app.goals.minutes > 0}
      <span class="ring focus" style:--closed={percent(progress.today_minutes, app.goals.minutes)}></span>
    {/if}
  </div>
{/snippet}

{#if progress && compact}
  <a class="summary" href="#progress">
    {@render rings()}
    <span class="numbers">
      <strong>{remaining}</strong>
      <span>{progress.today_tasks}/{app.goals.tasks} {taskUnit}{app.goals.minutes ? ` · ${progress.today_minutes}/${app.goals.minutes} min` : ''}</span>
    </span>
    <span class="streak-count" class:active={progress.active_today}>{progress.streak}-day streak</span>
  </a>
{:else if progress}
  <div class="detail">
    <section aria-label="Today's progress" class="today">
      {@render rings()}
      <div class="numbers">
        <h2>{remaining}</h2>
        <span>{progress.today_tasks} of {app.goals.tasks} {taskUnit}</span>
        {#if app.goals.minutes > 0}
          <span>{progress.today_minutes} of {app.goals.minutes} minutes of focus</span>
        {/if}
      </div>
    </section>

    <section aria-labelledby="streak-heading">
      <h2 id="streak-heading">{progress.streak}-day streak</h2>
      <p class="secondary">{progress.active_today ? 'Done for today.' : 'Finish a task or log study time to make today count.'}</p>
      <ul class="week" aria-label="Last seven days">
        {#each progress.week as day (day.day)}
          <li aria-label={`${weekday.format(dayDate(day.day))}, ${day.tasks} tasks, ${day.minutes} minutes${day.frozen ? ', streak freeze' : ''}${day.goal_met ? ', rings closed' : ''}`}>
            <span aria-hidden="true">{weekday.format(dayDate(day.day))}</span>
            <span aria-hidden="true" class="day" class:active={day.active} class:frozen={day.frozen} class:met={day.goal_met}>
              {#if day.active || day.goal_met}<Icon name="check" size={16} />{:else if day.frozen}–{/if}
            </span>
          </li>
        {/each}
      </ul>
      <dl>
        <div><dt>Best streak</dt><dd>{progress.best_streak} {progress.best_streak === 1 ? 'day' : 'days'}</dd></div>
        <div><dt>Streak freezes</dt><dd>{progress.freezes} of 2</dd></div>
      </dl>
    </section>

    <section aria-labelledby="goals-heading">
      <h2 id="goals-heading">Daily goals</h2>
      <div class="group goals">
        <div class="row">
          <label for="goal-tasks">Tasks</label>
          <select id="goal-tasks" value={app.goals.tasks} onchange={(e) => app.setGoals({ ...app.goals, tasks: e.currentTarget.value })}>
            {#each Array.from({ length: 12 }, (_, i) => i + 1) as tasks}<option value={tasks}>{tasks}</option>{/each}
          </select>
        </div>
        <div class="row">
          <label for="goal-focus">Focus</label>
          <select id="goal-focus" value={app.goals.minutes} onchange={(e) => app.setGoals({ ...app.goals, minutes: e.currentTarget.value })}>
            {#each focusGoals as minutes}<option value={minutes}>{minutes ? `${minutes} min` : 'Off'}</option>{/each}
          </select>
        </div>
      </div>
    </section>

    <section aria-labelledby="awards-heading">
      <h2 id="awards-heading">Awards</h2>
      <p class="secondary">{progress.awards.filter((award) => award.earned_day !== null).length} of {progress.awards.length} earned</p>
      <ul class="awards">
        {#each progress.awards as award (award.id)}
          <li>
            <img src={awardArt(award.id)} class:locked={award.earned_day === null} alt="" width="76" height="76" loading="lazy" />
            <strong>{award.title}</strong>
            {#if award.earned_day !== null}
              <span class="secondary">{date.format(dayDate(award.earned_day))}</span>
            {:else}
              <progress value={award.progress} max="1" aria-label={`${award.title}. ${award.detail}`}></progress>
            {/if}
          </li>
        {/each}
      </ul>
    </section>
  </div>
{/if}

<style>
  .summary { width: 100%; display: flex; align-items: center; gap: 12px; color: inherit; text-decoration: none;
    border-radius: 12px; background: var(--bg); padding: 10px 12px; margin-block: 28px 0; }
  .summary:hover { background: var(--fill); }
  .numbers { display: grid; gap: 2px; flex: 1; }
  .numbers > span, .secondary { color: var(--secondary); }
  .streak-count { font-size: 13px; font-weight: 650; color: var(--secondary); text-align: right; }
  .streak-count.active { color: var(--label); }
  .rings { position: relative; width: 42px; aspect-ratio: 1; flex: none; }
  .ring { --color: var(--orange); position: absolute; inset: 0; border-radius: 50%;
    background: conic-gradient(var(--color) var(--closed), color-mix(in srgb, var(--color) 21%, transparent) 0);
    mask: radial-gradient(farthest-side, transparent 66%, #000 68%); }
  .ring.focus { --color: var(--cyan); inset: 21%; mask: radial-gradient(farthest-side, transparent 43%, #000 46%); }
  .detail { display: grid; gap: 22px; }
  .detail section + section { border-top: .5px solid var(--separator); padding-top: 18px; }
  .detail h2 { font: 700 20px var(--display); margin: 0 0 4px; }
  .detail p { margin: 0 0 12px; }
  .today { display: flex; align-items: center; gap: 20px; padding-block: 14px 0; }
  .today .rings { width: clamp(68px, 17vw, 110px); }
  .week, .awards { list-style: none; padding: 0; margin: 10px 0 0; }
  .week { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; max-width: 380px; }
  .week li { display: grid; justify-items: center; gap: 4px; color: var(--secondary); font-size: 12px; }
  .day { display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%; background: var(--fill); }
  .day.met { outline: 2px solid var(--orange); outline-offset: 2px; }
  .day.active { background: var(--orange); color: #241600; }
  .day.frozen { color: var(--label); background: color-mix(in srgb, var(--cyan) 30%, transparent); }
  dl { display: grid; gap: 6px; margin: 14px 0 0; }
  dl div { display: flex; justify-content: space-between; gap: 8px; }
  dd { margin: 0; color: var(--secondary); }
  .goals { background: var(--bg); margin-top: 10px; }
  .awards { display: flex; flex-wrap: wrap; justify-content: center; gap: 18px 10px; max-width: 580px; margin-inline: auto; }
  .awards li { flex: 0 0 min(108px, (100% - 20px) / 3); display: grid; justify-items: center;
    align-content: start; gap: 5px; text-align: center; font-size: 13px; }
  .awards .secondary { font-size: 12px; }
  .awards img.locked { filter: grayscale(1); opacity: .42; }
  .awards progress { width: 48px; height: 8px; accent-color: var(--gray); }
  @media (max-width: 380px) { .summary { gap: 8px; } .summary .streak-count { max-width: 60px; } }
</style>
