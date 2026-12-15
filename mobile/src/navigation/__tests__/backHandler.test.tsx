/**
 * The Android back gesture (SRS §10.3).
 *
 * There is no react-navigation in this shell — it is a state machine of `if`s — so nothing
 * claimed the press and Android did what it does with an unhandled one: it backgrounded the
 * app. A Mait swiping back off the waiting list, expecting Home, got their whole round thrown
 * off screen instead.
 *
 * These tests drive the real navigator and press the real handler, because the risk is not in
 * the map of steps but in which of the shell's overlapping states claims the press first. The
 * capture flow, the waiting list and an open indent are all layered over the tabs, and an
 * order that reads fine in isolation is what sends a half-finished capture somewhere it cannot
 * come back from.
 */

import React from 'react';
import { BackHandler } from 'react-native';
import NetInfo from '@react-native-community/netinfo';
import { act, fireEvent, screen, waitFor } from '@testing-library/react-native';

import RootNavigator from '../index';
import { clearQueue, enqueue } from '@api/queue';
import type { InventorySummary } from '@api/types';
import { loggedIn } from '@/features/auth/authSlice';
import type { AuthUser } from '@/features/auth/authSlice';
import { jsonResponse, makeStore, renderWithStore } from '@/test-utils';

const SUMMARY: InventorySummary = {
  total_straws: 12,
  is_low_stock: false,
  by_breed: { Murrah: 12 },
  straws: [],
  consumables: [],
  assets: [],
};

const USER: AuthUser = {
  id: 4,
  fullName: 'Rohit Kumar',
  role: 'mait',
  mobileNo: '5500000054',
  maitId: 1,
  sahayakVendorCode: '5500000054',
};

/**
 * The handler the navigator has registered, read at press time rather than captured once.
 *
 * It re-registers on every state change — `goBack` closes over the state it routes on — so a
 * reference kept from the first render would route from the screen the test started on.
 */
let handler: (() => boolean) | null = null;

/** Press Android's back. Returns what the app told the OS: `false` means "close me". */
function pressBack(): boolean {
  let handled = false;
  act(() => {
    handled = handler?.() ?? false;
  });
  return handled;
}

function mockApi() {
  (global.fetch as jest.Mock) = jest.fn((input: string | Request) => {
    const url = typeof input === 'string' ? input : input.url;
    if (url.includes('/mait/inventory/')) {
      return Promise.resolve(jsonResponse(SUMMARY));
    }
    // The config endpoints answer with a bare array. Handing them a paginated envelope makes
    // the screen call `.find` on an object and throw, which unmounts the tree and surfaces
    // here as back going nowhere rather than as the type error it is.
    if (url.includes('/config/')) {
      return Promise.resolve(jsonResponse([]));
    }
    // Everything else on these screens is a list: events, MPPs, indents. An empty page renders
    // the screen without inventing data that would only distract from where back goes.
    return Promise.resolve(jsonResponse({ count: 0, next: null, previous: null, results: [] }));
  });
}

function renderApp() {
  const store = makeStore();
  store.dispatch(
    loggedIn({
      access: 'access-token',
      refresh: 'refresh-token',
      user: USER,
      assignedMppCodes: [],
    }),
  );
  return renderWithStore(<RootNavigator />, { store });
}

beforeEach(async () => {
  await clearQueue();
  mockApi();

  // The navigator unsubscribes on unmount, and the shared NetInfo mock returns nothing to
  // unsubscribe with — which fails teardown rather than the test.
  (NetInfo.addEventListener as jest.Mock).mockReturnValue(() => {});

  handler = null;
  jest.spyOn(BackHandler, 'addEventListener').mockImplementation((_event, listener) => {
    handler = listener as () => boolean;
    return { remove: jest.fn() };
  });
});

afterEach(() => jest.restoreAllMocks());

describe('back from the tabs', () => {
  it('leaves Home to Android, so back still closes the app', async () => {
    renderApp();
    await screen.findByTestId('home-start-ai');

    // Registered, so `false` below is the navigator declining the press rather than the
    // navigator never having listened for it — which is the bug all of this exists to fix.
    expect(handler).not.toBeNull();

    // Home is the bottom of the stack. Claiming the press here would trap a Mait in an app
    // they cannot back out of, which is worse than the bug this handler fixes.
    expect(pressBack()).toBe(false);
  });

  it('returns to Home from another tab rather than closing the app', async () => {
    renderApp();
    await screen.findByTestId('home-start-ai');

    fireEvent.press(screen.getByTestId('tab-stock'));
    await screen.findByTestId('stock-tab-straws');

    expect(pressBack()).toBe(true);
    await screen.findByTestId('home-start-ai');
  });
});

describe('back from the waiting list', () => {
  it('goes to Home, the screen it was opened from', async () => {
    // Something waiting to go, which is when Home shows the tile that opens the list.
    await enqueue('completeEvent', 'uuid-waiting', { eventId: 5 });
    renderApp();
    fireEvent.press(await screen.findByTestId('tile-waiting'));
    await screen.findByText('Nothing here is lost');

    expect(pressBack()).toBe(true);

    // Home, not merely "the queue closed" — the list is layered over the tabs, and leaving it
    // on whichever tab was last lit is how a Mait ends up somewhere they never asked for.
    await screen.findByTestId('home-start-ai');
  });
});

