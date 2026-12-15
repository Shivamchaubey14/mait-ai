/**
 * The notifications list — the AI service requests the office has raised for this Mait.
 *
 * The one behaviour that matters here, and the one the office asked for: a request the Mait has
 * *acknowledged* is still work owed, so it stays on this list (and under the home bell) until the
 * insemination is actually captured. The screen therefore asks the server for *open* requests, not
 * only pending ones, and tags the acknowledged ones so they do not look like fresh work.
 */

import React from 'react';
import { screen, waitFor } from '@testing-library/react-native';

import NotificationsScreen from '../NotificationsScreen';
import { jsonResponse, renderWithStore } from '@/test-utils';

function request(over: Record<string, unknown>) {
  return {
    id: 1,
    member_code: 'M001',
    member_name: 'Asha Devi',
    member_mobile: '',
    mpp_code: 'MPP01',
    mpp_name: 'Kakri',
    mait: 5,
    mait_name: 'Ravi',
    mait_code: '55',
    mait_mobile: '',
    reason: 'heat',
    reason_display: 'Heat',
    priority: 'normal',
    status: 'pending',
    status_display: 'Pending',
    note: '',
    caller_name: '',
    caller_mobile: '',
    source: 'crm_ticket',
    external_ref: '',
    created_by_name: '',
    created_at: '2026-12-10T10:00:00Z',
    ...over,
  };
}

describe('NotificationsScreen', () => {
  let seen: string[] = [];

  beforeEach(() => {
    seen = [];
    global.fetch = jest.fn(async (input: string | Request) => {
      const href = typeof input === 'string' ? input : input.url;
      if (href.includes('/service-requests/')) {
        seen.push(href);
        return jsonResponse({
          count: 2,
          next: null,
          previous: null,
          results: [
            request({ id: 1, status: 'pending', status_display: 'Pending' }),
            request({
              id: 2,
              member_name: 'Sita',
              status: 'acknowledged',
              status_display: 'Acknowledged by Mait',
            }),
          ],
        });
      }
      return jsonResponse({ count: 0, next: null, previous: null, results: [] });
    }) as jest.Mock;
  });

  it('asks for open requests, not only pending, and keeps acknowledged ones on the list', async () => {
    renderWithStore(<NotificationsScreen onOpenRequest={jest.fn()} onBack={jest.fn()} />);

    await waitFor(() => expect(screen.getByTestId('notification-1')).toBeTruthy());

    // The acknowledged request is still here — acknowledging is not the work.
    expect(screen.getByTestId('notification-2')).toBeTruthy();
    expect(screen.getByTestId('notification-status-2')).toBeTruthy();

    // And the request went out as open=true, never status=pending.
    const url = seen.find(h => h.includes('/service-requests/')) ?? '';
    expect(url).toContain('open=true');
    expect(url).not.toContain('status=pending');
  });
});
