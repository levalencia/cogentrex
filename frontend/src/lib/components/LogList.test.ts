import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import LogList from './LogList.svelte';
import type { LogEntry } from '$lib/types';

afterEach(cleanup);

const logs: LogEntry[] = [
  { ts: '14:03:20', level: 'info', event: 'run_started', iteration: 0, run_id: 'aaaaaaaa-1111' },
  {
    ts: '14:03:21',
    level: 'info',
    event: 'tool_call_requested',
    iteration: 1,
    run_id: 'aaaaaaaa-1111',
    data: { data: { name: 'calculator' } },
  },
  { ts: '14:03:23', level: 'error', event: 'run_stopped', iteration: 1, run_id: 'aaaaaaaa-1111',
    data: { data: { reason: 'provider_error' } } },
];

describe('LogList', () => {
  it('shows what each event is instead of one repeated label', () => {
    render(LogList, { props: { logs } });
    expect(screen.getByText('run started · iter 0')).toBeTruthy();
    expect(screen.getByText('tool call requested · calculator · iter 1')).toBeTruthy();
    expect(screen.getByText('run stopped · provider_error · iter 1')).toBeTruthy();
    expect(screen.queryByText('runtime_event')).toBeNull();
  });

  it('counts the events', () => {
    render(LogList, { props: { logs } });
    expect(screen.getByText('3 events')).toBeTruthy();
  });

  it('colours an error line differently from an info line', () => {
    render(LogList, { props: { logs } });
    const rows = screen.getAllByTestId('log-row');
    expect(rows[0].getAttribute('data-tone')).toBe('info');
    expect(rows[2].getAttribute('data-tone')).toBe('error');
  });

  it('shows an empty state while waiting', () => {
    render(LogList, { props: { logs: [] } });
    expect(screen.getByText('Waiting for backend events…')).toBeTruthy();
  });

  it('Clear calls back', async () => {
    const onClear = vi.fn();
    render(LogList, { props: { logs, onClear } });
    await fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it('Copy writes one readable line per entry to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    render(LogList, { props: { logs } });
    await fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect(writeText).toHaveBeenCalledWith(
      [
        '14:03:20 [info] run started · iter 0',
        '14:03:21 [info] tool call requested · calculator · iter 1',
        '14:03:23 [error] run stopped · provider_error · iter 1',
      ].join('\n'),
    );
  });

  it('filters to a single run when asked', async () => {
    const mixed: LogEntry[] = [
      ...logs,
      { ts: '14:05:00', level: 'info', event: 'run_started', iteration: 0, run_id: 'bbbbbbbb-2222' },
    ];
    render(LogList, { props: { logs: mixed } });
    expect(screen.getAllByTestId('log-row')).toHaveLength(4);
    await fireEvent.click(screen.getByRole('checkbox', { name: /latest run only/i }));
    expect(screen.getAllByTestId('log-row')).toHaveLength(1);
  });
});