describe('back inside the capture flow', () => {
  it('steps back one screen instead of abandoning the capture', async () => {
    renderApp();
    fireEvent.press(await screen.findByTestId('home-start-ai'));
    await screen.findByText('Is she a member?');

    fireEvent.press(screen.getByTestId('owner-type-continue'));
    await screen.findByText('Which semen will you use?');
    fireEvent.press(screen.getByTestId('semen-type-continue'));
    await screen.findByText('Which collection point?');

    expect(pressBack()).toBe(true);

    // Back one step — to the semen choice — still in the flow. A gesture that dropped the
    // whole capture here would cost a Mait every answer they had given.
    await screen.findByText('Which semen will you use?');
    expect(screen.queryByText('Which collection point?')).toBeNull();

    expect(pressBack()).toBe(true);
    await screen.findByText('Is she a member?');
  });

  it('leaves the capture for the tab that was tapped, even when it is the one already lit', async () => {
    // The bar under the flow shows the tab the capture was entered from, so tapping Home
    // there is a tap on an apparently-active tab. Treating that as "already there" and doing
    // nothing leaves a Mait in the flow with a tab bar that answers nothing.
    renderApp();
    fireEvent.press(await screen.findByTestId('home-start-ai'));
    await screen.findByText('Is she a member?');

    fireEvent.press(screen.getByTestId('tab-home'));

    await screen.findByTestId('home-start-ai');
    expect(screen.queryByText('Is she a member?')).toBeNull();
  });

  it('leaves the flow for Home at the first step, where nothing is committed yet', async () => {
    renderApp();
    fireEvent.press(await screen.findByTestId('home-start-ai'));
    await screen.findByText('Is she a member?');

    expect(pressBack()).toBe(true);

    await screen.findByTestId('home-start-ai');
    expect(screen.queryByText('Is she a member?')).toBeNull();
  });
});

describe('back from the Indent tab', () => {
  it('goes Home, like every other tab', async () => {
    renderApp();
    await screen.findByTestId('home-start-ai');

    fireEvent.press(screen.getByTestId('tab-requestStock'));
    await screen.findByText('Raise an indent');

    expect(pressBack()).toBe(true);

    await waitFor(() => expect(screen.getByTestId('home-start-ai')).toBeTruthy());
  });
});

describe('back from the indents opened out of Profile', () => {
  it('returns to Profile rather than to Inventory', async () => {
    renderApp();
    await screen.findByTestId('home-start-ai');

    fireEvent.press(screen.getByTestId('tab-settings'));
    fireEvent.press(await screen.findByTestId('profile-indents'));
    await screen.findByTestId('indents-back');

    // The list is layered over whichever tab opened it. Sending this one back to Inventory —
    // the tab it used to belong to — would move a Mait to a screen they never asked for.
    expect(pressBack()).toBe(true);
    await screen.findByTestId('profile-indents');

    expect(pressBack()).toBe(true);
    await screen.findByTestId('home-start-ai');
  });
});

describe('back from an AI event opened out of the list', () => {
  /** One completed event, so the AI events tab has a row to open. */
  const EVENT = {
    id: 30,
    client_uuid: 'uuid-30',
    status: 'completed',
    status_display: 'Completed',
    mpp: 1,
    mpp_code: '001302',
    mpp_name: 'Barsana MPP',
    owner_type: 'member',
    member: 4,
    member_code: 'MEM00000412',
    non_member: null,
    owner_name: 'Kavita Devi',
    animal: 7,
    animal_type: 'COW',
    breed: 'HF_CROSS',
    ear_tag_no: '4821',
    semen_breed: 'HF_CROSS',
    amount_due: '50.00',
    payment: null,
    straw_unique_no: '',
    ai_photo_url: '',
    gps_lat: null,
    gps_lng: null,
    performed_at: new Date().toISOString(),
    completed_at: new Date().toISOString(),
    cancelled_reason: '',
    created_at: new Date().toISOString(),
  };

  function mockWithEvent() {
    (global.fetch as jest.Mock) = jest.fn((input: string | Request) => {
      const url = typeof input === 'string' ? input : input.url;
      if (url.includes('/mait/inventory/')) {
        return Promise.resolve(jsonResponse(SUMMARY));
      }
      if (url.includes('/config/')) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes('/timeline/')) {
        return Promise.resolve(jsonResponse([]));
      }
      // The detail route — `/ai-events/30/` — answers with the event itself rather than a page
      // of them, which is what tells the two apart here.
      if (/\/ai-events\/\d+\/$/.test(url)) {
        return Promise.resolve(jsonResponse(EVENT));
      }
      if (url.includes('/ai-events/')) {
        return Promise.resolve(
          jsonResponse({ count: 1, next: null, previous: null, results: [EVENT] }),
        );
      }
      return Promise.resolve(jsonResponse({ count: 0, next: null, previous: null, results: [] }));
    });
  }

  it('closes the event to the list, then the list to Home', async () => {
    mockWithEvent();
    renderApp();
    await screen.findByTestId('home-start-ai');

    fireEvent.press(screen.getByTestId('tab-history'));
    fireEvent.press(await screen.findByTestId('ai-event-30'));
    await screen.findByTestId('ai-event-back');

    // The detail is layered over the tab it was opened from. One press closes it back onto the
    // list — a press that jumped straight to Home would lose the Mait their place in a day's
    // events, which is the whole reason they were scrolling it.
    expect(pressBack()).toBe(true);
    await screen.findByTestId('ai-events-headline');

    expect(pressBack()).toBe(true);
    await screen.findByTestId('home-start-ai');
  });
});
