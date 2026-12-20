// Zalo login API for the Zalo reader (docs/specs/preorder/2.design-headless-login.md, contract: openapi.yaml).
// Routing, validation and HTTP mapping only: the store is injected, and it acts for the API key's restaurant.
import { problem } from '../_shared/problem.ts'

export interface LoginQrStore {
  /** Replace the restaurant's stored code. */
  put(image: string, capturedAt: string, expiresAt: string): Promise<void>
  /** Remove it; fine when there is none. */
  clear(): Promise<void>
}

export const QR_MAX_BYTES = 200_000 // the longest image (data URL) the table accepts
const MAX_BODY = QR_MAX_BYTES + 1_000
const PNG_PREFIX = 'data:image/png;base64,'
const BASE64 = /^[A-Za-z0-9+/]+={0,2}$/
const WITH_ZONE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|z|[+-]\d{2}:\d{2})$/

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const validation = (fields: Record<string, string>) => problem(422, 'Validation failed', { error: 'validation_failed', fields })
const instant = (v: unknown) => (typeof v === 'string' && WITH_ZONE.test(v) ? Date.parse(v) : NaN)

export async function handle(req: Request, store: LoginQrStore): Promise<Response> {
  // The gateway may or may not keep the /functions/v1 prefix: route on what follows the function name.
  const target = (new URL(req.url).pathname.split('/zalo-login')[1] ?? '').replace(/^\/|\/$/g, '')
  if (target !== 'qr') return problem(404, 'Not Found')

  if (req.method === 'DELETE') {
    await store.clear()
    return new Response(null, { status: 204 })
  }
  if (req.method !== 'PUT') return problem(405, 'Method Not Allowed', {}, { allow: 'PUT, DELETE' })

  const text = await req.text()
  if (text.length > MAX_BODY) return problem(413, 'Payload Too Large')
  let b: unknown
  try {
    b = JSON.parse(text)
  } catch {
    return problem(400, 'Malformed JSON')
  }
  if (!isObject(b)) return validation({ body: 'must be a JSON object' })

  const f: Record<string, string> = {}
  const image = b.image
  if (typeof image !== 'string' || !image.startsWith(PNG_PREFIX) || !BASE64.test(image.slice(PNG_PREFIX.length))) {
    f.image = `must be a ${PNG_PREFIX}… URL`
  } else if (image.length > QR_MAX_BYTES) {
    return problem(413, 'Payload Too Large')
  }
  const captured = instant(b.captured_at), expires = instant(b.expires_at)
  if (Number.isNaN(captured)) f.captured_at = 'must be a time with a zone'
  if (Number.isNaN(expires)) f.expires_at = 'must be a time with a zone'
  else if (!Number.isNaN(captured) && expires <= captured) f.expires_at = 'must be after captured_at'
  if (Object.keys(f).length) return validation(f)

  await store.put(image as string, b.captured_at as string, b.expires_at as string)
  return new Response(null, { status: 204 })
}
