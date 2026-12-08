// Telemetry shared by the Edge Functions (Q-MNT-1, Q-SEC-4).
import { assertEquals } from 'jsr:@std/assert@1'
import { requestRecord, traceOf } from './trace.ts'

const URL_ = 'http://x/functions/v1/orders'

Deno.test('Given a traceparent, When a request arrives, Then its trace id is kept, so one order can be followed across systems', () => {
  const trace = 'a'.repeat(32)
  assertEquals(traceOf(new Request(URL_, { headers: { traceparent: `00-${trace}-${'b'.repeat(16)}-01` } })).trace_id, trace)
})

Deno.test('Given no or a malformed traceparent, When a request arrives, Then a new trace id is made, so every log line has one', () => {
  assertEquals(traceOf(new Request(URL_)).trace_id.length, 32)
  assertEquals(traceOf(new Request(URL_, { headers: { traceparent: 'garbage' } })).trace_id.length, 32)
  assertEquals(traceOf(new Request(URL_)).span_id.length, 16)
})

Deno.test('Given a finished request, When it is logged, Then the record has method, status, latency, codes and trace ids, and no body', () => {
  const req = new Request(URL_, { method: 'POST', body: JSON.stringify({ customer_name: 'Lê Hương', message: 'ít cơm' }) })
  const rec = requestRecord('order_api', req, 201, Date.now() - 5, { trace_id: 't'.repeat(32), span_id: 's'.repeat(16) }, { op: 'add' })
  assertEquals(Object.keys(rec).sort(), ['event', 'latency_ms', 'method', 'op', 'span_id', 'status', 'trace_id'])
  assertEquals([rec.event, rec.method, rec.status, (rec as Record<string, unknown>).op], ['order_api', 'POST', 201, 'add'])
  const line = JSON.stringify(rec)
  assertEquals(line.includes('Hương') || line.includes('ít cơm'), false)
})
