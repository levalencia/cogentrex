<script lang="ts">
  import { Sparkles } from 'lucide-svelte';
  import type { ExecutionMode } from '$lib/types';
  import SkillPicker from '$lib/components/SkillPicker.svelte';
  import ProjectChip from '$lib/components/ProjectChip.svelte';

  let {
    onSend = (_msg: string, _image?: string, _skillIds?: string[]) => {},
    onCancel = () => {},
    disabled = false,
    streaming = false,
    executionMode = $bindable<ExecutionMode>('auto'),
    projectId = 'default',
    onProjectChange = (_projectId: string) => {},
  }: {
    onSend?: (msg: string, image?: string, skillIds?: string[]) => void;
    onCancel?: () => void;
    disabled?: boolean;
    streaming?: boolean;
    executionMode?: ExecutionMode;
    projectId?: string;
    onProjectChange?: (projectId: string) => void;
  } = $props();

  // Skills the user chose for the NEXT message only. They belong to a project, so changing the
  // project drops them, and sending the message clears them.
  let chosenSkills = $state<string[]>([]);
  let pickerOpen = $state(false);
  // svelte-ignore state_referenced_locally -- the starting project is a one-time snapshot on purpose
  let lastProject = projectId;
  $effect(() => {
    if (projectId !== lastProject) {
      lastProject = projectId;
      chosenSkills = [];
      pickerOpen = false;
    }
  });
  let text = $state(''); let image = $state(''); let preview = $state(''); let textarea: HTMLTextAreaElement; let picker: HTMLInputElement;
  function send() { const value = text.trim(); if ((!value && !image) || disabled) return; onSend(value || 'Describe this image', image || undefined, [...chosenSkills]); chosenSkills = []; text = ''; image = ''; preview = ''; }
  function keydown(e: KeyboardEvent) { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }
  function resize(e: Event) { const el = e.currentTarget as HTMLTextAreaElement; el.style.height = 'auto'; el.style.height = `${Math.min(el.scrollHeight, 160)}px`; }
  const allowedImages = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif']);
  function file(e: Event) { const f = (e.currentTarget as HTMLInputElement).files?.[0]; if (!f || !allowedImages.has(f.type) || f.size > 5 * 1024 * 1024) return; const r = new FileReader(); r.onload = () => { preview = String(r.result); image = preview; }; r.readAsDataURL(f); }
</script>
<div class="composer-wrap">
  <fieldset class="execution-mode" disabled={streaming}>
    <legend>Execution mode</legend>
    {#each ['auto', 'single', 'team'] as mode}
      <label class:active={executionMode === mode}>
        <input
          type="radio"
          name="execution-mode"
          value={mode}
          bind:group={executionMode}
          disabled={streaming}
          title={mode === 'auto' ? 'Cogentrex chooses Single or Team' : mode === 'single' ? 'Use one governed agent' : 'Use bounded specialist agents'}
        />
        {mode[0].toUpperCase() + mode.slice(1)}
      </label>
    {/each}
  </fieldset>
  {#if preview}<div class="preview"><img src={preview} alt="Selected upload"><button aria-label="Remove image" onclick={() => { preview = ''; image = ''; }}>×</button></div>{/if}
  <div class="composer-tools" role="group" aria-label="Context for this message">
    <ProjectChip value={projectId} onChange={onProjectChange} disabled={disabled || streaming} />
    <button
      type="button"
      class="skills-chip"
      class:active={chosenSkills.length > 0}
      aria-label={chosenSkills.length > 0 ? `Skills (${chosenSkills.length})` : 'Skills'}
      title="Choose skills for this message"
      disabled={disabled || streaming}
      onclick={() => (pickerOpen = true)}
    >
      <Sparkles size={14} aria-hidden="true" />
      <span>Skills{chosenSkills.length > 0 ? ` (${chosenSkills.length})` : ''}</span>
    </button>
  </div>
  <div class="composer">
    <textarea bind:this={textarea} bind:value={text} onkeydown={keydown} oninput={resize} rows="1" placeholder="Ask about a run, test a prompt, or investigate a failure…" aria-label="Message" {disabled}></textarea>
    <input bind:this={picker} type="file" accept="image/png,image/jpeg,image/webp,image/gif" onchange={file} hidden>
    <button class="icon-button" aria-label="Attach image" onclick={() => picker.click()} disabled={disabled} title="Attach image">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21.4 11.6 12 21a6 6 0 0 1-8.5-8.5l10-10a4 4 0 1 1 5.7 5.7l-10 10a2 2 0 0 1-2.9-2.8l9.3-9.3"/></svg>
    </button>
    {#if streaming}<button class="stop-button" onclick={onCancel} aria-label="Stop response"><span></span> Stop</button>
    {:else}<button class="primary send" onclick={send} disabled={disabled || (!text.trim() && !image)}>Send</button>{/if}
  </div>
  <p class="composer-hint">Enter to send · Shift + Enter for a new line</p>
</div>
{#if pickerOpen}
  <SkillPicker
    {projectId}
    selected={chosenSkills}
    onApply={(ids) => {
      chosenSkills = ids;
      pickerOpen = false;
    }}
    onClose={() => (pickerOpen = false)}
  />
{/if}

<style>
  .execution-mode { display: flex; align-items: center; gap: .35rem; margin: 0 0 .5rem; padding: 0; border: 0; }
  .execution-mode legend { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
  .execution-mode label { min-height: 40px; display: inline-flex; align-items: center; border: 1px solid var(--border); border-radius: 999px; background: var(--panel-2); color: var(--muted); padding: .4rem .8rem; font-size: .72rem; font-weight: 700; text-transform: capitalize; cursor: pointer; }
  .execution-mode label.active { border-color: var(--accent); background: var(--accent-glow); color: var(--accent); }
  .execution-mode input { position: absolute; width: 1px; height: 1px; opacity: 0; }
  .execution-mode label:has(input:focus-visible) { outline: 2px solid var(--accent); outline-offset: 2px; }
  .execution-mode label:has(input:disabled) { cursor: not-allowed; opacity: .55; }
  .composer-tools { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; margin: 0 0 .5rem; }
  .skills-chip { display: inline-flex; align-items: center; gap: .35rem; min-height: 40px; padding: .4rem .75rem; border: 1px solid var(--border); border-radius: 999px; background: var(--panel-2); color: var(--muted); font-size: .76rem; font-weight: 700; cursor: pointer; }
  .skills-chip.active { border-color: var(--accent); background: var(--accent-glow); color: var(--accent); }
  .skills-chip:disabled { cursor: not-allowed; opacity: .55; }
</style>
