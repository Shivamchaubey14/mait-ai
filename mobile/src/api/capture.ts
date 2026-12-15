/**
 * The three writes that must survive no signal (SRS §6.9).
 *
 * All three follow the same shape: try the network, and if anything at all goes wrong put the
 * job on the queue instead of showing the Mait an error. The insemination has already happened
 * by this point — refusing to record it because a village has no bars would be the app failing
 * at the one thing it exists to do.
 *
 * Everything carries the capture's `client_uuid`, so a job that in fact reached the server
 * before the connection dropped is recognised as a replay rather than repeated.
 *
 * **Opening the event is one of them now, and it was the gap that mattered.** The photo and
 * the completion have always queued; the create did not, and it is the first write in the
 * flow — so a Mait who reached step 5 with no signal was stopped there, at the moment the
 * straw was already drawn. The queue had a `createEvent` job kind the whole time and nothing
 * ever put one on it.
 *
 * A capture opened this way has no server id yet, so it carries a *provisional* one: a
 * negative number, minted here, that the network never sees. `sync.ts` swaps in the real id
 * the moment the create lands, and `isProvisional` is what every caller checks before it
 * tries to put an id in a URL.
 */

import type { CapturedPhoto } from '@/features/aiFlow/CapturePhotoScreen';
import { apiBaseUrl } from '@/config/env';

import { idempotencyHeaders, newClientUuid } from './client';
import { isKnownOffline } from './connectivity';
import { clockTime, enqueue, pendingCount, rememberEventId, rememberServerId } from './queue';
import { rememberLocalAnimal, rememberLocalNonMember } from './offlinePack';
import type { QueuedLabel } from './queue';
import { drainQueue } from './sync';
import type {
  AadhaarImages,
  AIEvent,
  AIEventDraft,
  Animal,
  AnimalDraft,
  NonMember,
  NonMemberDraft,
  ProblemDetails,
} from './types';

/**
 * How long a write waits on the network before it is handed to the queue instead (SRS §6.9).
 *
 * A weak signal is not no signal, and that is the case a Mait is in all day: the request will
 * land eventually, and the old behaviour was to make them watch it try. Past this the write goes
 * on the queue and the flow moves on at once — the record is safe either way, and `sync.ts`
 * sends it in the background the moment the link can carry it, with the same idempotency key, so
 * a request that in fact reached the server is recognised as a replay rather than repeated.
 *
 * The photo gets a longer cap than the small JSON writes: it is image bytes rather than a line
 * of it, and a cap short enough to feel instant for a create would background every photo on a
 * link that could have carried it in a second or two.
 *
 * **The cap is the whole round-trip, not the handset's signal.** It counts the server's own
 * time to answer too — and in this deployment the server is an office PC running `runserver`
 * behind a Cloudflare tunnel, which can take several seconds to reply even when the Mait is on
 * strong signal. A cap set for the radio alone (4s / 6s) therefore queued captures that had a
 * perfectly good connection, purely because the server was slow to come back. These are set
 * generous enough that a healthy but slow server answers inline — so a capture goes *directly*
 * and reads as "sent" — while a genuinely dead link still falls back to the queue rather than
 * holding the Mait forever.
 */
const WRITE_CAP_MS = 12_000;
// Generous on purpose: the member close now waits on this upload directly and shows the Mait a
// real "completed" only when the server confirms it, so the cap has to be long enough for a
// proof photo to finish over a weak village bar before it gives up and falls back to the queue.
// Too short and a perfectly good connection is abandoned into the background, which is the very
// "it didn't go" the direct path exists to end.
const PHOTO_UPLOAD_CAP_MS = 45_000;

/**
 * `fetch`, but it gives up after `ms` and lets the caller queue instead.
 *
 * The abort surfaces as a rejection, which every write here already treats as "no network, go
 * to the queue" — a slow link and a dead one reach the same safe place, just sooner. The real
 * send from `sync.ts` carries no such cap: once it is the background's problem it can take as
 * long as the village makes it take.
 */
function cappedFetch(url: string, init: RequestInit, ms: number): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  return fetch(url, { ...init, signal: controller.signal }).finally(() => clearTimeout(timer));
}

