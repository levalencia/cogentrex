<script lang="ts">
  import { onMount } from 'svelte';
  import { AlertTriangle, CheckCircle2, Loader2, RotateCcw, SlidersHorizontal } from 'lucide-svelte';
  import {
    OUTPUT_LIMIT_BOUNDS_FALLBACK,
    RESPONSE_LIMIT_BOUNDS_FALLBACK,
    getRuntimeSettings,
    parseOutputLimit,
    updateRuntimeSettings,
    type RuntimeSettings,
    type RuntimeSettingsPatch,
  } from '$lib/runtime-settings';

  type Key = 'max_output_tokens' | 'max_response_chars';

  let current = $state<RuntimeSettings | null>(null);
  let drafts = $state<Record<Key, string>>({ max_output_tokens: '', max_response_chars: '' });
  let loading = $state(true);
  let saving = $state<Key | null>(null);
  let loadError = $state('');
  let errors = $state<Record<Key, string>>({ max_output_tokens: '', max_response_chars: '' });
  let saved = $state<Record<Key, boolean>>({ max_output_tokens: false, max_response_chars: false });
  let destroyed = false;

  const fmt = (n: number) => n.toLocaleString('en-US');

  // One description per limit keeps the two fields identical in behaviour.
  const view = $derived.by(() => {
    if (!current) return null;
    return {
      max_output_tokens: {
        value: current.max_output_tokens,
        source: current.source,
        default: current.default,
        bounds: current.bounds ?? OUTPUT_LIMIT_BOUNDS_FALLBACK,
        updated_by: current.updated_by,
        updated_at: current.updated_at,
      },
      max_response_chars: {
        ...current.max_response_chars,
        bounds: current.max_response_chars.bounds ?? RESPONSE_LIMIT_BOUNDS_FALLBACK,
      },
    };
  });

  function parsed(key: Key) {
    return view ? parseOutputLimit(drafts[key], view[key].bounds) : null;
  }
  const localError = (key: Key) => {
    const p = parsed(key);
    return p && !p.ok && drafts[key].trim() !== '' ? p.message : '';
  };
  const changed = (key: Key) =>
    view !== null && drafts[key].trim() !== String(view[key].value);
  const canSave = (key: Key) => saving === null && changed(key) && parsed(key)?.ok === true;

  function apply(settings: RuntimeSettings, only?: Key) {
    current = settings;
    // Refresh the saved field; leave any unsaved edit in the other one alone.
    if (!only || only === 'max_output_tokens') {
      drafts.max_output_tokens = String(settings.max_output_tokens);
    }
    if (!only || only === 'max_response_chars') {
      drafts.max_response_chars = String(settings.max_response_chars.value);
    }
  }

  async function load() {
    loading = true;
    loadError = '';
    try {
      const result = await getRuntimeSettings();
      if (!destroyed) apply(result);
    } catch (cause) {
      if (!destroyed) {
        loadError = cause instanceof Error ? cause.message : 'Runtime settings unavailable';
      }
    } finally {
      if (!destroyed) loading = false;
    }
  }

  async function save(key: Key) {
    const p = parsed(key);
    if (!p || !p.ok) return;
    saving = key;
    errors[key] = '';
    saved[key] = false;
    const patch: RuntimeSettingsPatch = { [key]: p.value };
    try {
      const result = await updateRuntimeSettings(patch);
      if (!destroyed) {
        apply(result, key);
        saved[key] = true;
      }
    } catch (cause) {
      if (!destroyed) errors[key] = cause instanceof Error ? cause.message : 'Could not save';
    } finally {
      if (!destroyed) saving = null;
    }
  }

  function useDefault(key: Key) {
    if (!view) return;
    drafts[key] = String(view[key].default);
    saved[key] = false;
  }

  function edited(key: Key) {
    saved[key] = false;
    errors[key] = '';
  }

  const fields: { key: Key; id: string; label: string; short: string; testid: string }[] = [
    {
      key: 'max_output_tokens',
      id: 'max-output-tokens',
      label: 'Max output tokens per reply',
      short: 'output limit',
      testid: 'runtime-settings-note',
    },
    {
      key: 'max_response_chars',
      id: 'max-response-chars',
      label: 'Max answer length (characters)',
      short: 'answer length',
      testid: 'response-limit-note',
    },
  ];

  onMount(() => {
    destroyed = false;
    void load();
    return () => {
      destroyed = true;
    };
  });
</script>

