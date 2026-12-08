import { describe, expect, it } from 'vitest'
import { cleanName, findMatches, nameKey } from './nameMatch'
import { normalize } from './orders'

const order = (id: string, name: string, delivered = false) => normalize({
  id, customer_name: name, delivery_date: '2030-04-01', delivered, delivered_at: null, created_at: 'c', quantity: 2,
})

describe('walk-in name matching (spec v3.2)', () => {
  it.each([
    ['Hương Lê', 'Lê Hương'], ['lê hương', 'Lê Hương'], ['Chị Mai', 'Mai'], ['  Lê   Hương. ', 'Lê Hương'],
    ['Lê Hương'.normalize('NFD'), 'Lê Hương'],
  ])('Given %s and %s, Then they are the same customer', (a, b) => expect(nameKey(a)).toBe(nameKey(b)))

  it.each([
    ['Minh Anh', 'Anh Minh'],   // a trailing "Anh" is a given name
    ['Le Huong', 'Lê Hương'],   // accents count
    ['Hương', 'Lê Hương'],      // part of a name must not block a new customer
  ])('Given %s and %s, Then they are different customers', (a, b) => expect(nameKey(a)).not.toBe(nameKey(b)))

  it('Given a title alone, Then it is kept as the name', () => expect(nameKey('Anh')).toBe('anh'))

  it('Given delivered and open orders with the name, Then only open ones match', () => {
    const list = [order('1', 'Lê Hương', true), order('2', 'Hương Lê'), order('3', 'Lan')]
    expect(findMatches(list, 'Lê Hương').map(o => o.id)).toEqual(['2'])
  })

  it('Given nothing but punctuation, Then nothing matches and the name is empty', () => {
    expect(findMatches([order('1', 'Lan')], ' . ')).toEqual([])
    expect(cleanName(' . ')).toBe('')
  })
})