export interface CaptureOutcome {
  /** True when the server took it now. */
  sent: boolean;
  /**
   * True when it went onto the queue instead, because there was no network.
   *
   * `sent: false, queued: false` is the third outcome and the one that used to be
   * indistinguishable from the second: the server was reached and it *refused*. Nothing is
   * waiting, no retry will help, and a caller that reads the pair as "it will go later" tells
   * a Mait their work is safe when it is nowhere at all.
   */
  queued: boolean;
  /** The server's own words when it refused. Only ever set on a refusal. */
  problem?: string;
  /**
   * The whole refusal, for a caller that has boxes to put it in.
   *
   * `problem` is the sentence; this is the RFC 7807 body it came out of, `errors` map and all
   * (SRS §9.11). A form that can show "that ear tag belongs to another animal" *under the tag
   * field* should, and `splitRejection` is what does it — but it needs the map, and a
   * sentence cannot be turned back into one.
   */
  problemBody?: ProblemDetails;
  remaining: number;
}

/**
 * Why the server said no, in its own words.
 *
 * Every refusal here is RFC 7807 (SRS §9.11), and `detail` is written to be read by the person
 * holding the phone — "This breed has no rate set for this kind of farmer" tells a Mait what to
 * do; "could not save" tells them to tap again. Absent or unreadable, the caller falls back to
 * its own sentence rather than showing an empty one.
 */
function problemDetail(body: string | null): { problem?: string; problemBody?: ProblemDetails } {
  try {
    const parsed = JSON.parse(body ?? '') as ProblemDetails;
    // The body is carried whole even when it has no `detail` — a validation failure often has
    // only an `errors` map, and that is the half a form can actually put somewhere.
    return parsed
      ? { ...(parsed.detail ? { problem: parsed.detail } : {}), problemBody: parsed }
      : {};
  } catch {
    return {};
  }
}

/**
 * A 4xx the server *means*, as opposed to one about the token or the rate.
 *
 * 401 is an expired access token (SRS §16), not the server refusing the record — so the write
 * is queued and the drain sends it again once the token has been refreshed (see `sync.ts`),
 * exactly as a dropped connection would be. Surfacing it instead flashed the backend's
 * "Authentication required" at a Mait mid-capture and, worse, left the record nowhere. 429 is
 * backpressure, also transient. Everything else in the 4xx range is the server having
 * considered the request and said no, which no retry will change, so it is shown rather than
 * queued.
 */
function isRefusal(status: number): boolean {
  return status >= 400 && status < 500 && status !== 401 && status !== 429;
}

async function refusal(
  response: Response,
): Promise<{ problem?: string; problemBody?: ProblemDetails }> {
  try {
    return problemDetail(await response.text());
  } catch {
    return {};
  }
}

/**
 * How far the work behind the Continue button has got.
 *
 * Two phases, reported separately rather than blended into one number. Sending the photograph
 * is measured in bytes and catching up is measured in captures, and there is no honest
 * exchange rate between them — weighting the two to make a single bar move smoothly would be
 * inventing a figure the handset never measured. So the bar restarts and relabels itself
 * instead, which is also what a Mait wants to know: whether it is still the photo.
 */
export type CaptureProgress =
  /** Bytes on their way to the server. `fraction` is null where the handset cannot count them. */
  | { stage: 'uploading'; fraction: number | null }
  /** No network. Being written to the queue, which takes no measurable time. */
  | { stage: 'queueing' }
  /** The backlog going out behind this capture — the `2` and the `3` in "Sending 2 of 3". */
  | { stage: 'catchingUp'; done: number; total: number };

/**
 * The photo PATCH, as an upload this screen can watch.
 *
 * `fetch` is the transport everywhere else in this module and stays so. It is used here
 * through `XMLHttpRequest` — the same network stack one layer down, which is what React
 * Native implements `fetch` on top of — for one reason: `upload.onprogress`. A Mait standing
 * in a yard with one bar needs to know whether the photo is moving or the handset has stalled,
 * and a spinner cannot tell them apart.
 *
 * Rejects only where `fetch` would: the request never reached a server. Every answer,
 * including a refusal, resolves — the caller decides what a status means.
 */
