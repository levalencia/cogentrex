import { authenticatedFetch } from '$lib/auth';

export type Project = {
  project_id: string;
  is_default: boolean;
  enabled_skills: number;
  created_at: string | null;
};

/** The same rule the backend enforces (see backend/app/services/projects.py). */
export const PROJECT_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
export const PROJECT_ID_HELP =
  'Use letters, digits, ".", "_" or "-". Start with a letter or digit. Up to 100 characters.';

const FALLBACK: Project = { project_id: 'default', is_default: true, enabled_skills: 0, created_at: null };

export const normalizeProjectId = (value: string): string =>
  typeof value === 'string' ? value.trim() : '';

export const isValidProjectId = (value: string): boolean =>
  typeof value === 'string' && PROJECT_ID_PATTERN.test(normalizeProjectId(value));

async function failure(response: Response, what: string): Promise<Error> {
  if (response.status === 422) {
    try {
      const body = await response.json();
      const first = Array.isArray(body?.detail) ? body.detail[0]?.msg : undefined;
      if (typeof first === 'string' && first) return new Error(first.replace(/^Value error, /, ''));
    } catch {
      /* fall through */
    }
  }
  return new Error(`${what} (${response.status})`);
}

export async function listProjects(): Promise<Project[]> {
  const response = await authenticatedFetch('/api/projects');
  if (!response.ok) throw await failure(response, 'Could not load projects');
  const body = await response.json().catch(() => ({}));
  const items = Array.isArray(body?.items) ? (body.items as Project[]) : [];
  return items.length ? items : [FALLBACK];
}

export async function createProject(name: string): Promise<{ project: Project; created: boolean }> {
  const projectId = normalizeProjectId(name);
  if (!isValidProjectId(projectId)) throw new Error(PROJECT_ID_HELP);
  const response = await authenticatedFetch('/api/projects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_id: projectId }),
  });
  if (!response.ok) throw await failure(response, 'Could not create the project');
  const body = await response.json();
  const { created, ...project } = body as Project & { created: boolean };
  return { project, created: created === true };
}
