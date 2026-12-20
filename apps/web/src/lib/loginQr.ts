// The Zalo login QR code the reader stores for the restaurant (order-board 9.x, preorder ADR-0036).
// A latest value that is a login credential while valid: never saved on the phone (Q-SEC-11).

export interface LoginQr { image: string; expiresAt: string }

export interface LoginQrRepo {
  /** The restaurant's stored code, or null when there is none. */
  get(): Promise<LoginQr | null>
  /** Calls onChange when the stored code is replaced or deleted, and once the channel has joined. */
  subscribe(onChange: () => void): () => void
}

const PNG_PREFIX = 'data:image/png;base64,'

/** The code if it can be shown now: an image we trust as <img src>, not past its expiry (9.1, 9.3, 9.4). */
export function validQr(qr: LoginQr | null, now = Date.now()): LoginQr | null {
  if (!qr || !qr.image.startsWith(PNG_PREFIX)) return null
  const t = Date.parse(qr.expiresAt)
  return Number.isFinite(t) && t > now ? qr : null
}

/** Milliseconds until the code stops being valid, never negative. */
export function msUntilExpiry(qr: LoginQr, now = Date.now()): number {
  return Math.max(0, Date.parse(qr.expiresAt) - now)
}
