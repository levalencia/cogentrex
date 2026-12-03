import { authenticatedFetch } from '$lib/auth';

/**
 * Client for the administrator-only skills management API (/api/skills-admin).
 *
 * The server is the authority: `canPromote` only decides whether a button is shown; every rule is
 * enforced again by the API (dangerous is final, a warning needs an accepted reason, and so on).
 */

export type Status = 'imported' | 'needs_review' | 'blocked' | 'verified' | 'installed';
export type NeedState = 'ready' | 'missing' | 'blocked' | 'unavailable';
export type Verdict = 'pass' | 'warn' | 'dangerous';

export type CatalogItem = {
  catalog_id: string;
  display_name: string;
  description: string;
  repo: string;
  path: string;
  status: Status;
  provenance_quality: 'credited' | 'declared' | 'unknown';
  declared_author: string | null;
  declared_license: string | null;
  license_warning: boolean;
  needs_mcp: string[];
  needs_tools: string[];
  tags: string[];
};

export type CatalogPage = { items: CatalogItem[]; total: number; limit: number; offset: number };
export type TagCount = { tag: string; count: number };

export type Finding = {
  kind: string;
  severity: string;
  file: string;
  line: number;
  excerpt: string;
  documentation: boolean;
};

export type Scan = {
  id: string;
  verdict: Verdict;
  scanner_version: string;
  content_hash: string;
  truncated: boolean;
  findings: Finding[];
  accepted_by: string | null;
  accepted_reason: string | null;
  created_at: string;
};

export type EntryDetail = {
  catalog_id: string;
  display_name: string;
  description: string;
  status: Status;
  skill_md: string;
  references: Record<string, string>;
  extra_fields: Record<string, string>;
  needs: { mcp_servers?: string[]; tools?: string[] };
  attachments_skipped: Record<string, number>;
  tags: { tag: string; origin: string }[];
  provenance: {
    repo: string;
    commit: string;
    path: string;
    file_sha256: string;
    url: string;
    declared_author: string | null;
    declared_license: string | null;
    license_warning: boolean;
    quality: string;
  };
  installed_revision_id: string | null;
  promoted_by: string | null;
  promotion_reason: string | null;
  scans: Scan[];
};

export type Need = {
  kind: 'mcp' | 'tool';
  label: string;
  state: NeedState;
  reason: string;
  resolves_to: string | null;
  fix: string | null;
};

export type Requirements = {
  project_id: string;
  ready: boolean;
  can_enable: boolean;
  can_trial: boolean;
  blocking_reason: string | null;
  summary: Record<NeedState, number>;
  truncated: boolean;
  advisory: boolean;
  needs: Need[];
};

export type CatalogFilters = {
  limit?: number;
  offset?: number;
  tag?: string;
  collection?: string;
  status?: Status | '';
  q?: string;
};

/** An error that keeps the server's stable code, so the page can say WHY something was refused. */
export class SkillsAdminError extends Error {
  code: string | null;
  status: number;
  constructor(message: string, status: number, code: string | null = null) {
    super(message);
    this.name = 'SkillsAdminError';
    this.status = status;
    this.code = code;
  }
}

export const STATUS_LABEL: Record<Status, string> = {
  imported: 'Imported, not scanned',
  needs_review: 'Needs review',
  blocked: 'Blocked',
  verified: 'Scan passed',
  installed: 'Installed',
};

export const NEED_STATE_LABEL: Record<NeedState, string> = {
  ready: 'Ready',
  missing: 'Missing',
  blocked: 'Blocked',
  unavailable: 'Unavailable here',
};

const BASE = '/api/skills-admin';
const MAX_Q = 500;

const clamp = (value: number | undefined, low: number, high: number, fallback: number): number =>
  typeof value === 'number' && Number.isFinite(value)
    ? Math.min(high, Math.max(low, Math.trunc(value)))
    : fallback;

export function buildCatalogQuery(filters: CatalogFilters): string {
  const params: string[] = [
    `limit=${clamp(filters.limit, 1, 1000, 25)}`,
    `offset=${clamp(filters.offset, 0, Number.MAX_SAFE_INTEGER, 0)}`,
  ];
  const add = (key: string, value: string | undefined) => {
    const text = (value ?? '').trim();
    if (text) params.push(`${key}=${encodeURIComponent(text.slice(0, key === 'q' ? MAX_Q : 64))}`);
  };
  add('tag', filters.tag);
  add('collection', filters.collection);
  add('status', filters.status || undefined);
  add('q', filters.q);
  return params.join('&');
}

