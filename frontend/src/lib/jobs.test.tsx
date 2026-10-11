import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';
import type { JobOut } from '@/api/types';
import { createTestQueryClient, jsonResponse, mockFetch } from '@/test/utils';
import { jobPollInterval, useJob, waitForJob } from './jobs';

function job(status: JobOut['status'], extra: Partial<JobOut> = {}): JobOut<{ image_ids: string[] }> {
  return {
    id: 'job-1',
    type: 'preview.generate',
    status,
    progress: status === 'succeeded' ? 1 : status === 'running' ? 0.4 : 0,
    progress_message: status === 'running' ? 'Generating' : null,
    result: status === 'succeeded' ? { image_ids: ['img-1'] } : null,
    error: status === 'failed' ? { code: 'preview.structure_failed', message: 'Struktur berubah' } : null,
    attempts: 1,
    created_at: '2026-10-05T00:00:00Z',
    started_at: null,
    finished_at: null,
    entity_type: 'generation',
    entity_id: 'gen-1',
    ...extra,
  } as JobOut<{ image_ids: string[] }>;
}

/** Serves the given statuses in order (the last one repeats). */
function serveSequence(statuses: Array<JobOut['status'] | 404>) {
  let i = 0;
  return mockFetch([
    {
      method: 'GET',
      path: '/api/v1/jobs/job-1',
      handler: () => {
        const s = statuses[Math.min(i, statuses.length - 1)]!;
        i += 1;
        return s === 404
          ? jsonResponse({ error: { code: 'job.not_found', message: 'Tidak ada', details: null } }, { status: 404 })
          : jsonResponse(job(s));
      },
    },
    { method: 'POST', path: '/api/v1/jobs/job-1/cancel', body: job('cancelled') },
  ]);
}

function wrapper() {
  const client = createTestQueryClient();
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe('jobPollInterval', () => {
  it('backs off from 0.5 s by ×1.5 up to 3 s', () => {
    expect([0, 1, 2, 3, 4, 5, 10].map(jobPollInterval)).toEqual([500, 750, 1125, 1688, 2531, 3000, 3000]);
    expect(jobPollInterval(-3)).toBe(500);
  });
});

describe('useJob', () => {
  it('polls until the job succeeds and fires onSuccess exactly once', async () => {
    const http = serveSequence(['running', 'succeeded']);
    const onSuccess = vi.fn();
    const onSettled = vi.fn();
    const { result } = renderHook(() => useJob<{ image_ids: string[] }>('job-1', { initialJob: job('queued'), onSuccess, onSettled }), {
      wrapper: wrapper(),
    });
    expect(result.current.status).toBe('queued');
    expect(result.current.isRunning).toBe(true);
    await waitFor(() => expect(result.current.status).toBe('succeeded'), { timeout: 4000 });
    expect(result.current.result).toEqual({ image_ids: ['img-1'] });
    expect(result.current.progress).toBe(1);
    expect(result.current.isTerminal).toBe(true);
    expect(result.current.isPolling).toBe(false);
    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(onSettled).toHaveBeenCalledTimes(1);
    const calls = http.calls.length;
    await new Promise((r) => setTimeout(r, 900));
    expect(http.calls.length).toBe(calls); // stopped polling
  });

  it('reports failures with the job error', async () => {
    serveSequence(['failed']);
    const onError = vi.fn();
    const { result } = renderHook(() => useJob('job-1', { onError }), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isFailed).toBe(true));
    expect(result.current.error).toEqual({ code: 'preview.structure_failed', message: 'Struktur berubah' });
    expect(result.current.result).toBeNull();
    expect(onError).toHaveBeenCalledTimes(1);
  });

  it('stops when the job no longer exists', async () => {
    const http = serveSequence([404]);
    const { result } = renderHook(() => useJob('job-1'), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isFailed).toBe(true));
    expect(result.current.error?.code).toBe('job.not_found');
    expect(result.current.isPolling).toBe(false);
    await new Promise((r) => setTimeout(r, 700));
    expect(http.calls).toHaveLength(1);
  });

  it('does nothing without a job id', () => {
    const http = mockFetch([]);
    const { result } = renderHook(() => useJob(null), { wrapper: wrapper() });
    expect(result.current).toMatchObject({ job: undefined, status: undefined, isPolling: false, error: null, progress: 0 });
    expect(http.calls).toHaveLength(0);
  });

  it('cancels', async () => {
    const http = serveSequence(['running']);
    const { result } = renderHook(() => useJob('job-1'), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.status).toBe('running'));
    await act(async () => {
      await result.current.cancel();
    });
    expect(http.calls.some((c) => c.method === 'POST' && c.url.pathname === '/api/v1/jobs/job-1/cancel')).toBe(true);
  });
});

describe('waitForJob', () => {
  it('resolves with the terminal job and reports updates', async () => {
    serveSequence(['running', 'succeeded']);
    const updates: string[] = [];
    const done = await waitForJob('job-1', { onUpdate: (j) => updates.push(j.status) });
    expect(done.status).toBe('succeeded');
    expect(updates).toEqual(['running', 'succeeded']);
  });

  it('rejects on abort and on a missing job', async () => {
    serveSequence(['running']);
    const controller = new AbortController();
    const pending = waitForJob('job-1', { signal: controller.signal });
    setTimeout(() => controller.abort(), 50);
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });

    serveSequence([404]);
    await expect(waitForJob('job-1')).rejects.toMatchObject({ status: 404 });
  });
});
