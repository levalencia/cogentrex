import type { LogEntry } from '$lib/types';

export type LogTone = 'info' | 'warn' | 'error';
export type LogLine = { text: string; tone: LogTone; runShort: string };

const humanize = (value: string): string => value.replaceAll('_', ' ');

/** Only these fields of the payload are ever read; hashes, ids and sizes are never shown. */
function detailOf(entry: LogEntry): string {
  const outer = entry.data && typeof entry.data === 'object' ? entry.data : {};
  const inner = (outer as Record<string, unknown>).data;
  const payload = inner && typeof inner === 'object' ? (inner as Record<string, unknown>) : {};
  const event = entry.event ?? '';
  if (event.startsWith('tool_') || event === 'policy_decided' || event.startsWith('approval_')) {
    const name = payload.name;
    return typeof name === 'string' ? name : '';
  }
  if (event === 'run_stopped') {
    const reason = payload.reason;
    return typeof reason === 'string' ? reason : '';
  }
  return '';
}

/** One readable line for a live log entry: "tool call requested · calculator · iter 2". */
export function formatLogLine(entry: LogEntry): LogLine {
  const parts: string[] = [entry.event ? humanize(entry.event) : '(unnamed event)'];
  const detail = detailOf(entry);
  if (detail) parts.push(detail);
  if (typeof entry.iteration === 'number') parts.push(`iter ${entry.iteration}`);
  const level = entry.level?.toLowerCase();
  const tone: LogTone = level === 'error' ? 'error' : level === 'warn' || level === 'warning' ? 'warn' : 'info';
  return {
    text: parts.join(' · '),
    tone,
    runShort: typeof entry.run_id === 'string' ? entry.run_id.slice(0, 8) : '',
  };
}

export const logCopyText = (logs: LogEntry[]): string =>
  logs.map((l) => `${l.ts ?? ''} [${l.level ?? ''}] ${formatLogLine(l).text}`).join('\n');
