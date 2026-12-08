// W3C Trace Context and one structured log line per request, shared by the Edge Functions.
// A log line never holds a request or response body: no customer names, messages or transcripts (Q-SEC-4).
const TRACEPARENT = /^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$/

const hex = (bytes: number) =>
  [...crypto.getRandomValues(new Uint8Array(bytes))].map(b => b.toString(16).padStart(2, '0')).join('')

export type Trace = { trace_id: string; span_id: string }

/** The caller's trace id (a new one when it sent none) and a span id for this request. */
export function traceOf(req: Request): Trace {
  return { trace_id: TRACEPARENT.exec(req.headers.get('traceparent') ?? '')?.[1] ?? hex(16), span_id: hex(8) }
}

/** The log record of one request. `extra` is for codes and ids only (an op, an error code), never for content. */
export function requestRecord(event: string, req: Request, status: number, startedMs: number, trace: Trace,
  extra: Record<string, string | number | undefined> = {}) {
  return { event, method: req.method, status, latency_ms: Date.now() - startedMs, ...extra, ...trace }
}

/** Writes one JSON line to the function log (stdout of the Edge Function, collected by Supabase). */
export const logRequest = (...args: Parameters<typeof requestRecord>) => console.log(JSON.stringify(requestRecord(...args)))
