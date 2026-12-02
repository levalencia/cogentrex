import { describe, expect, it } from 'vitest';
import { formatLogLine, logCopyText } from './log-format';
import type { LogEntry } from './types';

const entry = (over: Partial<LogEntry> = {}): LogEntry => ({
  ts: '14:03:22',
  level: 'info',
  event: 'model_response',
  iteration: 2,
  ...over,
});

describe('formatLogLine', () => {
  it('shows the event kind and the iteration', () => {
    expect(formatLogLine(entry()).text).toBe('model response · iter 2');
  });

  it('omits the iteration when the entry has none (older entries, other loggers)', () => {
    expect(formatLogLine(entry({ iteration: undefined })).text).toBe('model response');
  });

  it('keeps a zero iteration: it is the run-level row, not "missing"', () => {
    expect(formatLogLine(entry({ iteration: 0, event: 'run_started' })).text).toBe(
      'run started · iter 0',
    );
  });

  it('turns underscores into spaces', () => {
    expect(formatLogLine(entry({ event: 'tool_call_requested' })).text).toBe(
      'tool call requested · iter 2',
    );
  });

  it('adds the tool name for tool events when the payload carries one', () => {
    const line = formatLogLine(
      entry({ event: 'tool_call_requested', data: { data: { name: 'calculator' } } }),
    );
    expect(line.text).toBe('tool call requested · calculator · iter 2');
  });

  it('adds the stop reason to run_stopped', () => {
    const line = formatLogLine(
      entry({ event: 'run_stopped', data: { data: { reason: 'provider_length_limit' } } }),
    );
    expect(line.text).toBe('run stopped · provider_length_limit · iter 2');
  });

  it('never prints values it was not designed to show', () => {
    const line = formatLogLine(
      entry({
        event: 'tool_call_completed',
        data: { data: { name: 'calc', output_hash: 'abc123', arguments_hash: 'zzz' } },
      }),
    );
    expect(line.text).not.toContain('abc123');
    expect(line.text).not.toContain('zzz');
  });

  it('tolerates an entry with no event name at all', () => {
    expect(formatLogLine({ ts: '1', level: 'info' }).text).toBe('(unnamed event)');
  });

  it('tolerates data that is not an object', () => {
    expect(() =>
      formatLogLine(entry({ event: 'tool_call_requested', data: 'oops' as never })),
    ).not.toThrow();
  });

  it('maps levels to a tone for colouring', () => {
    expect(formatLogLine(entry({ level: 'error' })).tone).toBe('error');
    expect(formatLogLine(entry({ level: 'warn' })).tone).toBe('warn');
    expect(formatLogLine(entry({ level: 'warning' })).tone).toBe('warn');
    expect(formatLogLine(entry({ level: 'info' })).tone).toBe('info');
    expect(formatLogLine(entry({ level: undefined })).tone).toBe('info');
  });

  it('exposes the run id so a line can be tied to a run', () => {
    expect(formatLogLine(entry({ run_id: 'abcdef12-3456' })).runShort).toBe('abcdef12');
    expect(formatLogLine(entry()).runShort).toBe('');
  });
});

describe('logCopyText', () => {
  it('copies one readable line per entry', () => {
    const text = logCopyText([entry(), entry({ event: 'run_stopped', iteration: 2, level: 'error' })]);
    expect(text.split('\n')).toEqual([
      '14:03:22 [info] model response · iter 2',
      '14:03:22 [error] run stopped · iter 2',
    ]);
  });

  it('is empty for no entries', () => {
    expect(logCopyText([])).toBe('');
  });
});
