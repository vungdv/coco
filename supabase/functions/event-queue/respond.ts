// One request, from the key to the answer. Apart from index.ts, which needs a server and the environment, so that a
// refused key and a failing store can be tested.
import type { KeyAuth } from '../_shared/auth.ts'
import { problem } from '../_shared/problem.ts'
import { handle } from './handler.ts'
import { queueStore, type Rpc } from './store.ts'

/** The answer, and for an unexpected failure its message, for the log only. */
export async function respond(req: Request, authenticate: (req: Request) => Promise<KeyAuth | Response>, rpc: Rpc):
  Promise<{ res: Response; error?: string }> {
  try {
    const auth = await authenticate(req)
    if (auth instanceof Response) return { res: auth }
    return { res: await handle(req, queueStore(rpc, auth.restaurantId)) } // the key's restaurant
  } catch (e) {
    return { res: problem(500, 'Internal Server Error'), error: e instanceof Error ? e.message : String(e) }
  }
}
