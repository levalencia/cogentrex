<script lang="ts">
  import { Package, Pin } from 'lucide-svelte';
  import { bindSkill, listSkillCatalog, type SkillCatalogItem } from '$lib/skills';

  let { projectId }: { projectId: string } = $props();

  const tabs = ['installed', 'available', 'enabled'] as const;
  type Tab = (typeof tabs)[number];

  let skills = $state<SkillCatalogItem[]>([]);
  let active = $state<Tab>('installed');
  let loading = $state(true);
  let error = $state('');
  let busy = $state('');
  let generation = 0;

  const filtered = $derived(
    skills.filter((s) => (active === 'enabled' ? s.enabled : active === 'available' ? !s.enabled : true)),
  );

  async function load() {
    const scope = projectId;
    const current = ++generation;
    loading = true;
    error = '';
    try {
      const next = await listSkillCatalog(scope);
      if (current === generation && scope === projectId) skills = next;
    } catch (cause) {
      if (current === generation) error = cause instanceof Error ? cause.message : 'Could not load skills';
    } finally {
      if (current === generation) loading = false;
    }
  }

  // Enabled and pinned are two separate facts. A pin only means something on an enabled skill, so
  // turning a skill off turns its pin off too.
  async function update(item: SkillCatalogItem, enabled: boolean, pinned: boolean) {
    if (!item.revision_id) return;
    const scope = projectId;
    busy = item.id;
    error = '';
    try {
      const next = await bindSkill(scope, item.id, item.revision_id, item.revision_owner_id, enabled, enabled && pinned);
      if (scope === projectId) skills = skills.map((s) => (s.id === item.id ? { ...s, ...next } : s));
    } catch (cause) {
      if (scope === projectId) error = cause instanceof Error ? cause.message : 'Update failed';
    } finally {
      if (scope === projectId) busy = '';
    }
  }

  function onTabKey(event: KeyboardEvent) {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const current = tabs.indexOf(active);
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? tabs.length - 1
          : (current + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    active = tabs[next];
    queueMicrotask(() => document.getElementById(`skills-tab-${active}`)?.focus());
  }

  $effect(() => {
    projectId;
    queueMicrotask(() => void load());
  });
</script>

<section
  id="skills"
  aria-labelledby="skills-title"
  class="min-w-0 rounded-xl border border-[var(--border)] bg-[var(--panel)] p-4 sm:p-5"
>
  <div>
    <p class="eyebrow">Governed packages</p>
    <h2 id="skills-title" class="mt-1 text-base font-semibold">Skills Catalog</h2>
    <p class="mt-1 text-xs leading-5 text-[var(--muted)]">
      For project <strong class="font-mono">{projectId}</strong>. Enabled skills are chosen by
      relevance to each message. <strong>Always include</strong> forces a skill into every message
      in this project, so use it sparingly.
    </p>
  </div>

  <div
    class="mt-4 grid grid-cols-3 rounded-lg border border-[var(--border)] p-1"
    role="tablist"
    aria-label="Skill catalog filters"
  >
    {#each tabs as tab}
      <button
        id={`skills-tab-${tab}`}
        role="tab"
        aria-selected={active === tab}
        aria-controls="skills-panel"
        tabindex={active === tab ? 0 : -1}
        class="min-h-11 rounded-md px-2 text-xs capitalize {active === tab
          ? 'bg-[var(--accent-glow)] text-[var(--accent)] shadow-[0_0_14px_var(--cogentrex-orange-glow)]'
          : 'text-[var(--muted)]'}"
        onclick={() => (active = tab)}
        onkeydown={onTabKey}>{tab}</button
      >
    {/each}
  </div>

  {#if error}
    <div class="mt-3 rounded-lg border border-[rgba(255,107,114,.4)] p-3 text-xs text-[var(--danger)]" role="alert">
      {error}<button class="ml-2 min-h-11 underline" onclick={load}>Retry</button>
    </div>
  {/if}

  <div id="skills-panel" role="tabpanel" aria-labelledby={`skills-tab-${active}`} tabindex="0">
    {#if loading}
      <div class="mt-4 p-5 text-sm text-[var(--muted)]" aria-live="polite">Loading catalog…</div>
    {:else if !filtered.length}
      <div class="mt-4 rounded-lg border border-dashed border-[var(--border)] p-6 text-center text-sm text-[var(--muted)]">
        No {active} skills.
      </div>
    {:else}
      <div class="mt-4 space-y-2">
        {#each filtered as item (item.id)}
          {@const locked = busy === item.id || !item.revision_id}
          <article class="min-w-0 rounded-lg border border-[var(--border)] bg-[var(--panel-2)] p-3">
            <div class="flex items-start gap-3">
              <Package size={17} class="mt-1 shrink-0 text-[var(--purple)]" />
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 class="text-sm font-semibold">{item.name}</h3>
                  <span class="break-all text-[10px] text-[var(--muted)]">v{item.version} · {item.source}</span>
                  {#if item.pinned}
                    <span class="pinned-badge"><Pin size={10} aria-hidden="true" /> Pinned</span>
                  {/if}
                </div>
                <p class="my-2 text-xs leading-5 text-[var(--secondary)]">{item.description}</p>
                <div class="flex flex-wrap gap-1">
                  {#each item.risk_classes as risk}
                    <span class="rounded border border-[var(--border)] px-2 py-1 text-[10px] text-[var(--muted)]">{risk}</span>
                  {/each}
                  <span class="rounded border border-[var(--border)] px-2 py-1 text-[10px] text-[var(--muted)]">{item.trust_state}</span>
                </div>
                {#if !item.revision_id}
                  <p class="mt-2 text-[11px] text-[var(--warning)]">
                    Binding unavailable until the API exposes this skill’s revision ID.
                  </p>
                {/if}
              </div>
            </div>

            <div class="controls">
              <label class="pin" title="Inject this skill into every message in this project">
                <input
                  type="checkbox"
                  checked={item.pinned}
                  disabled={locked || !item.enabled}
                  aria-label={`Always include ${item.name}`}
                  onchange={() => update(item, true, !item.pinned)}
                />
                Always include
              </label>
              <button
                type="button"
                role="switch"
                aria-checked={item.enabled}
                aria-label={`Enable ${item.name}`}
                class="switch"
                class:on={item.enabled}
                disabled={locked}
                onclick={() => update(item, !item.enabled, item.pinned)}
              >
                <span class="knob"></span>
                <span class="text">Enabled</span>
              </button>
            </div>
          </article>
        {/each}
      </div>
    {/if}
  </div>
</section>

<style>
  .pinned-badge {
    display: inline-flex;
    align-items: center;
    gap: 0.2rem;
    padding: 0.1rem 0.5rem;
    border-radius: 999px;
    background: var(--accent-glow);
    color: var(--accent);
    font-size: 10px;
    box-shadow: 0 0 12px var(--cogentrex-orange-glow);
  }
  .controls {
    margin-top: 0.75rem;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 0.9rem;
  }
  .pin {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    min-height: 44px;
    font-size: 0.76rem;
    color: var(--secondary);
    cursor: pointer;
  }
  .pin input {
    width: 1rem;
    height: 1rem;
    accent-color: var(--accent);
  }
  .pin:has(input:disabled) {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .switch {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    min-height: 44px;
    padding: 0 0.75rem 0 0.4rem;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: transparent;
    color: var(--muted);
    font-size: 0.76rem;
    cursor: pointer;
  }
  .switch .knob {
    width: 1.6rem;
    height: 0.9rem;
    border-radius: 999px;
    background: color-mix(in srgb, var(--muted) 40%, transparent);
    position: relative;
  }
  .switch .knob::after {
    content: '';
    position: absolute;
    top: 0.1rem;
    left: 0.1rem;
    width: 0.7rem;
    height: 0.7rem;
    border-radius: 50%;
    background: var(--text, #fff);
    transition: transform 0.15s;
  }
  .switch.on {
    border-color: var(--accent);
    color: var(--accent);
  }
  .switch.on .knob {
    background: var(--accent);
  }
  .switch.on .knob::after {
    transform: translateX(0.7rem);
  }
  .switch:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
</style>
