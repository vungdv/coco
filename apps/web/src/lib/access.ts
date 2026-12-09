/**
 * Staff access comes from restaurant membership (restaurants 1.3, 1.4), not from the account's role. The last answer
 * is remembered per user, so a phone that starts offline still opens the board with its saved copy. Restaurant data
 * saved on the phone is removed on sign-out or lost access (restaurants 1.5).
 */
export type Access = 'member' | 'none' | 'unknown'
export type KeyValueStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem' | 'key' | 'length'>

const ACCESS_PREFIX = 'bpb:access:'
export const SAVED_ORDERS_PREFIX = 'bpb:orders:' // useOrders' saved copy, one per day

function removeByPrefix(store: KeyValueStore, prefixes: string[]) {
  const keys: string[] = []
  for (let i = 0; i < store.length; i++) {
    const k = store.key(i)
    if (k && prefixes.some(p => k.startsWith(p))) keys.push(k)
  }
  keys.forEach(k => store.removeItem(k))
}

/**
 * Asks the database for the caller's restaurant. 'unknown' means the question failed and this user has no remembered
 * answer: the caller keeps waiting rather than guessing either way.
 */
export async function checkAccess(
  userId: string, myRestaurantId: () => Promise<string | null>, store: KeyValueStore,
): Promise<Access> {
  let restaurantId: string | null
  try { restaurantId = await myRestaurantId() } catch {
    return store.getItem(ACCESS_PREFIX + userId) === 'member' ? 'member' : 'unknown'
  }
  if (restaurantId) {
    store.setItem(ACCESS_PREFIX + userId, 'member')
    return 'member'
  }
  store.removeItem(ACCESS_PREFIX + userId)
  removeByPrefix(store, [SAVED_ORDERS_PREFIX])
  return 'none'
}

/** On sign-out: remove the saved orders and every remembered answer. Language and demo data stay. */
export function forgetRestaurantData(store: KeyValueStore) {
  removeByPrefix(store, [SAVED_ORDERS_PREFIX, ACCESS_PREFIX])
}
