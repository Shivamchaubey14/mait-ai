/**
 * Application shell.
 *
 * Wires the providers every screen depends on and reads the stored session at launch. Which
 * of splash, login and the navigator is on screen is `src/navigation/Shell.tsx`.
 */

import React, { useEffect } from 'react';
import { LogBox } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { Provider } from 'react-redux';
import { useFonts } from 'expo-font';
import { Outfit_600SemiBold, Outfit_700Bold } from '@expo-google-fonts/outfit';
import { Nunito_400Regular, Nunito_600SemiBold, Nunito_700Bold } from '@expo-google-fonts/nunito';
import { TiroDevanagariHindi_400Regular } from '@expo-google-fonts/tiro-devanagari-hindi';

import { restoreLanguage } from '@/i18n';
import { registerBackgroundSync } from '@api/backgroundSync';
import { maitaiApi } from '@api/endpoints';
import { profileRefreshed, sessionRestored } from '@/features/auth/authSlice';
import { toAuthUser } from '@/features/auth/liveScope';
import { loadSession } from '@/features/auth/session';
import { discoverServerAddress, restoreServerAddress } from '@/config/serverAddress';
import Shell from '@/navigation/Shell';
import { store } from '@/store';

// The queue's own report of what it holds (see `describeQueue`) is for the Metro terminal, not
// for a yellow box over the screen of whoever is testing on a handset.
if (__DEV__) {
  // `expo-notifications` warns on every launch inside Expo Go (no remote push there) — expected,
  // and nothing a tester can act on.
  LogBox.ignoreLogs(['[queue]', 'expo-notifications']);
}

export default function App(): React.JSX.Element {
  // Outfit for headings, Nunito for body — the same pairing as the Distributor Management
  // System, so the dairy's apps read as one family — and Tiro Devanagari
  // Hindi for anything in Hindi (see `AppText`). Rendering before they load would show the
  // system font and then reflow — visible, and worse on the low-end hardware this runs on.
  const [fontsLoaded] = useFonts({
    Outfit_600SemiBold,
    Outfit_700Bold,
    Nunito_400Regular,
    Nunito_600SemiBold,
    Nunito_700Bold,
    TiroDevanagariHindi_400Regular,
  });

  // Read once at launch. A Mait stays signed in until they sign out — the access token
  // expires in fifteen minutes and refreshes itself, so the session lasts as long as the
  // refresh token does rather than as long as the app happens to stay in memory.
  useEffect(() => {
    // Ask the OS to drain the offline queue in the background from now on, even with the app
    // closed (see `api/backgroundSync`). Fire-and-forget and idempotent: it registers once and
    // is a no-op on every launch after, and it stays silent where the OS forbids background work.
    registerBackgroundSync();

    // The server's last known address first, before any request can go out — then ask whether
    // it has moved, without holding the launch up for the answer. The saved language beside it,
    // so the first screen is drawn in it rather than in English and then redrawn.
    Promise.all([restoreServerAddress(), restoreLanguage()])
      .then(() => {
        discoverServerAddress({ force: true });
        return loadSession();
      })
      .then(async session => {
        store.dispatch(
          sessionRestored(
            session
              ? {
                  access: session.accessToken,
                  refresh: session.refreshToken,
                  user: session.user,
                  assignedMppCodes: session.assignedMppCodes,
                }
              : null,
          ),
        );

        if (!session) {
          return;
        }

        /**
         * Then ask the server who this is.
         *
         * What comes off disk is whatever was written the day the Mait signed in, and the
         * refresh token keeps that alive for weeks — so a detail the app learned to store later
         * is absent on every older session, and reopening the app never brings it back. The
         * Sahayak code arrived exactly that way. Reassignment has the same shape: a Mait moved
         * to different MPPs goes on being shown the old ones until they happen to sign out.
         *
         * Deliberately not awaited before the app renders, and deliberately swallowed on
         * failure. The stored session is enough to work with — this app is built to run in a
         * village with no signal, and a launch that hung on a network call, or signed a Mait
         * out because one failed, would be a far worse bug than a stale name.
         */
        try {
          const me = await store
            .dispatch(maitaiApi.endpoints.getCurrentUser.initiate(session.accessToken))
            .unwrap();

          store.dispatch(
            profileRefreshed({
              // The same mapping sign-in and the live refresh use, so a field added to one —
              // the store a keeper works — cannot be forgotten on the launch path.
              user: toAuthUser(me),
              assignedMppCodes: me.assigned_mpp_codes,
            }),
          );
        } catch {
          // Offline, or the server is down. The session on disk still signs every request.
        }
      });
  }, []);

  return (
    <Provider store={store}>
      <SafeAreaProvider>
        <StatusBar style="light" />
        {/* The splash renders in the system font for the moment before the real ones
            arrive. That is deliberate — a blank Ink field would look like a hang, and the
            wordmark is type either way. */}
        <Shell fontsLoaded={fontsLoaded} />
      </SafeAreaProvider>
    </Provider>
  );
}
