<script lang="ts">
 import { onMount } from 'svelte';
 import { Settings } from 'lucide-svelte';
 import { DEFAULT_PROJECT_ID, readProjectScope, writeProjectScope } from '$lib/project-scope';
 import WorkspaceInstructions from '$lib/components/settings/WorkspaceInstructions.svelte';
 import SkillsCatalog from '$lib/components/settings/SkillsCatalog.svelte';
 import CapabilityInventory from '$lib/components/settings/CapabilityInventory.svelte';
 import RuntimeSettings from '$lib/components/settings/RuntimeSettings.svelte';
 import { isAdmin } from '$lib/auth';
 import MCPIntegrations from '$lib/components/MCPIntegrations.svelte';
 import ProjectSwitcher from '$lib/components/settings/ProjectSwitcher.svelte';
 import CreateSkillForm from '$lib/components/settings/CreateSkillForm.svelte';
 import { SETTINGS_TABS, tabFromHash, hashForTab, nextTab, type SettingsTab } from '$lib/settings-tabs';
 let projectId=$state(DEFAULT_PROJECT_ID);
 let scopeReady=$state(false);
 let admin=$state(false);
 let catalogVersion=$state(0);
 let tab=$state<SettingsTab>('overview');
 let creating=$state(false);
 onMount(()=>{
  projectId=readProjectScope();admin=isAdmin();scopeReady=true;
  tab=tabFromHash(location.hash);
  const onHash=()=>{tab=tabFromHash(location.hash);};
  window.addEventListener('hashchange',onHash);
  return ()=>window.removeEventListener('hashchange',onHash);
 });
 // The project changes only when the user picks or creates one, never per keystroke. Writing is
 // explicit so the chat page (which listens for the change) and this page always agree.
 function chooseProject(next:string){ projectId=next; writeProjectScope(next); }
 function select(next:SettingsTab){ tab=next; history.replaceState(null,'',hashForTab(next)); }
 function onKey(e:KeyboardEvent){
  const next=nextTab(tab,e.key);
  if(!next) return;
  e.preventDefault(); select(next);
  document.getElementById(`settings-tab-${next}`)?.focus();
 }
</script>
<svelte:head><title>Project Settings · Cogentrex</title></svelte:head>
<div class="mx-auto min-w-0 max-w-5xl space-y-5 overflow-x-clip p-4 sm:p-6">
 <header class="flex items-start gap-3"><div class="grid size-11 shrink-0 place-items-center rounded-xl bg-[var(--raised)]"><Settings size={20} class="text-[var(--accent)]"/></div><div><p class="eyebrow">Progressive project configuration</p><h1 class="mt-1 text-xl font-semibold">Settings</h1><p class="mt-1 text-xs leading-5 text-[var(--muted)]">Instructions, reviewed skills, MCP integrations, and governed execution capabilities.</p></div></header>
 <section class="sticky top-0 z-10 rounded-xl border border-[var(--accent)] bg-[rgba(16,21,29,.96)] p-3 shadow-[0_0_18px_var(--cogentrex-orange-glow)] backdrop-blur" aria-label="Active project scope">{#if scopeReady}<ProjectSwitcher value={projectId} onChange={chooseProject}/>{/if}<p class="mt-2 text-xs text-[var(--muted)]">All controls below apply only to this project.</p></section>
 <div role="tablist" aria-label="Settings sections" tabindex="-1" class="grid grid-cols-2 gap-1 rounded-xl border border-[var(--border)] bg-[var(--panel)] p-1 text-center text-xs sm:grid-cols-4" onkeydown={onKey}>
  {#each SETTINGS_TABS as t (t.id)}
   <button type="button" role="tab" id={`settings-tab-${t.id}`} aria-selected={tab===t.id} aria-controls={`settings-panel-${t.id}`} tabindex={tab===t.id?0:-1} onclick={()=>select(t.id)} class="flex min-h-11 items-center justify-center rounded-lg px-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)] {tab===t.id?'bg-[var(--raised)] text-[var(--accent)] font-semibold':'text-[var(--secondary)] hover:bg-[var(--raised)]'}">{t.label}</button>
  {/each}
 </div>
 {#if projectId.trim()}
  <div role="tabpanel" id="settings-panel-overview" aria-labelledby="settings-tab-overview" hidden={tab!=='overview'} class="space-y-5">
   {#if tab==='overview'}
    {#if admin}<div id="runtime"><RuntimeSettings/></div>{/if}
    <CapabilityInventory projectId={projectId.trim()}/>
   {/if}
  </div>
  <div role="tabpanel" id="settings-panel-instructions" aria-labelledby="settings-tab-instructions" hidden={tab!=='instructions'} class="space-y-5">
   {#if tab==='instructions'}<WorkspaceInstructions projectId={projectId.trim()}/>{/if}
  </div>
  <div role="tabpanel" id="settings-panel-skills" aria-labelledby="settings-tab-skills" hidden={tab!=='skills'} class="space-y-5">
   {#if tab==='skills'}
    {#if admin}
     <div class="flex justify-end"><button type="button" class="min-h-11 rounded-lg border border-[var(--accent)] px-3 text-xs text-[var(--accent)]" aria-expanded={creating} onclick={()=>creating=!creating}>{creating?'Close':'+ New skill'}</button></div>
     {#if creating}<CreateSkillForm onCreated={()=>{catalogVersion+=1;}}/>{/if}
    {/if}
    {#key catalogVersion}<SkillsCatalog projectId={projectId.trim()}/>{/key}
   {/if}
  </div>
  <div role="tabpanel" id="settings-panel-integrations" aria-labelledby="settings-tab-integrations" hidden={tab!=='integrations'} class="space-y-5">
   {#if tab==='integrations'}<MCPIntegrations projectId={projectId.trim()}/>{/if}
  </div>
 {:else}<div class="rounded-xl border border-dashed border-[var(--border)] p-8 text-center text-sm text-[var(--muted)]">Enter a project scope to load settings.</div>{/if}
</div>
