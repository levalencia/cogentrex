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
  /** 0 to 1, present only on results ranked by meaning. */
  similarity?: number;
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
  source_id: string | null;
  source_repo: string | null;
};

export type SearchMode = 'words' | 'semantic';
export type FallbackReason = 'not_indexed' | 'no_real_provider' | 'no_close_match';
export type CatalogPage = {
  items: CatalogItem[];
  total: number;
  limit: number;
  offset: number;
  /** The stems that were searched (filler removed). Empty without a text query. */
  terms: string[];
  /** `all`: every word matched; `any`: best partial matches; `none`: no usable word; empty: no query. */
  match: string;
  /** How the results were ordered. `semantic` only when the meaning index was really used. */
  mode: SearchMode;
  /** Why a meaning search fell back to words, or null. */
  fallbackReason: FallbackReason | null;
};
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
  /** A source id, or `none` for entries that came from the command line. */
  sourceId?: string;
  sort?: SortName;
  mode?: SearchMode;
};

export type SortName = 'relevance' | 'name' | '-name' | 'source' | '-source' | 'status' | 'imported' | '-imported';

/** What the page offers. The server accepts one more (`-status`), which the page does not need. */
export const SORT_OPTIONS: { value: SortName; label: string }[] = [
  { value: 'relevance', label: 'Best match first' },
  { value: 'name', label: 'Name A to Z' },
  { value: '-name', label: 'Name Z to A' },
  { value: 'source', label: 'Source A to Z' },
  { value: '-source', label: 'Source Z to A' },
  { value: 'status', label: 'Needs attention first' },
  { value: 'imported', label: 'Oldest import first' },
  { value: '-imported', label: 'Newest import first' },
];
const SORT_VALUES = new Set<string>([...SORT_OPTIONS.map((o) => o.value), '-status']);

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
  add('source_id', filters.sourceId);
  if (filters.sort && filters.sort !== 'name' && SORT_VALUES.has(filters.sort)) params.push(`sort=${encodeURIComponent(filters.sort)}`);
  if (filters.mode === 'semantic' && (filters.q ?? '').trim()) params.push('mode=semantic');
  return params.join('&');
}

async function failure(response: Response, what: string): Promise<SkillsAdminError> {
  if (response.status === 403)
    return new SkillsAdminError('Only an administrator can manage skills.', 403);
  if (response.status === 404) return new SkillsAdminError(`${what}: not found.`, 404);
  if (response.status === 429) {
    const body = await response.json().catch(() => null);
    const wait = Number(body?.detail?.retry_after ?? response.headers.get('Retry-After'));
    const seconds = Number.isFinite(wait) && wait > 0 ? Math.ceil(wait) : 10;
    return new SkillsAdminError(
      `Too many requests too quickly. Wait ${seconds} seconds and try again.`,
      429,
      'rate_limit_exceeded',
    );
  }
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
    terms: Array.isArray(body?.terms) ? (body.terms as string[]) : [],
    match: typeof body?.match === 'string' ? body.match : '',
    mode: body?.mode === 'semantic' ? 'semantic' : 'words',
    fallbackReason: typeof body?.fallback_reason === 'string' ? (body.fallback_reason as FallbackReason) : null,
  };
}

/** One sentence that says how a text query was read, so a surprising result is never a mystery. */
export function describeSearch(page: CatalogPage, q: string): string {
  if (!q.trim()) return '';
  const why: Record<FallbackReason, string> = {
    not_indexed: 'Meaning search is not indexed yet, so this used words. Open “Meaning index” to build it.',
    no_real_provider: 'Meaning search needs a real embedding provider, so this used words.',
    no_close_match: 'Meaning search found nothing close enough, so this used words.',
  };
  const lead = page.fallbackReason ? `${why[page.fallbackReason]} ` : '';
  if (page.mode === 'semantic') return 'Ranked by meaning, closest first.';
  if (page.match === 'all') return `${lead}Every word matched: ${page.terms.join(', ')}.`;
  if (page.match === 'any')
    return `${lead}No skill has every word, so these match some of: ${page.terms.join(', ')}. Best first.`;
  if (page.match === 'none') return `${lead}There was no word to search for in that text.`;
  return lead.trim();
}

