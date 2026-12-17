// Order API body → place_order_line arguments (docs/specs/order-ledger). Pure: unit tested.
// The restaurant is always the API key's (restaurants 3.1): a restaurant_id in the body is never read.

export function placeArgs(body: Record<string, unknown>, restaurantId: string) {
  return {
    p_delivery_date: body.delivery_date as string,
    p_op: (body.op as string | undefined) ?? 'add',
    p_quantity: (body.quantity as number | undefined) ?? null,
    p_customer_name: (body.customer_name as string | undefined)?.trim() ?? null,
    p_customer_id: (body.customer_id as string | undefined)?.trim() ?? null,
    p_source: (body.source as string | undefined) ?? 'api',
    p_external_id: (body.external_id as string | null | undefined) ?? null,
    p_message: (body.message as string | undefined) ?? '',
    // omitted -> now() on create; ignored when comparing a replay
    p_placed_at: body.placed_at === undefined ? null : new Date(body.placed_at as string).toISOString(),
    p_restaurant_id: restaurantId,
    p_nearest_open: body.next_open_order === true, // order-ledger 9.1: an opt-in; absent means the day named
    p_note_opens: body.note_opens_order === true, // order-ledger 4.4: an opt-in; absent means a note needs an open order
    // order-ledger 10: what to store when nothing is open; absent means no_open_order (2.4). validate() allows only these
    p_on_no_open: body.on_no_open_order === 'add' || body.on_no_open_order === 'note' ? body.on_no_open_order : null,
  } // `delivered` is never written here (order-ledger 7.2)
}
