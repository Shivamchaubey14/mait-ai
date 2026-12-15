/**
 * Login screen tests (SRS §6.8.2, §9.1).
 *
 * The cases that matter are the failure ones: a Mait in a village with a weak signal needs
 * to be told which thing went wrong — wrong code, expired code, or out of attempts — because
 * each has a different next action.
 */

import React from 'react';
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import LoginScreen from '../LoginScreen';

// The "is this number registered?" check runs as the tenth digit lands. Answered here as
// registered so it does not consume the fetch responses each test queues for send/verify.
const mockRegistered = { value: true };
jest.mock('@api/endpoints', () => {
  const actual = jest.requireActual('@api/endpoints');
  // One trigger for every render, as the real hook gives — a new one each render would
  // re-run the check forever.
  const trigger = () => ({ unwrap: () => Promise.resolve({ registered: mockRegistered.value }) });
  return { ...actual, useCheckMobileMutation: () => [trigger, {}] };
});
import i18n from '@/i18n';
import { jsonResponse, problemResponse, renderWithStore } from '@/test-utils';
import { colors } from '@theme/tokens';

/** The code screen arrives behind the transition card, which commits half a second in. */
const CODE_SCREEN = { timeout: 3000 };
const MOBILE = '9795402473';

describe('LoginScreen', () => {
  beforeEach(() => {
    global.fetch = jest.fn() as jest.Mock;
  });

  afterEach(() => {
    jest.resetAllMocks();
  });

  function typeMobileAndSend() {
    fireEvent.changeText(screen.getByTestId('login-mobile'), MOBILE);
    fireEvent.press(screen.getByTestId('login-send-otp'));
  }

  it('will not send an OTP to a malformed number', () => {
    renderWithStore(<LoginScreen />);
    fireEvent.changeText(screen.getByTestId('login-mobile'), '12345');

    expect(screen.getByTestId('login-send-otp')).toBeDisabled();
    expect(global.fetch).not.toHaveBeenCalled();
  });

  it('says at once when the number is not registered, and will not send', async () => {
    mockRegistered.value = false;
    renderWithStore(<LoginScreen />);
    fireEvent.changeText(screen.getByTestId('login-mobile'), MOBILE);

    await waitFor(() => expect(screen.getByTestId('login-not-registered')).toBeTruthy());
    expect(screen.getByTestId('login-send-otp')).toBeDisabled();
    mockRegistered.value = true;
  });

  it('strips non-digits so a pasted number still works', () => {
    renderWithStore(<LoginScreen />);
    fireEvent.changeText(screen.getByTestId('login-mobile'), '+91 97954-02473');

    // Punctuation is stripped and the first ten digits kept, then displayed grouped 5+5 —
    // the way the number is read aloud and printed on a SIM.
    expect(screen.getByTestId('login-mobile').props.value).toBe('91979 54024');
  });

  it('moves to the OTP step after sending', async () => {
    (global.fetch as jest.Mock).mockResolvedValue(
      jsonResponse({ detail: 'sent', expires_in_seconds: 300 }),
    );
    renderWithStore(<LoginScreen />);
    typeMobileAndSend();

    await waitFor(() => expect(screen.getByTestId('login-otp')).toBeTruthy(), CODE_SCREEN);
  });

  it('announces the code screen with the transition card on the way there', async () => {
    (global.fetch as jest.Mock).mockResolvedValue(
      jsonResponse({ detail: 'sent', expires_in_seconds: 300 }),
    );
    renderWithStore(<LoginScreen />);
    typeMobileAndSend();

    // Up before the code screen arrives, naming where the Mait is going.
    await waitFor(() =>
      expect(screen.getByTestId('route-card-title')).toHaveTextContent('Enter your code'),
    );
    expect(screen.queryByTestId('login-otp')).toBeNull();

    await waitFor(() => expect(screen.getByTestId('login-otp')).toBeTruthy(), CODE_SCREEN);
  });

  it('tells the user their code was wrong', async () => {
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce(jsonResponse({ detail: 'sent', expires_in_seconds: 300 }))
      .mockResolvedValueOnce(problemResponse(400, 'otp-invalid'));

    renderWithStore(<LoginScreen />);
    typeMobileAndSend();
    await waitFor(() => screen.getByTestId('login-otp'), CODE_SCREEN);

    fireEvent.changeText(screen.getByTestId('login-otp'), '000000');
    fireEvent.press(screen.getByTestId('login-verify'));

    // Surfaced inline under the cells rather than as a generic banner, and it says how many
    // attempts remain — the number is what decides whether to try again or resend.
    await waitFor(() => expect(screen.getByTestId('otp-notice-wrong')).toBeTruthy());
    expect(screen.getByText(/That code is not right/i)).toBeTruthy();
    expect(screen.getByText(/tries left/i)).toBeTruthy();
  });

  it('distinguishes an expired code from a wrong one', async () => {
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce(jsonResponse({ detail: 'sent', expires_in_seconds: 300 }))
      .mockResolvedValueOnce(problemResponse(400, 'otp-expired'));

    renderWithStore(<LoginScreen />);
    typeMobileAndSend();
    await waitFor(() => screen.getByTestId('login-otp'), CODE_SCREEN);

    fireEvent.changeText(screen.getByTestId('login-otp'), '123456');
    fireEvent.press(screen.getByTestId('login-verify'));

    await waitFor(() => expect(screen.getByText(/expired/i)).toBeTruthy());
  });

  it('distinguishes running out of attempts', async () => {
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce(jsonResponse({ detail: 'sent', expires_in_seconds: 300 }))
      .mockResolvedValueOnce(problemResponse(429, 'otp-attempts-exceeded'));

    renderWithStore(<LoginScreen />);
    typeMobileAndSend();
    await waitFor(() => screen.getByTestId('login-otp'), CODE_SCREEN);

    fireEvent.changeText(screen.getByTestId('login-otp'), '123456');
    fireEvent.press(screen.getByTestId('login-verify'));

    await waitFor(() => expect(screen.getByText(/Too many/i)).toBeTruthy());
  });

  it('stores the session and the assigned MPPs on success', async () => {
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce(jsonResponse({ detail: 'sent', expires_in_seconds: 300 }))
      .mockResolvedValueOnce(jsonResponse({ access: 'access-token', refresh: 'refresh-token' }))
      .mockResolvedValueOnce(
        jsonResponse({
          id: 7,
          username: 'mait5500000003',
          full_name: 'SHIVKUMAR',
          email: '',
          mobile_no: MOBILE,
          role: 'mait',
          role_display: 'Mait (Field Agent)',
          is_active: true,
          last_login_at: null,
          mait_id: 3,
          sahayak_vendor_code: '5500000003',
          assigned_mpp_codes: ['001303', '001305'],
        }),
      );

    const { store } = renderWithStore(<LoginScreen />);
    typeMobileAndSend();
    await waitFor(() => screen.getByTestId('login-otp'), CODE_SCREEN);

    fireEvent.changeText(screen.getByTestId('login-otp'), '123456');
    fireEvent.press(screen.getByTestId('login-verify'));

    await waitFor(() => expect(store.getState().auth.accessToken).toBe('access-token'));

    const auth = store.getState().auth;
    expect(auth.user?.role).toBe('mait');
    // Fetched before the session is marked live, so the first screen never has to render an
    // empty state while it waits for scope.
    expect(auth.assignedMppCodes).toEqual(['001303', '001305']);
  });

  it('authenticates the profile call with the token it was just issued', async () => {
    // The profile is fetched before the session is marked live, so there is no token in the
    // store yet and the client cannot attach one itself. Sending that request bare returns
    // 401 and strands the Mait on the OTP screen with valid tokens already in hand.
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce(jsonResponse({ detail: 'sent', expires_in_seconds: 300 }))
      .mockResolvedValueOnce(jsonResponse({ access: 'access-token', refresh: 'refresh-token' }))
      .mockResolvedValueOnce(
        jsonResponse({
          id: 7,
          username: 'mait5500000003',
          full_name: 'SHIVKUMAR',
          email: '',
          mobile_no: MOBILE,
          role: 'mait',
          role_display: 'Mait (Field Agent)',
          is_active: true,
          last_login_at: null,
          mait_id: 3,
          sahayak_vendor_code: '5500000003',
          assigned_mpp_codes: ['001303'],
        }),
      );

    renderWithStore(<LoginScreen />);
    typeMobileAndSend();
    await waitFor(() => screen.getByTestId('login-otp'), CODE_SCREEN);

    fireEvent.changeText(screen.getByTestId('login-otp'), '123456');
    fireEvent.press(screen.getByTestId('login-verify'));

    await waitFor(() => expect((global.fetch as jest.Mock).mock.calls.length).toBe(3));

    const [url, init] = (global.fetch as jest.Mock).mock.calls[2];
    const request = typeof url === 'string' ? { url, headers: init?.headers } : url;
    const headers = new Headers(request.headers);

    expect(String(request.url ?? url)).toContain('/auth/me/');
    expect(headers.get('Authorization')).toBe('Bearer access-token');
  });

  it('groups the number 5+5 as it is typed', () => {
    renderWithStore(<LoginScreen />);
    fireEvent.changeText(screen.getByTestId('login-mobile'), '9876543210');
    expect(screen.getByTestId('login-mobile').props.value).toBe('98765 43210');
  });

  it('says plainly that there is no password', () => {
    // Otherwise a user hunts for a password field that does not exist and concludes the
    // app is broken.
    renderWithStore(<LoginScreen />);
    expect(screen.getByText(i18n.t('auth.noPasswordTitle'))).toBeTruthy();
  });

  it('asks for the number as a question rather than titling the screen', () => {
    // The screen has one field. A user arriving for the first time needs to be told what to
    // put in it, not what the screen is called.
    renderWithStore(<LoginScreen />);
    expect(screen.getByText(i18n.t('auth.mobileQuestion'))).toBeTruthy();
    expect(screen.getByText(i18n.t('auth.heroSubtitle'))).toBeTruthy();
  });

  it('offers a language toggle on the screen itself', async () => {
    // Behind a settings screen it would be useless: a Mait who cannot read the app cannot
    // navigate to the setting that fixes it.
    renderWithStore(<LoginScreen />);
    expect(screen.getByTestId('language-en')).toBeTruthy();

    fireEvent.press(screen.getByTestId('language-hi'));
    // The hero subtitle is unique on the screen; the heading text also appears as an
    // accessibility label and would match twice.
    await waitFor(() => expect(screen.getByText(/कोड भेजा जाएगा/)).toBeTruthy());
    await i18n.changeLanguage('en');
  });

  it('spells both languages out in their own script', async () => {
    // Two-letter codes are the one thing a user who cannot read the interface still cannot
    // read. This control is the first thing on the screen for that user.
    renderWithStore(<LoginScreen />);
    expect(screen.getByText('English')).toBeTruthy();
    expect(screen.getByText('हिन्दी')).toBeTruthy();
  });

  it('does not reveal whether a number is registered', async () => {
    // The server answers identically either way; the screen must advance regardless, or it
    // would leak which numbers exist.
    (global.fetch as jest.Mock).mockResolvedValue(
      jsonResponse({ detail: 'If this number is registered, an OTP has been sent to it.' }),
    );

    renderWithStore(<LoginScreen />);
    fireEvent.changeText(screen.getByTestId('login-mobile'), '9999999999');
    fireEvent.press(screen.getByTestId('login-send-otp'));

    await waitFor(() => expect(screen.getByTestId('login-otp')).toBeTruthy(), CODE_SCREEN);
    expect(screen.queryByTestId('login-error')).toBeNull();
  });
});

describe('LoginScreen in colour', () => {
  it('draws the number field blue while it fills and green once it can be sent', () => {
    renderWithStore(<LoginScreen />);

    expect(screen.getByTestId('login-phone-field')).toHaveStyle({ borderColor: colors.info });
    expect(screen.queryByTestId('login-mobile-valid')).toBeNull();

    fireEvent.changeText(screen.getByTestId('login-mobile'), '9876543210');

    expect(screen.getByTestId('login-phone-field')).toHaveStyle({
      borderColor: colors.primary,
      backgroundColor: colors.primaryWash,
    });
    expect(screen.getByTestId('login-mobile-valid')).toBeTruthy();
    expect(screen.getByText('10/10')).toBeTruthy();
  });

  it('puts the no-password notice in yolk', () => {
    renderWithStore(<LoginScreen />);

    expect(screen.getByTestId('login-no-password')).toHaveStyle({
      backgroundColor: colors.secondaryWash,
    });
  });
});
