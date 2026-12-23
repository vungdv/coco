// Order API query → customer_open_orders arguments (order-ledger 11, ADR-0039). Pure: unit tested.
// The restaurant is always the API key's (restaurants 3.1): a restaurant in the query is never read.

export function readArgs(q: URLSearchParams, restaurantId: string) {
  const before = q.get('placed_before')
  return {
    p_restaurant_id: restaurantId,
    p_customer_id: q.get('customer_id')!.trim(),
    p_from: q.get('from')!,
    p_placed_before: before === null ? null : new Date(before).toISOString(), // absent: as the orders are now
  }
}