function putPhoto(
  url: string,
  accessToken: string,
  clientUuid: string,
  form: FormData,
  onProgress?: (fraction: number | null) => void,
  method: 'PATCH' | 'POST' = 'PATCH',
): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open(method, url);
    request.setRequestHeader('Authorization', `Bearer ${accessToken}`);
    request.setRequestHeader('Idempotency-Key', clientUuid);

    // A weak link must not hold the Mait at the last screen of the capture. Past the cap the
    // upload is abandoned and `ontimeout` rejects, which `attachPhoto` already treats as "no
    // network" and queues — the photo then goes out in the background with no further waiting.
    request.timeout = PHOTO_UPLOAD_CAP_MS;

    // Absent on an implementation that does not support it, which is not a reason to fail the
    // send — it is a reason to say the size is unknown and carry on.
    if (request.upload) {
      request.upload.onprogress = event => {
        onProgress?.(event.lengthComputable && event.total > 0 ? event.loaded / event.total : null);
      };
    } else {
      onProgress?.(null);
    }

    request.onload = () => resolve({ status: request.status, body: request.responseText });
    request.onerror = () => reject(new Error('Network request failed'));
    request.ontimeout = () => reject(new Error('Upload timed out'));
    request.onabort = () => reject(new Error('Upload aborted'));

    request.send(form);
  });
}

/**
 * An id for a row the server has not made yet — a capture, or an animal.
 *
 * Negative, and that is the whole design: every real row id is positive, so one number tells
 * any caller whether this thing exists on the server. Nothing negative is ever put in a URL —
 * `attachPhoto`, `completeEvent` and the payment step all check `isProvisional` first and go
 * straight to the queue, where the job names the row by its `client_uuid` instead and the
 * drain fills in the real id once the create has landed.
 *
 * Counted down from the clock so two rows made in the same minute cannot collide, and so the
 * number is stable for as long as the flow holds it.
 */
export function provisionalId(): number {
  return -Date.now();
}

/** Whether this is a row the server has not seen. */
export function isProvisional(id: number): boolean {
  return id < 0;
}

export interface RegisteredFarmer extends CaptureOutcome {
  /**
   * The farmer the rest of the flow works with — the server's, or a provisional one.
   *
   * Null only where the server refused, which here is nearly always the Aadhaar belonging to
   * somebody already on file. That is a fact about who she is, not a network problem, and the
   * form shows it rather than queuing a registration that can never be accepted.
   */
  nonMember: NonMember | null;
}

/**
 * Register a farmer, or queue the registration and carry on with a provisional one.
 *
 * **This is the one queued write that can cost a farmer money, and the business has said yes
 * to it deliberately.** Everything else on the queue is a record of something that already
 * happened; this one is a record the office may still refuse — and by the time it does, the
 * Mait will have taken cash, because a non-member pays in the yard. The alternative was worse:
 * a Mait who meets an unregistered farmer in a village with no signal could not serve her at
 * all, and those are the villages where most of them are.
 *
 * Three things keep the risk small, and none of them is optional:
 *
 * 1. Her Aadhaar is checked live wherever there is any signal at all, before the money
 *    (`AddNonMemberScreen`), so the queued case is only ever the genuinely disconnected one.
 * 2. Her mobile number is checked against the roster on the handset even with no signal, which
 *    catches the common shape of this mistake — a farmer already on the collection point's
 *    books.
 * 3. A refusal is never silent. It lands on the waiting list in the server's own words, and
 *    everything queued behind her is marked with it, so the office learns of it that day
 *    rather than from a farmer's complaint months later.
 *
 * Her key is her own, not the capture's: she stays on the roster after this insemination is
 * closed, and a Mait who abandons the capture has still registered her.
 */
