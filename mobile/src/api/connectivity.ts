/**
 * One shared answer to "can the server be reached right now?", for code outside React.
 *
 * The navigator already works this out — NetInfo for the radio, a capped `/health/` probe for the
 * server behind it (`reachability.ts`) — and holds it in React state to paint the online/offline
 * chip. But the write path (`capture.ts`) is not a component and cannot read that state, so it used
 * to attempt the network on every capture step and wait out the timeout before falling to the
 * queue — even when the handset already knew there was no signal. On a fully offline round that is
 * ~12s per create and ~45s per photo of the Mait watching a button that was always going to queue.
 *
 * This module is that one fact, kept where any module can read it. The navigator pushes it
 * (`setOnline`); the write path reads it (`isKnownOffline`) to skip straight to the queue when the
 * answer is a definite no. It is deliberately a plain module variable, not Redux: it is read on a
 * hot path, changes rarely, and has exactly one writer.
 *
 * **"Known offline", not "not known online".** The default is optimistic (online), and the writer
 * only sets false once something — the radio or a failed probe — has actually said so. A write
 * therefore skips the network only on a *positive* offline signal; when connectivity is merely
 * unknown or the server is just slow, it still tries, with the generous cap `capture.ts` sets, so a
 * healthy-but-slow office server still answers inline rather than being queued behind its own lag.
 */

let online = true;

/** Push the latest reachability verdict. Called by the navigator from its NetInfo/probe handling. */
export function setOnline(next: boolean): void {
  online = next;
}

/** The current verdict. Optimistic until something says otherwise. */
export function isOnline(): boolean {
  return online;
}

/** True only when we have a positive signal that the server cannot be reached. */
export function isKnownOffline(): boolean {
  return online === false;
}

/** Tests only: back to the optimistic default between cases. */
export function resetConnectivity(): void {
  online = true;
}