<section class="runtime-card" aria-labelledby="runtime-settings-heading">
  <header>
    <div>
      <p class="eyebrow">Administrator</p>
      <h2 id="runtime-settings-heading"><SlidersHorizontal size={17} /> Runtime limits</h2>
    </div>
  </header>

  {#if loading}
    <div class="state" aria-live="polite"><Loader2 size={19} class="spin" /> Loading limits…</div>
  {:else if loadError}
    <div class="state error" role="alert">
      <AlertTriangle size={19} /><strong>Cannot load limits</strong><span>{loadError}</span>
    </div>
  {:else if view}
    {#each fields as f (f.key)}
      {@const v = view[f.key]}
      <form
        class="limit"
        onsubmit={(event) => {
          event.preventDefault();
          void save(f.key);
        }}
      >
        <div class="limit-head">
          <label for={f.id}>{f.label}</label>
          <span class="badge" class:saved={v.source === 'database'}>
            {v.source === 'database' ? 'Saved' : 'Default'}
          </span>
        </div>
        <div class="row">
          <input
            id={f.id}
            type="text"
            inputmode="numeric"
            autocomplete="off"
            bind:value={drafts[f.key]}
            oninput={() => edited(f.key)}
            aria-invalid={localError(f.key) ? 'true' : 'false'}
            aria-describedby={`${f.id}-help`}
          />
          <button
            type="submit"
            class="primary"
            disabled={!canSave(f.key)}
            aria-label={`Save ${f.short}`}
          >
            {#if saving === f.key}<Loader2 size={14} class="spin" /> Saving…{:else}Save{/if}
          </button>
          <button
            type="button"
            class="ghost"
            onclick={() => useDefault(f.key)}
            disabled={saving !== null}
          >
            <RotateCcw size={14} /> Use default ({v.default})
          </button>
        </div>
        <p id={`${f.id}-help`} class="help">
          Allowed range: {fmt(v.bounds.min)} to {fmt(v.bounds.max)}. Currently
          <strong>{fmt(v.value)}</strong>.
          {#if v.updated_by && v.updated_at}
            Last changed by {v.updated_by} on {new Date(v.updated_at).toLocaleString()}.
          {/if}
        </p>

        {#if localError(f.key)}
          <div class="state error" role="alert">
            <AlertTriangle size={16} /><span>{localError(f.key)}</span>
          </div>
        {:else if errors[f.key]}
          <div class="state error" role="alert">
            <AlertTriangle size={16} /><span>{errors[f.key]}</span>
          </div>
        {:else if saved[f.key]}
          <div class="state ok" role="status">
            <CheckCircle2 size={16} /><span>Saved. Applies to the next chat request.</span>
          </div>
        {/if}

        {#if f.key === 'max_output_tokens'}
          <p class="note" data-testid={f.testid}>
            This is the most the model may write in one reply. The model is told the limit, and if
            a reply is still cut off, Cogentrex asks it to continue (up to 3 times). Every
            continuation is a separate model call and is billed. Nothing is retried if a reply that
            calls a tool is cut off.
          </p>
        {:else}
          <p class="note" data-testid={f.testid}>
            This is the longest finished answer Cogentrex will keep. Anything beyond it is cut off
            before it is stored and shown, and a page of HTML cut before its closing tag cannot
            become an artifact. Raise it if long answers or artifacts are being truncated. It is
            separate from the token limit above: tokens bound what the model writes per call,
            characters bound the finished answer.
          </p>
        {/if}
      </form>
    {/each}
  {/if}
</section>

<style>
  .runtime-card{display:grid;gap:18px;background:var(--bg-secondary);border:1px solid var(--border);border-radius:.75rem;padding:1rem}
  header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
  .eyebrow{margin:0;font-size:.72rem;letter-spacing:.08em;text-transform:uppercase;color:var(--text-muted)}
  h2{margin:.15rem 0 0;display:flex;align-items:center;gap:.4rem;font-size:1.05rem}
  .limit{display:grid;gap:8px;padding-top:14px;border-top:1px solid var(--border)}
  .limit:first-of-type{border-top:none;padding-top:0}
  .limit-head{display:flex;justify-content:space-between;align-items:center;gap:12px}
  .badge{font-size:.72rem;padding:.2rem .55rem;border-radius:999px;border:1px solid var(--border);color:var(--text-muted)}
  .badge.saved{color:#3fb950;border-color:#3fb950}
  label{font-size:.85rem;font-weight:600}
  .row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
  input{width:9rem;padding:.5rem .65rem;border-radius:.5rem;border:1px solid var(--border);background:var(--bg-primary,#0d1117);color:inherit;font:inherit}
  input[aria-invalid='true']{border-color:#e5534b}
  button{display:inline-flex;align-items:center;gap:.35rem;padding:.5rem .8rem;border-radius:.5rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;cursor:pointer}
  button:disabled{opacity:.45;cursor:not-allowed}
  button.primary{background:var(--accent,#ff8a1f);border-color:var(--accent,#ff8a1f);color:#0d1117;font-weight:600}
  .help,.note{margin:0;font-size:.8rem;color:var(--text-muted);line-height:1.5}
  .state{display:flex;align-items:center;gap:.5rem;font-size:.85rem}
  .state.error{color:#ff7b72}
  .state.ok{color:#3fb950}
  :global(.spin){animation:rt-spin 1s linear infinite}
  @keyframes rt-spin{to{transform:rotate(360deg)}}
</style>