export async function registerNonMember(
  draft: Omit<NonMemberDraft, 'client_uuid'>,
  provisional: Omit<NonMember, 'id' | 'client_uuid'>,
  accessToken: string | null,
  /** Both faces of her card, which are queued as a job of their own. */
  card?: AadhaarImages | null,
  /** What the waiting list needs in order to name her row. */
  label?: QueuedLabel,
): Promise<RegisteredFarmer> {
  const clientUuid = newClientUuid();
  const body: NonMemberDraft = { ...draft, client_uuid: clientUuid };

  const queueCard = async (nonMemberId: number | null) => {
    if (card?.front && card?.back) {
      await enqueue('attachAadhaar', clientUuid, {
        nonMemberId,
        front: card.front,
        back: card.back,
      });
    }
  };

  const queueIt = async (): Promise<RegisteredFarmer> => {
    await enqueue('createNonMember', clientUuid, { ...body }, label);
    await queueCard(null);
    const nonMember = {
      ...provisional,
      id: provisionalId(),
      client_uuid: clientUuid,
    } as NonMember;
    // On the phone's roster now, so the next capture at this MPP can pick her.
    await rememberLocalNonMember(nonMember);
    return {
      sent: false,
      queued: true,
      nonMember,
      remaining: await pendingCount(),
    };
  };

  // No token, or we already know the server is unreachable: skip the network attempt and queue at
  // once, so an offline capture step is instant rather than a timeout the Mait waits out. A merely
  // slow server is not "known offline", so it still gets tried with the generous cap below.
  if (!accessToken || isKnownOffline()) {
    return queueIt();
  }

  try {
    // Deliberately *not* capped, unlike the capture's own writes. Registering a new farmer runs
    // its identity check live "wherever there is any signal at all, before the money" (see this
    // function's docstring): a weak link should wait for that answer, not race a timer onto the
    // provisional path where the office may later refuse her after cash has changed hands.
    const response = await fetch(`${apiBaseUrl()}/non-members/`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${accessToken}`,
        'Content-Type': 'application/json',
        ...idempotencyHeaders(clientUuid),
      },
      body: JSON.stringify(body),
    });

    if (response.ok) {
      const nonMember = (await response.json()) as NonMember;
      await rememberServerId('nonMember', clientUuid, nonMember.id);
      await rememberLocalNonMember(nonMember);
      await queueCard(nonMember.id);
      // The card is allowed to fail and must not hold the step: she is registered and the
      // flow needs her, not her photographs. Drained now so on a working connection it goes
      // immediately rather than waiting for the next tick.
      const drained = await drainQueue(accessToken);
      return { sent: true, queued: false, nonMember, remaining: drained.remaining };
    }

    if (isRefusal(response.status)) {
      return {
        sent: false,
        queued: false,
        nonMember: null,
        remaining: await pendingCount(),
        ...(await refusal(response)),
      };
    }
  } catch {
    // Network. Fall through to the queue.
  }

  return queueIt();
}

export interface RegisteredAnimal extends CaptureOutcome {
  /**
   * The animal to carry into the rest of the step.
   *
   * The server's own where it could be reached, and a provisional one otherwise. Null only
   * where the server refused — an ear tag already registered to a different animal is the
   * commonest, and it is a fact about the yard that the Mait has to resolve rather than a
   * network problem to wait out.
   */
  animal: Animal | null;
}

/**
 * Register an animal, or queue the registration and carry on with a provisional one.
 *
 * A farmer whose cow is not on her roster yet is the ordinary case in a young deployment, not
 * an edge — and it happens in the same villages as everything else. This used to be a live
 * POST that simply failed there, which stopped the capture two steps before the straw.
 *
 * She gets her own `client_uuid`, not the capture's: she outlives it. She stays on the
 * farmer's roster after this insemination is closed, and a Mait who abandons the capture has
 * still registered the cow. It also means the server can recognise a replay of *her* — the
 * key is what stops one dropped response leaving the farmer with two identical rows.
 *
 * Her portrait follows on its own job and is allowed to fail exactly as it does online: the
 * flow needs the animal, not the photograph.
 */
export async function registerAnimal(
  draft: Omit<AnimalDraft, 'client_uuid'>,
  provisional: Omit<Animal, 'id' | 'client_uuid'>,
  accessToken: string | null,
  /** Her portrait, where the Mait took one. */
  photoUri?: string | null,
  /** Whose animal she is, so the waiting list can name the row rather than say "Capture". */
  ownerName?: string,
): Promise<RegisteredAnimal> {
  const clientUuid = newClientUuid();
  const body: AnimalDraft = { ...draft, client_uuid: clientUuid };
  const ownerKey = { member_code: draft.member_code, non_member_id: draft.non_member_id };

  const queueIt = async (): Promise<RegisteredAnimal> => {
    await enqueue(
      'createAnimal',
      clientUuid,
      { ...body },
      {
        farmer: ownerName ?? '',
        kind: body.member_code ? 'member' : 'nonMember',
        at: clockTime(),
        kindOfRow: 'animal',
      },
    );
    if (photoUri) {
      await enqueue('attachAnimalPhoto', clientUuid, { animalId: null, photoUri });
    }
    const animal = { ...provisional, id: provisionalId(), client_uuid: clientUuid } as Animal;
    // On her owner's record on the phone now, so she is there on the next visit too.
    await rememberLocalAnimal(animal, ownerKey);
    return {
      sent: false,
      queued: true,
      animal,
      remaining: await pendingCount(),
    };
  };

  // No token, or we already know the server is unreachable: skip the network attempt and queue at
  // once, so an offline capture step is instant rather than a timeout the Mait waits out. A merely
  // slow server is not "known offline", so it still gets tried with the generous cap below.
  if (!accessToken || isKnownOffline()) {
    return queueIt();
  }

  try {
    const response = await cappedFetch(
      `${apiBaseUrl()}/animals/`,
      {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${accessToken}`,
          'Content-Type': 'application/json',
          ...idempotencyHeaders(clientUuid),
        },
        body: JSON.stringify(body),
      },
      WRITE_CAP_MS,
    );

    if (response.ok) {
      const animal = (await response.json()) as Animal;
      await rememberServerId('animal', clientUuid, animal.id);
      await rememberLocalAnimal(animal, ownerKey);
      if (photoUri) {
        // Queued rather than sent inline, and never blocking the step: it is the same bargain
        // the online path already struck — she is registered and the Mait can go on; her
        // portrait follows. Drained straight away, so on a working connection it goes now
        // rather than waiting for the next tick.
        await enqueue('attachAnimalPhoto', clientUuid, { animalId: animal.id, photoUri });
        const drained = await drainQueue(accessToken);
        return { sent: true, queued: false, animal, remaining: drained.remaining };
      }
      return { sent: true, queued: false, animal, remaining: await pendingCount() };
    }

    if (isRefusal(response.status)) {
      return {
        sent: false,
        queued: false,
        animal: null,
        remaining: await pendingCount(),
        ...(await refusal(response)),
      };
    }
  } catch {
    // Network. Fall through to the queue.
  }

  return queueIt();
}

