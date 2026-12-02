<script lang="ts">
  import { AlertTriangle, CheckCircle2, FilePlus2, Loader2, Trash2 } from 'lucide-svelte';
  import { createSkill, type SkillCatalogItem } from '$lib/skills';
  import {
    MAX_REFERENCES,
    MAX_TAG_LENGTH,
    MAX_TAGS,
    splitList,
    validateFiles,
    validateName,
    validateTerms,
    type FileDraft,
  } from '$lib/skill-form';

  let { onCreated }: { onCreated: (item: SkillCatalogItem) => void } = $props();

  let name = $state('');
  let description = $state('');
  let content = $state('');
  let tags = $state('');
  let triggers = $state('');
  let negatives = $state('');
  let files = $state<FileDraft[]>([]);
  let busy = $state(false);
  let serverError = $state('');
  let done = $state('');

  const triggerList = $derived(splitList(triggers));
  const negativeList = $derived(splitList(negatives));
  const tagList = $derived(splitList(tags));

  // The first problem to show. Empty required fields are not "problems" until the user acts.
  const problem = $derived(
    validateName(name) ||
      validateTerms('Triggers', triggerList) ||
      validateTerms('Negative triggers', negativeList) ||
      validateTerms('Tags', tagList, MAX_TAGS, MAX_TAG_LENGTH) ||
      validateFiles(files),
  );
  const complete = $derived(name !== '' && description.trim() !== '' && content.trim() !== '');
  const canSubmit = $derived(complete && !problem && !busy);

  function addFile() {
    if (files.length < MAX_REFERENCES) files = [...files, { path: '', content: '' }];
  }

  function removeFile(index: number) {
    files = files.filter((_, i) => i !== index);
  }

  function reset() {
    name = description = content = tags = triggers = negatives = '';
    files = [];
  }

  async function submit() {
    if (!canSubmit) return;
    busy = true;
    serverError = '';
    done = '';
    try {
      const created = await createSkill({
        name,
        description: description.trim(),
        content,
        tags: tagList,
        triggers: triggerList,
        negative_triggers: negativeList,
        references: files.map((f) => ({ path: f.path.trim(), content: f.content })),
      });
      done = files.length
        ? `Skill "${name}" created. Its files must be reviewed before the skill can be used.`
        : `Skill "${name}" created. Enable it for a project to use it.`;
      reset();
      onCreated(created);
    } catch (cause) {
      serverError = cause instanceof Error ? cause.message : 'Could not create the skill';
    } finally {
      busy = false;
    }
  }
</script>

<form
  class="form"
  onsubmit={(event) => {
    event.preventDefault();
    void submit();
  }}
  aria-label="Create a skill"
>
  <h3>Create a skill</h3>
  <p class="intro">
    A skill is instructions the model can use when a message matches it. It can have more than one
    file: instructions plus reference files that are loaded only when needed.
  </p>

  <label>Name
    <input bind:value={name} autocomplete="off" spellcheck="false" placeholder="house-style" aria-label="Name" />
  </label>
  <label>Description
    <input bind:value={description} placeholder="What this skill is for (used to find it)" aria-label="Description" />
  </label>
  <label>Instructions
    <textarea bind:value={content} rows="6" placeholder="What the model should do when this skill is used" aria-label="Instructions"></textarea>
  </label>
  <div class="grid">
    <label>Triggers
      <input bind:value={triggers} placeholder="house style, style guide" aria-label="Triggers" />
      <small>Phrases that select this skill. Comma-separated.</small>
    </label>
    <label>Negative triggers
      <input bind:value={negatives} placeholder="ignore style" aria-label="Negative triggers" />
      <small>Phrases that must NOT select it.</small>
    </label>
    <label>Tags
      <input bind:value={tags} placeholder="writing, docs" aria-label="Tags" />
    </label>
  </div>

  <fieldset>
    <legend>Reference files</legend>
    <p class="hint">
      Optional. A skill can have more than one file, for example a checklist or a script. Files are
      loaded only when the skill is used, and a skill with files must be reviewed before it can be
      used.
    </p>
    {#each files as file, index (index)}
      <div class="file">
        <input bind:value={file.path} placeholder="references/checklist.md" aria-label="File path" spellcheck="false" />
        <textarea bind:value={file.content} rows="4" placeholder="File content" aria-label="File content"></textarea>
        <button type="button" class="ghost" onclick={() => removeFile(index)} aria-label={`Remove file ${file.path || index + 1}`}>
          <Trash2 size={14} />
        </button>
      </div>
    {/each}
    <button type="button" class="ghost" onclick={addFile} disabled={files.length >= MAX_REFERENCES} aria-label="Add reference file">
      <FilePlus2 size={14} /> Add file
    </button>
    {#if files.length > 0}<p class="note">Files are reviewed before the skill can be used.</p>{/if}
  </fieldset>

  {#if problem}
    <div class="state error" role="alert"><AlertTriangle size={15} /><span>{problem}</span></div>
  {:else if serverError}
    <div class="state error" role="alert"><AlertTriangle size={15} /><span>{serverError}</span></div>
  {:else if done}
    <div class="state ok" role="status"><CheckCircle2 size={15} /><span>{done}</span></div>
  {/if}

  <div class="actions">
    <button type="submit" class="primary" disabled={!canSubmit} aria-label={busy ? 'Creating…' : 'Create skill'}>
      {#if busy}<Loader2 size={14} class="spin" /> Creating…{:else}Create skill{/if}
    </button>
  </div>
</form>

<style>
  .form{display:grid;gap:.75rem;padding:1rem;border:1px solid var(--border);border-radius:.75rem;background:var(--panel)}
  h3{margin:0;font-size:.95rem}
  .intro,.hint,.note,small{margin:0;font-size:.76rem;color:var(--muted);line-height:1.45}
  label{display:grid;gap:.3rem;font-size:.78rem;font-weight:600;color:var(--secondary)}
  input,textarea{padding:.5rem .65rem;border-radius:.5rem;border:1px solid var(--border);background:var(--bg);color:inherit;font:inherit;font-weight:400}
  textarea{resize:vertical;min-height:5rem}
  .grid{display:grid;gap:.75rem;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr))}
  fieldset{display:grid;gap:.6rem;padding:.75rem;border:1px dashed var(--border);border-radius:.6rem}
  legend{padding:0 .4rem;font-size:.78rem;font-weight:600}
  .file{display:grid;grid-template-columns:1fr auto;gap:.4rem}
  .file textarea{grid-column:1 / 2}
  .file button{grid-row:1;grid-column:2}
  button{display:inline-flex;align-items:center;gap:.35rem;min-height:40px;padding:.4rem .85rem;border-radius:.5rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;cursor:pointer}
  button:disabled{opacity:.45;cursor:not-allowed}
  button.primary{background:var(--accent,#ff8a1f);border-color:var(--accent,#ff8a1f);color:#0d1117;font-weight:600}
  .state{display:flex;align-items:center;gap:.45rem;font-size:.82rem}
  .state.error{color:#ff7b72}
  .state.ok{color:#3fb950}
  .actions{display:flex;justify-content:flex-end}
  :global(.spin){animation:cs-spin 1s linear infinite}
  @keyframes cs-spin{to{transform:rotate(360deg)}}
</style>