export type IndexStatus = {
  total: number;
  indexed: number;
  pending: number;
  characters: number;
  approxTokens: number;
  model: string;
  usable: boolean;
};

/** What building the meaning index would cost. The server calls no provider to answer this. */
export async function getIndexStatus(): Promise<IndexStatus> {
  const response = await authenticatedFetch(`${BASE}/catalog/index`);
  if (!response.ok) throw await failure(response, 'Could not read the meaning index');
  const b = await response.json().catch(() => ({}));
  return {
    total: Number(b?.total ?? 0),
    indexed: Number(b?.indexed ?? 0),
    pending: Number(b?.pending ?? 0),
    characters: Number(b?.characters ?? 0),
    approxTokens: Number(b?.approx_tokens ?? 0),
    model: String(b?.model ?? ''),
    usable: b?.usable === true,
  };
}

/** Embed one bounded batch. This spends provider budget, so the page only calls it after a confirmation. */
export async function indexBatch(limit: number): Promise<{ embedded: number; failed: number; remaining: number }> {
  const response = await authenticatedFetch(`${BASE}/catalog/index`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ limit }),
  });
  if (!response.ok) throw await failure(response, 'Could not index the catalog');
  const b = await response.json().catch(() => ({}));
  return { embedded: Number(b?.embedded ?? 0), failed: Number(b?.failed ?? 0), remaining: Number(b?.remaining ?? 0) };
}

export type FacetCounts = {
  total: number;
  status: { value: Status; count: number }[];
  sources: { id: string; repo: string; ref: string; count: number }[];
  no_source: number;
};

/** The order a skill moves through the statuses, which is the order of the chips. */
export const STATUS_CHIP_ORDER: Status[] = ['imported', 'needs_review', 'blocked', 'verified', 'installed'];

/** The same filters as the list, without paging or sort: counts are about the whole filtered set. */
export function buildFacetsQuery(filters: CatalogFilters): string {
  const params: string[] = [];
  const add = (key: string, value: string | undefined) => {
    const text = (value ?? '').trim();
    if (text) params.push(`${key}=${encodeURIComponent(text.slice(0, key === 'q' ? MAX_Q : 64))}`);
  };
  add('tag', filters.tag);
  add('collection', filters.collection);
  add('status', filters.status || undefined);
  add('q', filters.q);
  add('source_id', filters.sourceId);
  return params.join('&');
}

export async function getFacets(filters: CatalogFilters): Promise<FacetCounts> {
  const query = buildFacetsQuery(filters);
  const response = await authenticatedFetch(`${BASE}/facets${query ? `?${query}` : ''}`);
  if (!response.ok) throw await failure(response, 'Could not load the filter counts');
  const body = await response.json().catch(() => ({}));
  return {
    total: typeof body?.total === 'number' ? body.total : 0,
    status: Array.isArray(body?.status) ? body.status : [],
    sources: Array.isArray(body?.sources) ? body.sources : [],
    no_source: typeof body?.no_source === 'number' ? body.no_source : 0,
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


// ---- the playground: try a skill before enabling it ---------------------------------------------------------

export const TRIAL_MAX_PROMPT = 4000;

export const TRIAL_SCOPE_LABEL =
  'One model turn with the skill\u2019s instructions, then the same prompt without them. ' +
  'No tools and no reference files, and nothing was saved. It shows what the instructions do to an ' +
  'answer; it does not prove the skill works inside the full agent loop.';

export type TrialSide = { output: string; input_tokens: number; output_tokens: number; elapsed_ms: number };
export type TrialResult = {
  skill: { catalog_id: string; name: string; status: Status; content_hash: string; instruction_bytes: number };
  with_skill: TrialSide;
  without_skill: TrialSide;
  scope: string;
  persisted: boolean;
};

/**
 * Whether to OFFER the playground. Same safety gate as installing, except an installed skill can
 * still be tried. The server enforces the real rules.
 */
export function canTrial(
  status: Status,
  scans: { verdict: string; accepted_by: string | null }[],
): boolean {
  if (status === 'blocked') return false;
  const latest = scans[0];
  if (!latest) return false;
  if (latest.verdict === 'dangerous') return false;
  if (latest.verdict === 'warn') return Boolean(latest.accepted_by);
  return latest.verdict === 'pass';
}

export async function runTrial(catalogId: string, prompt: string): Promise<TrialResult> {
  if (!prompt.trim()) throw new SkillsAdminError('Type a prompt to try.', 422);
  if (prompt.length > TRIAL_MAX_PROMPT) {
    throw new SkillsAdminError(`A prompt can be at most ${TRIAL_MAX_PROMPT} characters.`, 422);
  }
  const response = await authenticatedFetch(`${BASE}/catalog/${encode(catalogId)}/trial`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt }),
  });
  if (!response.ok) throw await failure(response, 'Could not run the trial');
  return (await response.json()) as TrialResult;
}


