<script lang="ts">
 import { onMount } from 'svelte';
 import { Settings, FolderKey } from 'lucide-svelte';
 import { DEFAULT_PROJECT_ID, readProjectScope, writeProjectScope } from '$lib/project-scope';
 import WorkspaceInstructions from '$lib/components/settings/WorkspaceInstructions.svelte';
 import SkillsCatalog from '$lib/components/settings/SkillsCatalog.svelte';
 import CapabilityInventory from '$lib/components/settings/CapabilityInventory.svelte';
 import RuntimeSettings from '$lib/components/settings/RuntimeSettings.svelte';
 import { isAdmin } from '$lib/auth';
 import MCPIntegrations from '$lib/components/MCPIntegrations.svelte';
 import ProjectSwitcher from '$lib/components/settings/ProjectSwitcher.svelte';
 import CreateSkillForm from '$lib/components/settings/CreateSkillForm.svelte';
 let projectId=$state(DEFAULT_PROJECT_ID);
 let scopeReady=$state(false);
 let admin=$state(false);
 let catalogVersion=$state(0);
 onMount(()=>{projectId=readProjectScope();admin=isAdmin();scopeReady=true;});
 // The project changes only when the user picks or creates one, never per keystroke. Writing is
 // explicit so the chat page (which listens for the change) and this page always agree.
 function chooseProject(next:string){ projectId=next; writeProjectScope(next); }
</script>
<svelte:head><title>Project Settings · Cogentrex</title></svelte:head>
<div class="mx-auto min-w-0 max-w-5xl space-y-5 overflow-x-clip p-4 sm:p-6">
 <header class="flex items-start gap-3"><div class="grid size-11 shrink-0 place-items-center rounded-xl bg-[var(--raised)]"><Settings size={20} class="text-[var(--accent)]"/></div><div><p class="eyebrow">Progressive project configuration</p><h1 class="mt-1 text-xl font-semibold">Settings</h1><p class="mt-1 text-xs leading-5 text-[var(--muted)]">Instructions, reviewed skills, MCP integrations, and governed execution capabilities.</p></div></header>
 <section class="sticky top-0 z-10 rounded-xl border border-[var(--accent)] bg-[rgba(16,21,29,.96)] p-3 shadow-[0_0_18px_var(--cogentrex-orange-glow)] backdrop-blur" aria-label="Active project scope">{#if scopeReady}<ProjectSwitcher value={projectId} onChange={chooseProject}/>{/if}<p class="mt-2 text-xs text-[var(--muted)]">All controls below apply only to this project.</p></section>
 <nav aria-label="Settings sections" class="grid grid-cols-2 gap-1 rounded-xl border border-[var(--border)] bg-[var(--panel)] p-1 text-center text-xs sm:grid-cols-4"><a href="#workspace" class="flex min-h-11 items-center justify-center rounded-lg px-2 text-[var(--secondary)] no-underline hover:bg-[var(--raised)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]">Workspace</a><a href="#skills" class="flex min-h-11 items-center justify-center rounded-lg px-2 text-[var(--secondary)] no-underline hover:bg-[var(--raised)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]">Skills</a><a href="#mcp" class="flex min-h-11 items-center justify-center rounded-lg px-2 text-[var(--secondary)] no-underline hover:bg-[var(--raised)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]">MCP</a><a href="#capabilities" class="flex min-h-11 items-center justify-center rounded-lg px-2 text-[var(--secondary)] no-underline hover:bg-[var(--raised)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]">Capabilities</a></nav>
 {#if admin}<div id="runtime"><RuntimeSettings/></div>{/if}
 {#if projectId.trim()}<WorkspaceInstructions projectId={projectId.trim()}/>{#if admin}<CreateSkillForm onCreated={()=>catalogVersion+=1}/>{/if}{#key catalogVersion}<SkillsCatalog projectId={projectId.trim()}/>{/key}<MCPIntegrations projectId={projectId.trim()}/><CapabilityInventory projectId={projectId.trim()}/>{:else}<div class="rounded-xl border border-dashed border-[var(--border)] p-8 text-center text-sm text-[var(--muted)]">Enter a project scope to load settings.</div>{/if}
</div>