export interface CreatedEvent extends CaptureOutcome {
  /**
   * The event the rest of the flow works with.
   *
   * The server's own on a capture that reached it, and the provisional one otherwise. Null
   * only where the server refused — there is no capture to carry on with, and the screen says
   * why rather than moving on.
   */
  event: AIEvent | null;
}

/**
 * Open the capture, or queue it and carry on with a provisional one.
 *
 * This is the step that commits: the straw is drawn and the animal is served, and from here
 * the flow has something it must not lose. Refusing to go on because a village has no bars
 * would strand a Mait exactly where the work has already been done — so a create that cannot
 * reach the server goes on the queue and the flow continues against `provisional`.
 *
 * A refusal is different and is passed back as one. `insufficient-stock` means the flask
 * cannot cover the doses and no amount of signal will change that; queuing it would put a
 * capture on the waiting list that can never be sent. The screen shows the reason instead.
 */
export async function createEvent(
  draft: AIEventDraft,
  provisional: AIEvent,
  accessToken: string | null,
  /** As on the other two: what the waiting list needs in order to name this capture. */
  label?: QueuedLabel,
): Promise<CreatedEvent> {
  const queueIt = async (): Promise<CreatedEvent> => {
    await enqueue('createEvent', draft.client_uuid, { ...draft }, label);
    return { sent: false, queued: true, event: provisional, remaining: await pendingCount() };
  };

  // No token, or we already know the server is unreachable: skip the network attempt and queue at
  // once, so an offline capture step is instant rather than a timeout the Mait waits out. A merely
  // slow server is not "known offline", so it still gets tried with the generous cap below.
  if (!accessToken || isKnownOffline()) {
    return queueIt();
  }

  try {
    const response = await cappedFetch(
      `${apiBaseUrl()}/ai-events/`,
      {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${accessToken}`,
          'Content-Type': 'application/json',
          ...idempotencyHeaders(draft.client_uuid),
        },
        body: JSON.stringify(draft),
      },
      WRITE_CAP_MS,
    );

    if (response.ok) {
      const event = (await response.json()) as AIEvent;
      // Remembered even on the path where nothing was queued: a completion that fails later
      // in this same capture queues a job naming this event, and the drain reads the id from
      // here rather than from a screen that may be long gone.
      await rememberEventId(draft.client_uuid, event.id);
      return { sent: true, queued: false, event, remaining: await pendingCount() };
    }

    // As on the photo and the completion: a 4xx is the server having considered this and said
    // no. It will say no again, so it is surfaced rather than queued.
    if (isRefusal(response.status)) {
      return {
        sent: false,
        queued: false,
        event: null,
        remaining: await pendingCount(),
        ...(await refusal(response)),
      };
    }
  } catch {
    // Network. Fall through to the queue.
  }

  return queueIt();
}

/**
 * Attach the proof photo, or queue it.
 *
 * The photo stays where the camera wrote it and only its URI is queued — holding image bytes
 * in AsyncStorage would put several megabytes of base64 into a store meant for small values.
 */
export async function attachPhoto(
  eventId: number,
  clientUuid: string,
  photo: CapturedPhoto,
  accessToken: string | null,
  /**
   * Who this capture was for, written onto the job so the waiting list can name it.
   *
   * Optional only because the queue tolerates its absence — pass it. A job queued without one
   * shows up on the waiting list as the word "Capture" and nothing else, which is the one
   * thing that screen must never say to a Mait looking for a record they are afraid they lost.
   */
  label?: QueuedLabel,
  /**
   * How far the send has got, for the button the Mait is watching.
   *
   * Optional: the queue drains on reconnect with no screen open, and the sync worker passes
   * nothing.
   */
  onProgress?: (progress: CaptureProgress) => void,
): Promise<CaptureOutcome> {
  const payload = {
    eventId,
    photoUri: photo.uri,
    gpsLat: photo.gpsLat,
    gpsLng: photo.gpsLng,
    performedAt: photo.performedAt,
    // Carried through the queue as well as the live send. A photo chosen from the gallery
    // that syncs three hours later must still arrive marked as chosen — the one thing the
    // server cannot work out for itself.
    source: photo.source,
    gpsSource: photo.gpsSource,
  };

  // No token, or an event the server has never heard of. The second is not a failure to send
  // — there is nothing to send it *to* yet — so it goes straight to the queue, where the job
  // names the capture and the drain fills in the id the create comes back with. Queued with
  // `eventId` left out entirely rather than set to the negative placeholder: a job carrying a
  // number that means nothing on the server is a job somebody will one day send.
  if (!accessToken || isKnownOffline() || isProvisional(eventId)) {
    onProgress?.({ stage: 'queueing' });
    await enqueue('attachPhoto', clientUuid, { ...payload, eventId: null }, label);
    return { sent: false, queued: true, remaining: await pendingCount() };
  }

  const form = new FormData();
  form.append('photo', {
    uri: photo.uri,
    name: 'proof.jpg',
    type: 'image/jpeg',
  } as unknown as Blob);
  if (photo.gpsLat != null) {
    form.append('gps_lat', String(photo.gpsLat));
    form.append('gps_lng', String(photo.gpsLng));
  }
  form.append('performed_at', photo.performedAt);
  form.append('photo_source', photo.source);
  form.append('gps_source', photo.gpsSource);

  // Said before the first byte moves. `onprogress` does not fire until the handset has
  // something to report, and on a slow link that is several seconds of a button that looks
  // like it did nothing.
  onProgress?.({ stage: 'uploading', fraction: 0 });

  try {
    const response = await putPhoto(
      `${apiBaseUrl()}/ai-events/${eventId}/photo/`,
      accessToken,
      clientUuid,
      form,
      fraction => onProgress?.({ stage: 'uploading', fraction }),
    );

    if (response.status >= 200 && response.status < 300) {
      // A successful write is the best signal there is that the network is back, so this is
      // where the backlog gets its chance.
      const result = await drainQueue(accessToken, sync =>
        onProgress?.({ stage: 'catchingUp', done: sync.done, total: sync.total }),
      );
      return { sent: true, queued: false, remaining: result.remaining };
    }

    // 4xx means the server refuses this photo and will refuse it again. Queuing it would
    // retry forever; it is surfaced instead.
    if (isRefusal(response.status)) {
      return {
        sent: false,
        queued: false,
        remaining: await pendingCount(),
        ...problemDetail(response.body),
      };
    }
  } catch {
    // Network. Fall through to the queue.
  }

  onProgress?.({ stage: 'queueing' });
  await enqueue('attachPhoto', clientUuid, payload, label);
  return { sent: false, queued: true, remaining: await pendingCount() };
}

/**
 * Ask the server to complete the event, or queue the request.
 *
 * `withoutStock` is only ever set by *Close this off* — the button offered on a record whose
 * straw has already left the Mait's holding. The insemination happened and that straw is
 * spent; deducting a different one would charge the flask twice for one animal, so the server
 * is told it may close this without a stock movement. It is a permission rather than an
 * instruction: a straw still in stock is deducted exactly as always.
 *
 * The ordinary completion at the end of a capture never sends it, and must not — a completion
 * that shrugged at a missing straw is how one straw comes to serve two animals.
 */
export async function completeEvent(
  eventId: number,
  clientUuid: string,
  accessToken: string | null,
  /** As on `attachPhoto`: what the waiting list needs to name this record. */
  label?: QueuedLabel,
  { withoutStock = false }: { withoutStock?: boolean } = {},
): Promise<CaptureOutcome> {
  const body = { close_without_stock: withoutStock };

  // See `attachPhoto`: a capture the server has not made yet has no id to complete, so this
  // is queued against the capture and resolved when the create lands.
  if (!accessToken || isKnownOffline() || isProvisional(eventId)) {
    await enqueue(
      'completeEvent',
      clientUuid,
      { eventId: isProvisional(eventId) ? null : eventId, closeWithoutStock: withoutStock },
      label,
    );
    return { sent: false, queued: true, remaining: await pendingCount() };
  }

  try {
    const response = await cappedFetch(
      `${apiBaseUrl()}/ai-events/${eventId}/complete/`,
      {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${accessToken}`,
          'Idempotency-Key': clientUuid,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(body),
      },
      WRITE_CAP_MS,
    );

    if (response.ok) {
      const result = await drainQueue(accessToken);
      return { sent: true, queued: false, remaining: result.remaining };
    }

    // As on the photo: a 4xx is a refusal, not a dropped connection, and it will be refused
    // again on every retry. Queuing one put the capture on the waiting list for good — it sat
    // there claiming to need a network it already had, and no amount of signal could clear it.
    if (isRefusal(response.status)) {
      return {
        sent: false,
        queued: false,
        remaining: await pendingCount(),
        ...(await refusal(response)),
      };
    }
  } catch {
    // Network. Queue it.
  }

  await enqueue('completeEvent', clientUuid, { eventId, closeWithoutStock: withoutStock }, label);
  return { sent: false, queued: true, remaining: await pendingCount() };
}

