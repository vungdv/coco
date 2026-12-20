import { describe, expect, it } from 'vitest'
import { msUntilExpiry, validQr } from './loginQr'

const NOW = Date.parse('2026-12-20T10:00:00Z')
const png = 'data:image/png;base64,AAAA'
const at = (s: number) => new Date(NOW + s * 1000).toISOString()

describe('validQr', () => {
  it('Given a code that expires in the future, Then it is shown (9.1)', () => {
    expect(validQr({ image: png, expiresAt: at(30) }, NOW)).not.toBeNull()
  })
  it('Given a code past its expiry, e.g. left by a crashed reader, Then nothing is shown (9.3, 9.4)', () => {
    expect(validQr({ image: png, expiresAt: at(-1) }, NOW)).toBeNull()
    expect(validQr({ image: png, expiresAt: at(0) }, NOW)).toBeNull()
  })
  it('Given no stored code, Then nothing is shown (9.4)', () => {
    expect(validQr(null, NOW)).toBeNull()
  })
  it('Given an image that is not a PNG data URL, Then it is never used as an image source', () => {
    expect(validQr({ image: 'https://evil.example/x.png', expiresAt: at(30) }, NOW)).toBeNull()
    expect(validQr({ image: 'javascript:alert(1)', expiresAt: at(30) }, NOW)).toBeNull()
  })
  it('Given an unreadable expiry time, Then nothing is shown', () => {
    expect(validQr({ image: png, expiresAt: 'soon' }, NOW)).toBeNull()
  })
})

describe('msUntilExpiry', () => {
  it('Given a code with 30 s left, Then the timer waits 30 s; once past, 0', () => {
    expect(msUntilExpiry({ image: png, expiresAt: at(30) }, NOW)).toBe(30_000)
    expect(msUntilExpiry({ image: png, expiresAt: at(-5) }, NOW)).toBe(0)
  })
})
