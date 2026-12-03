import { authenticatedFetch } from '$lib/auth';

export type SkillCatalogItem = {
  id: string;
  name: string;
  description: string;
  kind: string;
  source: string;
  version: string;
  trust_state: string;
  enabled: boolean;
  pinned: boolean;
  risk_classes: string[];
  /** Forward-compatible: required for binding once the catalog exposes it. */
  revision_id?: string;
  revision_owner_id?: string;
  source_revision?: string;
  source_path?: string;
};
export type SkillInstallRequest = { repository: string; revision: string; path?: string };
/** One thing the safety scan found. `excerpt` is already clipped and redacted by the server. */
export type ScanFinding = {
  kind: string;
  severity: string;
  file: string;
  line: number;
  excerpt: string;
  documentation: boolean;
};

export class SkillsApiError extends Error {
  /** Set only when the safety scan refused a skill: `dangerous` (final) or `warn` (needs a reason). */
  verdict?: 'dangerous' | 'warn';
  findings: ScanFinding[] = [];
  constructor(public status: number, public code: string, detail?: string) {
    super(
      status === 401 ? 'Sign in required'
      : status === 403 ? 'Administrator access required'
      : detail ? detail
      : `Skills request failed (${code})`,
    );
    this.name = 'SkillsApiError';
  }
}
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await authenticatedFetch(url, init);
  if (!response.ok) {
    let code = `http_${response.status}`;
    let detail: string | undefined;
    let verdict: SkillsApiError['verdict'];
    let findings: ScanFinding[] = [];
    try {
      const value = await response.json();
      code = value?.detail?.code ?? value?.code ?? code;
      if (typeof value?.detail?.message === 'string') detail = value.detail.message;
      if (value?.detail?.verdict === 'dangerous' || value?.detail?.verdict === 'warn') verdict = value.detail.verdict;
      if (Array.isArray(value?.detail?.findings)) findings = value.detail.findings as ScanFinding[];
    } catch { /* non-JSON */ }
    const error = new SkillsApiError(response.status, code, detail);
    error.verdict = verdict;
    error.findings = findings;
    throw error;
  }
  return response.json() as Promise<T>;
}
const items = (value: SkillCatalogItem[] | { items?: SkillCatalogItem[] }) => Array.isArray(value) ? value : Array.isArray(value.items) ? value.items : [];
export async function listSkillCatalog(projectId?: string): Promise<SkillCatalogItem[]> {
  const suffix = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
  return items(await request<SkillCatalogItem[]>(`/api/skills/catalog${suffix}`));
}
export async function listEffectiveSkills(projectId: string): Promise<SkillCatalogItem[]> {
  const result = await request<{ items?: SkillCatalogItem[] }>(`/api/skills/projects/${encodeURIComponent(projectId)}/effective`);
  return Array.isArray(result.items) ? result.items : [];
}
/**
 * Enable or disable a skill for a project. ``enabled`` makes it a candidate ranked by relevance;
 * ``pinned`` is a separate "always include". A pin without enabling would be an inert row, so it
 * is never sent.
 */
export const bindSkill = (projectId: string, packageId: string, revisionId: string, revisionOwnerId: string | undefined, enabled: boolean, pinned: boolean) =>
  request<SkillCatalogItem>(`/api/skills/projects/${encodeURIComponent(projectId)}/${encodeURIComponent(packageId)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ revision_id: revisionId, revision_owner_id: revisionOwnerId, enabled, pinned: enabled && pinned }),
  });
export const requestSkillInstall = (input: SkillInstallRequest) => request<SkillCatalogItem>('/api/skills/install-requests', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ repository: input.repository, revision: input.revision, path: input.path ?? 'SKILL.md' }),
});

// ---- project search (the chat page's skill picker) ----------------------------------------------

export type SkillSearchItem = {
  capability_id: string;
  revision_id: string;
  package_id: string;
  name: string;
  description: string;
  score: number;
  reason: string;
  similarity: number | null;
  pinned: boolean;
  enabled: boolean;
};
export type SkillSearchResult = { items: SkillSearchItem[]; degraded: boolean };
const MAX_QUERY = 500;

/** Skills enabled in the project that match a word or sentence, best first, with why. */
export async function searchProjectSkills(projectId: string, query: string, limit = 8): Promise<SkillSearchResult> {
  const text = query.trim().slice(0, MAX_QUERY);
  if (!text) throw new Error('Type a word or a sentence to search skills.');
  const result = await request<Partial<SkillSearchResult>>('/api/skills/project-search', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: text, project_id: projectId, limit }),
  });
  return { items: Array.isArray(result.items) ? result.items : [], degraded: result.degraded === true };
}

// ---- creating skills (administrators) -----------------------------------------------------------

export type SkillReferenceInput = { path: string; content: string };
export type SkillCreateInput = {
  name: string;
  description: string;
  content: string;
  tags?: string[];
  triggers?: string[];
  negative_triggers?: string[];
  references?: SkillReferenceInput[];
  /** Unlocks a scan WARNING only. A dangerous verdict can never be unlocked. */
  accept_warnings_reason?: string;
};

/** Empty lists are left out: the server treats an absent list and an empty one the same. */
export const createSkill = (input: SkillCreateInput) => {
  const body: Record<string, unknown> = { name: input.name, description: input.description, content: input.content };
  const reason = input.accept_warnings_reason?.trim();
  if (reason) body.accept_warnings_reason = reason;
  for (const key of ['tags', 'triggers', 'negative_triggers', 'references'] as const) {
    const value = input[key];
    if (Array.isArray(value) && value.length > 0) body[key] = value;
  }
  return request<SkillCatalogItem>('/api/skills', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
};

export type SkillReferenceInfo = { path: string; byte_count: number };
export async function listSkillReferences(packageId: string): Promise<SkillReferenceInfo[]> {
  const result = await request<{ items?: SkillReferenceInfo[] }>(`/api/skills/${encodeURIComponent(packageId)}/references`);
  return Array.isArray(result.items) ? result.items : [];
}

// ---- why a run used (or did not use) skills -----------------------------------------------------

export type RunSkillSelection = {
  run_id: string;
  project_id: string;
  enabled_skills: number;
  snapshot_available: boolean;
  selected: { name: string; revision_id: string; reason: string; how: 'matched' | 'pinned' | 'chosen' }[];
  rejected: { name: string }[];
  summary: string;
};

/** ``null`` when the run does not exist, so the Run tab can stay quiet instead of showing an error. */
export async function getRunSkillSelection(runId: string): Promise<RunSkillSelection | null> {
  try {
    return await request<RunSkillSelection>(`/api/runs/${encodeURIComponent(runId)}/skill-selection`);
  } catch (cause) {
    if (cause instanceof SkillsApiError && cause.status === 404) return null;
    throw cause;
  }
}