/**
 * Finish a member capture in one request — photo + complete — or queue it as one job.
 *
 * The robust close for a member (SRS §6.9, and the "only Shyamta Prasad" race). The
 * step-by-step close is three ordered server writes — photo, deduction, complete — and between
 * the photo landing and the completion landing the event sits at `photo_captured`, which reads
 * as *unfinished* until the last write catches up; on a slow link that gap is long, and if the
 * completion is ever lost the capture is stranded there. `finalize` carries the photo and the
 * completion in one request, so there is no in-between state and nothing for a second call to
 * race: the server goes `straw_verified → completed` atomically or not at all.
 *
 * Members only — the server refuses it for a non-member, who authorises her own payment with a
 * code. Queued exactly like the photo it replaces: a capture the server has not made yet (a
 * provisional, negative id) names nothing and the drain fills the id in from the create; no
 * token or no signal goes straight to the queue. The same `client_uuid` is the idempotency key,
 * so a replay after a lost response is a no-op rather than a second straw.
 */
/**
 * The member's last step, made instant: put the photo + close on the phone's queue and return
 * at once. The queue sends it in the background (and keeps it through no signal); anything the
 * server refuses lands on the waiting list with its reason, like every queued record.
 */
export async function queueFinalize(
  eventId: number,
  clientUuid: string,
  photo: CapturedPhoto,
  label?: QueuedLabel,
): Promise<CaptureOutcome> {
  await enqueue(
    'finalize',
    clientUuid,
    {
      eventId: isProvisional(eventId) ? null : eventId,
      photoUri: photo.uri,
      gpsLat: photo.gpsLat,
      gpsLng: photo.gpsLng,
      performedAt: photo.performedAt,
      source: photo.source,
      gpsSource: photo.gpsSource,
    },
    label,
  );
  return { sent: false, queued: true, remaining: await pendingCount() };
}

