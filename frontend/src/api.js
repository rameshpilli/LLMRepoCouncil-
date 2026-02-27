// API base URL — configurable via environment variable for K8s deployment.
// In dev, Vite proxies /api → http://localhost:8001.
// In production, set VITE_API_BASE to the backend service URL (e.g., http://backend-svc:8001/api).
const API_BASE = import.meta.env.VITE_API_BASE || '/api';

export async function listRuns() {
  const res = await fetch(`${API_BASE}/runs`);
  return res.json();
}

export async function getRun(runId) {
  const res = await fetch(`${API_BASE}/runs/${runId}`);
  return res.json();
}

/**
 * Tell the backend to cancel the currently running pipeline.
 */
export async function cancelRun() {
  try {
    const res = await fetch(`${API_BASE}/runs/cancel`, { method: 'POST' });
    return res.json();
  } catch (e) {
    console.error('Failed to send cancel request:', e);
    return { cancelled: false };
  }
}

/**
 * Start a streaming debate run. Returns an AbortController so the caller can cancel.
 *
 * Usage:
 *   const controller = startRunStream(params, onEvent)
 *   // to cancel:  controller.abort()
 */
export function startRunStream(params, onEvent) {
  const controller = new AbortController();

  // Run the async read loop — fire-and-forget
  (async () => {
    try {
      const res = await fetch(`${API_BASE}/runs/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(params),
        signal: controller.signal,
      });

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop();

        for (const rawLine of lines) {
          // Strip \r that proxies may inject
          const line = rawLine.replace(/\r/g, '');
          if (line.startsWith('data: ')) {
            try {
              const data = JSON.parse(line.slice(6));
              if (data.type === 'debate_turn') {
                console.log('[SSE] debate_turn received:', data.phase, data.agent, data);
              }
              onEvent(data.type, data);
            } catch (e) {
              console.error('Failed to parse SSE event:', e, 'raw:', line.slice(0, 200));
            }
          }
        }
      }
    } catch (e) {
      if (e.name === 'AbortError') {
        console.log('[SSE] Stream cancelled by user');
        onEvent('cancelled', { message: 'Pipeline cancelled by user' });
      } else {
        console.error('[SSE] Stream error:', e);
        onEvent('error', { message: e.message || 'Connection lost' });
      }
    }
  })();

  return controller;
}