// ---- registered GitHub sources -----------------------------------------------------------------------------

export type SyncStatus = 'never' | 'ok' | 'failed';

export type Source = {
  id: string;
  host: string;
  repo: string;
  ref: string;
  url: string;
  created_by: string;
  created_at: string;
  last_status: SyncStatus;
  last_commit: string | null;
  last_synced_at: string | null;
  last_error_code: string | null;
  total_files: number;
  importable: number;
  skipped: number;
  entries: number;
  installed: number;
};

export type SourcePage = { items: Source[]; total: number; limit: number; offset: number };

export type SyncResult = {
  ok: boolean;
  source_id: string;
  commit: string | null;
  total: number;
  created: number;
  already_present: number;
  skipped: number;
  failed: number;
  skip_reasons: Record<string, number>;
  duplicate_names: number;
  error_code: string | null;
};

/** Plain words for every short code the server can record, so the page never shows `rate_limit`. */
export const SOURCE_ERROR_LABEL: Record<string, string> = {
  network: 'could not reach GitHub',
  http: 'GitHub refused the request (often a wrong branch name: check the branch)',
  rate_limit: 'GitHub rate limit reached, try again later',
  redirect: 'the repository was renamed or moved; add it again under its new name',
  too_large: 'the repository is larger than the download limit',
  files: 'the repository holds more files than the limit',
  unpacked: 'the repository unpacks beyond the size limit',
  ratio: 'the archive expands suspiciously far beyond its size',
  archive: 'the archive could not be read',
  commit: 'GitHub did not return a valid commit',
  repository: 'the repository name is not valid',
  ref: 'the branch or tag name is not valid',
  partial: 'some skills could not be stored',
  internal: 'an unexpected error',
};

/** The same shape the server enforces: `owner/name`, no host, no path, no query. The server still decides. */
const REPO = /^(?:[A-Za-z0-9]|[A-Za-z0-9][A-Za-z0-9-]{0,98}[A-Za-z0-9])\/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/;
export function isValidRepo(value: string): boolean {
  const repo = (value ?? '').trim();
  return REPO.test(repo) && !repo.endsWith('.git') && !repo.split('/')[1]?.match(/^\.+$/);
}

export type SuggestedSource = { repo: string; ref: string; why: string; registered: boolean };
export type SuggestedSources = { items: SuggestedSource[]; registered: number; missing: number };
export type SuggestedAddResult = { added: number; already_registered: number; failed: number };

/** The curated list of well-known public skill repositories, marked with what is already registered. */
export async function getSuggestedSources(): Promise<SuggestedSources> {
  const response = await authenticatedFetch(`${BASE}/suggested-sources`);
  if (!response.ok) throw await failure(response, 'Could not load the suggested sources');
  const body = await response.json().catch(() => ({}));
  return {
    items: Array.isArray(body?.items) ? (body.items as SuggestedSource[]) : [],
    registered: typeof body?.registered === 'number' ? body.registered : 0,
    missing: typeof body?.missing === 'number' ? body.missing : 0,
  };
}

/** Register one suggestion, or every missing one. Downloads and installs nothing. */
export async function addSuggestedSources(repo?: string): Promise<SuggestedAddResult> {
  const response = await authenticatedFetch(`${BASE}/suggested-sources/add`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(repo ? { repo } : {}),
  });
  if (!response.ok) throw await failure(response, 'Could not add the suggested sources');
  const body = await response.json().catch(() => ({}));
  return {
    added: typeof body?.added === 'number' ? body.added : 0,
    already_registered: typeof body?.already_registered === 'number' ? body.already_registered : 0,
    failed: typeof body?.failed === 'number' ? body.failed : 0,
  };
}

