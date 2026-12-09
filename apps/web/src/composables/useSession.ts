import { ref } from 'vue'
import type { MessageKey } from '../i18n'
import { checkAccess, forgetRestaurantData } from '../lib/access'
import { hasBackend, myRestaurantId, supabase } from '../lib/supabase'

export type SessionState = 'loading' | 'signedout' | 'denied' | 'setpassword' | 'ok'
let passwordSet = false
export const sessionState = ref<SessionState>(hasBackend ? 'loading' : 'ok')

type User = { id: string } | null | undefined
let current: User = null
let seq = 0 // the latest auth event wins

// Access is membership of a restaurant (restaurants 1.3), checked on start, sign-in and every token refresh (1.4).
function apply(user: User) {
  const n = ++seq
  current = user
  if (!user) { forgetRestaurantData(localStorage); sessionState.value = 'signedout'; return } // restaurants 1.5
  if (fromEmailLink && !passwordSet) { sessionState.value = 'setpassword'; return }
  if (sessionState.value !== 'ok') sessionState.value = 'loading'
  setTimeout(async () => { // outside the auth callback: supabase-js deadlocks on calls made inside it
    const access = await checkAccess(user.id, myRestaurantId, localStorage)
    if (n !== seq) return
    if (access === 'member') sessionState.value = 'ok'
    else if (access === 'none') sessionState.value = 'denied'
    // 'unknown': offline with no remembered answer; keep waiting and ask again when the connection returns
  })
}

// Invite / recovery links arrive as #access_token=...&type=invite|recovery; supabase-js clears the hash,
// so remember it before the client initialises.
const fromEmailLink = /[#&]type=(invite|recovery)\b/.test(location.hash)

export function initSession() {
  if (!supabase) return
  supabase.auth.getSession().then(({ data }) => apply(data.session?.user))
  supabase.auth.onAuthStateChange((_e, s) => apply(s?.user)) // token refresh is silent (S15)
  window.addEventListener('online', () => { if (current && sessionState.value === 'loading') apply(current) })
}

/** Resolves to a message key on failure, null on success. */
export async function signIn(email: string, password: string): Promise<MessageKey | null> {
  const { error } = await supabase!.auth.signInWithPassword({ email, password })
  return error ? 'login.invalid' : null
}

export async function signOut() {
  forgetRestaurantData(localStorage) // restaurants 1.5, even if the sign-out request fails offline
  await supabase?.auth.signOut()
}

export async function setPassword(password: string): Promise<string | null> {
  const { error } = await supabase!.auth.updateUser({ password })
  if (error) return error.message
  passwordSet = true
  const { data } = await supabase!.auth.getSession()
  apply(data.session?.user)
  return null
}