export async function finalizeEvent(
  eventId: number,
  clientUuid: string,
  photo: CapturedPhoto,
  accessToken: string | null,
  /** As on `attachPhoto`: what the waiting list needs to name this record. */
  label?: QueuedLabel,
  /** How far the send has got, for the button the Mait is watching. */
  onProgress?: (progress: CaptureProgress) => void,
): Promise<CaptureOutcome> {
  const payload = {
    eventId,
    photoUri: photo.uri,
    gpsLat: photo.gpsLat,
    gpsLng: photo.gpsLng,
    performedAt: photo.performedAt,
    source: photo.source,
    gpsSource: photo.gpsSource,
  };

  // No token, or an event the server has not made yet: queue it, naming the capture rather than
  // a provisional id the server would reject. The drain resolves the real id from the create.
  if (!accessToken || isKnownOffline() || isProvisional(eventId)) {
    onProgress?.({ stage: 'queueing' });
    await enqueue('finalize', clientUuid, { ...payload, eventId: null }, label);
    return { sent: false, queued: true, remaining: await pendingCount() };
  }

  const form = new FormData();
  form.append('photo', {
    uri: photo.uri,
    name: 'proof.jpg',
    type: 'image/jpeg',
  } as unknown as Blob);
  if (photo.gpsLat != null) {
    form.append('gps_lat', String(photo.gpsLat));
    form.append('gps_lng', String(photo.gpsLng));
  }
  form.append('performed_at', photo.performedAt);
  form.append('photo_source', photo.source);
  form.append('gps_source', photo.gpsSource);

  onProgress?.({ stage: 'uploading', fraction: 0 });

  try {
    const response = await putPhoto(
      `${apiBaseUrl()}/ai-events/${eventId}/finalize/`,
      accessToken,
      clientUuid,
      form,
      fraction => onProgress?.({ stage: 'uploading', fraction }),
      'POST',
    );

    if (response.status >= 200 && response.status < 300) {
      // A successful write is the best signal the network is back — drain the rest behind it.
      const result = await drainQueue(accessToken, sync =>
        onProgress?.({ stage: 'catchingUp', done: sync.done, total: sync.total }),
      );
      return { sent: true, queued: false, remaining: result.remaining };
    }

    // A 4xx the server means — an unpriced breed, a non-member sent here by mistake — will be
    // refused again on every retry, so it is surfaced rather than queued.
    if (isRefusal(response.status)) {
      return {
        sent: false,
        queued: false,
        remaining: await pendingCount(),
        ...problemDetail(response.body),
      };
    }
  } catch {
    // Network. Fall through to the queue.
  }

  onProgress?.({ stage: 'queueing' });
  await enqueue('finalize', clientUuid, payload, label);
  return { sent: false, queued: true, remaining: await pendingCount() };
}