async function failure(response: Response, what: string): Promise<SkillsAdminError> {
  if (response.status === 403)
    return new SkillsAdminError('Only an administrator can manage skills.', 403);
  if (response.status === 404) return new SkillsAdminError(`${what}: not found.`, 404);
  try {
    const body = await response.json();
    const detail = body?.detail;
    if (detail && typeof detail === 'object' && typeof detail.message === 'string') {
      return new SkillsAdminError(
        detail.message,
        response.status,
        typeof detail.code === 'string' ? detail.code : null,
      );
    }
    if (response.status === 422 && Array.isArray(detail) && typeof detail[0]?.msg === 'string') {
      return new SkillsAdminError(detail[0].msg.replace(/^Value error, /, ''), 422);
    }
  } catch {
    /* fall through to the generic message */
  }
  return new SkillsAdminError(`${what} (${response.status})`, response.status);
}

const encode = (value: string): string => encodeURIComponent(value);

export async function listCatalog(filters: CatalogFilters): Promise<CatalogPage> {
  const response = await authenticatedFetch(`${BASE}/catalog?${buildCatalogQuery(filters)}`);
  if (!response.ok) throw await failure(response, 'Could not load the skills catalog');
  const body = await response.json().catch(() => ({}));
  return {
    items: Array.isArray(body?.items) ? (body.items as CatalogItem[]) : [],
    total: typeof body?.total === 'number' ? body.total : 0,
    limit: typeof body?.limit === 'number' ? body.limit : 25,
    offset: typeof body?.offset === 'number' ? body.offset : 0,
  };
}

export async function listTags(): Promise<TagCount[]> {
  const response = await authenticatedFetch(`${BASE}/tags`);
  if (!response.ok) throw await failure(response, 'Could not load tags');
  const body = await response.json().catch(() => ({}));
  return Array.isArray(body?.items) ? (body.items as TagCount[]) : [];
}

export async function getEntry(catalogId: string): Promise<EntryDetail> {
  const response = await authenticatedFetch(`${BASE}/catalog/${encode(catalogId)}`);
  if (!response.ok) throw await failure(response, 'Skill');
  return (await response.json()) as EntryDetail;
}

export async function getRequirements(catalogId: string, projectId: string): Promise<Requirements> {
  const response = await authenticatedFetch(
    `${BASE}/catalog/${encode(catalogId)}/requirements?project_id=${encode(projectId)}`,
  );
  if (!response.ok) throw await failure(response, 'Could not check requirements');
  return (await response.json()) as Requirements;
}

export async function scanEntry(
  catalogId: string,
): Promise<Scan & { status: Status }> {
  const response = await authenticatedFetch(`${BASE}/catalog/${encode(catalogId)}/scan`, {
    method: 'POST',
  });
  if (!response.ok) throw await failure(response, 'Could not scan the skill');
  return (await response.json()) as Scan & { status: Status };
}

function cleanReason(reason: string): string {
  const text = (reason ?? '').trim();
  if (!text) throw new SkillsAdminError('A reason is required.', 422);
  return text;
}

async function postReason(path: string, reason: string, what: string): Promise<unknown> {
  const body = JSON.stringify({ reason: cleanReason(reason) });
  const response = await authenticatedFetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body,
  });
  if (!response.ok) throw await failure(response, what);
  return response.json();
}

export async function acceptWarning(catalogId: string, reason: string): Promise<Scan> {
  return (await postReason(
    `${BASE}/catalog/${encode(catalogId)}/accept-warning`,
    reason,
    'Could not accept the warning',
  )) as Scan;
}

export async function promoteEntry(
  catalogId: string,
  reason: string,
): Promise<{ status: Status; installed_revision_id: string | null; promoted_by: string | null }> {
  return (await postReason(
    `${BASE}/catalog/${encode(catalogId)}/promote`,
    reason,
    'Could not install the skill',
  )) as { status: Status; installed_revision_id: string | null; promoted_by: string | null };
}

/**
 * Whether to OFFER the install button. The newest scan decides; the server enforces the same rules.
 * `scans` is newest first, as the API returns it.
 */
export function canPromote(
  status: Status,
  scans: { verdict: string; accepted_by: string | null }[],
): boolean {
  if (status === 'installed' || status === 'blocked') return false;
  const latest = scans[0];
  if (!latest) return false;
  if (latest.verdict === 'dangerous') return false;
  if (latest.verdict === 'warn') return Boolean(latest.accepted_by);
  return latest.verdict === 'pass';
}

export function provenanceLine(item: Pick<CatalogItem, 'declared_author' | 'declared_license'>): string {
  const author = item.declared_author?.trim() || 'Author unknown';
  const licence = item.declared_license?.trim() || 'licence not declared';
  return `${author} · ${licence}`;
}
