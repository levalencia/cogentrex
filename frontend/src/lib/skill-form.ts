/**
 * Validation for the create-skill form. These rules mirror the backend (`app/skills/builder.py`,
 * `app/skills/parser.py` and `routes/skills.py`) so a user sees the reason before the server says
 * no. The server stays the authority; this only saves a round trip and explains in plain words.
 */
export const MAX_REFERENCES = 32;
export const MAX_REFERENCE_BYTES = 65_536;
export const MAX_TERMS = 32;
export const MAX_TERM_LENGTH = 128;
export const MAX_TAGS = 32;
export const MAX_TAG_LENGTH = 64;
export const NAME_PATTERN = /^[a-z0-9][a-z0-9._-]{0,99}$/;

export const NAME_HELP =
  'Use lowercase letters, digits, ".", "_" or "-". Start with a letter or digit. Up to 100 characters.';

/** "a, b,, a " -> ["a", "b"]: trimmed, empty entries and repeats removed, order kept. */
export function splitList(value: string): string[] {
  return [...new Set(value.split(',').map((item) => item.trim()).filter(Boolean))];
}

export const byteLength = (text: string): number => new TextEncoder().encode(text).length;

export function validateName(name: string): string {
  if (!name) return '';
  return NAME_PATTERN.test(name) ? '' : NAME_HELP;
}

export function validateTerms(label: string, terms: string[], max = MAX_TERMS, maxLength = MAX_TERM_LENGTH): string {
  if (terms.length > max) return `${label}: at most ${max} entries.`;
  if (terms.some((t) => t.length > maxLength)) return `${label}: each entry must be at most ${maxLength} characters.`;
  return '';
}

/** A path is safe when it stays inside the skill: relative, POSIX, no "..", no drive or home. */
export function validatePath(path: string): string {
  const p = path.trim();
  if (!p) return 'Every file needs a path.';
  const bad =
    p.includes('\\') ||
    p.includes('\0') ||
    p.startsWith('/') ||
    p.startsWith('~') ||
    /^[A-Za-z]:/.test(p) ||
    p.split('/').some((part) => part === '' || part === '.' || part === '..') ||
    byteLength(p) > 1024;
  return bad ? `"${path}" is not a path inside the skill (no "..", no leading "/", no backslashes).` : '';
}

export type FileDraft = { path: string; content: string };

export function validateFiles(files: FileDraft[]): string {
  if (files.length > MAX_REFERENCES) return `At most ${MAX_REFERENCES} files.`;
  const seen = new Set<string>();
  for (const file of files) {
    const pathError = validatePath(file.path);
    if (pathError) return pathError;
    if (seen.has(file.path.trim())) return `Two files have the same path: ${file.path.trim()}.`;
    seen.add(file.path.trim());
    if (file.content.includes('\0')) return `${file.path}: looks like a binary file.`;
    if (byteLength(file.content) > MAX_REFERENCE_BYTES) return `${file.path}: larger than 64 KB.`;
  }
  return '';
}