export async function listSources(): Promise<SourcePage> {
  const response = await authenticatedFetch(`${BASE}/sources`);
  if (!response.ok) throw await failure(response, 'Could not load the sources');
  const body = await response.json().catch(() => ({}));
  return {
    items: Array.isArray(body?.items) ? (body.items as Source[]) : [],
    total: typeof body?.total === 'number' ? body.total : 0,
    limit: typeof body?.limit === 'number' ? body.limit : 100,
    offset: typeof body?.offset === 'number' ? body.offset : 0,
  };
}

export async function addSource(repo: string, ref = 'main'): Promise<{ source: Source; created: boolean }> {
  const cleanRepo = (repo ?? '').trim();
  if (!isValidRepo(cleanRepo)) throw new SkillsAdminError('Use the form owner/name, for example levalencia/agent-god-mode.', 422);
  const response = await authenticatedFetch(`${BASE}/sources`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ repo: cleanRepo, ref: (ref ?? '').trim() || 'main' }),
  });
  if (!response.ok) throw await failure(response, 'Could not add the source');
  return { source: (await response.json()) as Source, created: response.status === 201 };
}

export async function syncSource(sourceId: string): Promise<SyncResult> {
  const response = await authenticatedFetch(`${BASE}/sources/${encode(sourceId)}/sync`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  });
  if (!response.ok) throw await failure(response, 'Could not sync the source');
  return (await response.json()) as SyncResult;
}

export async function deleteSource(sourceId: string): Promise<{ id: string; entries_detached: number }> {
  const response = await authenticatedFetch(`${BASE}/sources/${encode(sourceId)}`, { method: 'DELETE' });
  if (!response.ok) throw await failure(response, 'Source');
  return (await response.json()) as { id: string; entries_detached: number };
}

export function relativeTime(iso: string | null, now: Date = new Date()): string {
  if (!iso) return 'never';
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return 'unknown';
  const seconds = Math.max(0, Math.floor((now.getTime() - then) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'} ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? '' : 's'} ago`;
  const days = Math.floor(hours / 24);
  return days === 1 ? 'yesterday' : `${days} days ago`;
}

const fmt = (n: number) => n.toLocaleString('en-US');

/** One honest line about a source: never synced, synced at a commit with counts, or failed (and the last good commit). */
export function describeSync(s: Source, now: Date = new Date()): string {
  const last = s.last_commit ? ` · last good ${s.last_commit.slice(0, 7)}` : '';
  if (s.last_status === 'never') return 'Never synced';
  if (s.last_status === 'failed') {
    const why = SOURCE_ERROR_LABEL[s.last_error_code ?? ''] ?? 'the sync failed';
    return `Sync failed: ${why}${last}`;
  }
  return `Synced ${relativeTime(s.last_synced_at, now)} at ${(s.last_commit ?? '').slice(0, 7)} · ${fmt(s.importable)} importable, ${fmt(s.skipped)} skipped`;
}

/**
 * Names that more than one DIFFERENT catalog entry carries. The catalog keys entries by repository, path and
 * file hash, never by name, so two skills can legitimately share a name (e.g. a NestJS and a Java
 * `clean-architecture`). The card uses this to say so instead of looking like a duplicate.
 */
export function sharedNames(items: Pick<CatalogItem, 'catalog_id' | 'display_name'>[]): Set<string> {
  const idsByName = new Map<string, Set<string>>();
  for (const item of items) {
    const key = item.display_name.toLowerCase();
    const ids = idsByName.get(key) ?? new Set<string>();
    ids.add(item.catalog_id);
    idsByName.set(key, ids);
  }
  return new Set([...idsByName].filter(([, ids]) => ids.size > 1).map(([name]) => name));
}

/** The folder that holds a skill file, which is what tells same-named skills apart. */
export function shortPath(path: string): string {
  const parts = path.split('/');
  parts.pop();
  return parts.length ? parts.join('/') : '(repository root)';
}
