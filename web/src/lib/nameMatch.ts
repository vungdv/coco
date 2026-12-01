// "Is this customer already on the list?" for the walk-in form (spec v3.2 §4). Pure, unit tested.
// The whole name must be the same: case, word order and a leading title are ignored; accents are not.
import type { Order } from './orders'

// Only a leading one is dropped: these are also given names ("Minh Anh" is not "Anh Minh").
const TITLES = new Set(['chị', 'anh', 'em', 'cô', 'chú', 'bác', 'bà', 'ông', 'bạn'])

export function nameKey(name: string): string {
  const words = name.normalize('NFC').toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean)
  if (words.length > 1 && TITLES.has(words[0])) words.shift()
  return words.sort().join(' ')
}

/** The open orders (not delivered; deleted ones are never listed) whose customer has this name. */
export function findMatches(orders: Order[], name: string): Order[] {
  const key = nameKey(name)
  return key ? orders.filter(o => !o.delivered && nameKey(o.customer_name) === key) : []
}

/** The words heard, as a name: no trailing punctuation from speech recognition. */
export const cleanName = (heard: string) => heard.normalize('NFC').replace(/\s+/g, ' ').replace(/^[\s.,!?]+|[\s.,!?]+$/g, '')
