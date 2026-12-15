/**
 * Push notifications — registration and tap handling, defensively loaded.
 *
 * Phase-2 groundwork. The native modules (`expo-notifications`, `expo-device`) are added at
 * build time — `npx expo install expo-notifications expo-device` — because they change the
 * native project and so need a new dev client / APK, not just a Metro reload. Until they are
 * present this module **does nothing**: every entry point checks that the module loaded and
 * returns quietly otherwise, so a JS-only run (or Expo Go, which no longer carries a push
 * service) never crashes and the rest of the app is untouched.
 *
 * What it does once built: asks for permission, reads this install's Expo push token, and
 * registers it with the server (`POST /push/register/`). The server sends the Hindi
 * notification through Expo when the CRM desk raises an AI service request. Tapping the
 * notification calls back into navigation to open the requests list.
 *
 * The token goes to Expo's service, not to Google directly; delivery to the handset uses the
 * FCM credentials the EAS build carries. Nothing secret lives here.
 */

import { useEffect, useRef } from 'react';
import { Platform } from 'react-native';

import { useRegisterPushDeviceMutation } from '@api/endpoints';

// Loaded with `require`, not `import`, and wrapped: a missing native module is a quiet null
// here rather than a bundling or startup crash. `require` of an absent package still fails to
// *bundle*, which is why these are declared in package.json — but the try/catch also covers
// the case of a JS runtime (tests, Expo Go) where the native side is not linked.
let Notifications: any = null;
let Device: any = null;
try {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  Notifications = require('expo-notifications');
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  Device = require('expo-device');
} catch {
  Notifications = null;
  Device = null;
}

/** The EAS project id, needed by `getExpoPushTokenAsync`. Read from the app config. */
function projectId(): string | undefined {
  try {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const Constants = require('expo-constants').default;
    return (
      Constants?.expoConfig?.extra?.eas?.projectId ??
      Constants?.easConfig?.projectId ??
      undefined
    );
  } catch {
    return undefined;
  }
}

/** The payload the server attaches, read off a tapped notification. */
export interface PushData {
  type?: string;
  request_id?: number;
  member_code?: string;
  mpp_code?: string;
}

const AI_SERVICE_CHANNEL = 'ai-service';

/** True only when the native module is present — the guard every entry point shares. */
function available(): boolean {
  return !!Notifications;
}

/**
 * The Android channel the AI-service notifications arrive on. Android groups and ranks by
 * channel, and a high-importance one is what makes the handset buzz and show a heads-up rather
 * than a silent tray entry. No-op off Android or before the module is built.
 */
async function ensureAndroidChannel(): Promise<void> {
  if (!available() || Platform.OS !== 'android') {
    return;
  }
  try {
    await Notifications.setNotificationChannelAsync(AI_SERVICE_CHANNEL, {
      name: 'AI Service Requests',
      importance: Notifications.AndroidImportance?.HIGH ?? 4,
      vibrationPattern: [0, 250, 250, 250],
      lightColor: '#3BB77E',
    });
  } catch {
    /* non-fatal — the notification still arrives on the default channel */
  }
}

/**
 * Permission + token for this install, or null if unavailable, declined, or not a real device.
 * Never throws.
 */
async function registerForPushAsync(): Promise<{ token: string; platform: string } | null> {
  if (!available()) {
    return null;
  }
  try {
    // A simulator/emulator has no push transport; asking there only produces a confusing error.
    if (Device && Device.isDevice === false) {
      return null;
    }

    const settings = await Notifications.getPermissionsAsync();
    let granted = settings.granted || settings.status === 'granted';
    if (!granted) {
      const asked = await Notifications.requestPermissionsAsync();
      granted = asked.granted || asked.status === 'granted';
    }
    if (!granted) {
      return null;
    }

    const pid = projectId();
    const result = await Notifications.getExpoPushTokenAsync(pid ? { projectId: pid } : undefined);
    const token = result?.data;
    if (!token) {
      return null;
    }
    return { token, platform: Platform.OS };
  } catch {
    return null;
  }
}

/**
 * Wire this Mait's handset for push, once, when signed in.
 *
 * - Registers the token with the server (best effort; a failure is retried next launch).
 * - Shows an alert for a notification that lands while the app is foregrounded.
 * - Calls `onTapRequest` when the Mait taps an AI-service notification, with its data — the
 *   navigation layer uses that to open the requests list (and, in a later phase, the member).
 *
 * Entirely inert until the native module is built in, and safe to mount unconditionally.
 */
export function usePushRegistration(opts: {
  enabled: boolean;
  onTapRequest?: (data: PushData) => void;
}): void {
  const { enabled, onTapRequest } = opts;
  const [registerDevice] = useRegisterPushDeviceMutation();
  const onTapRef = useRef(onTapRequest);
  onTapRef.current = onTapRequest;

  // Register the token (and channel) when a field user signs in.
  useEffect(() => {
    if (!enabled || !available()) {
      return;
    }
    let cancelled = false;
    (async () => {
      await ensureAndroidChannel();
      const reg = await registerForPushAsync();
      if (!reg || cancelled) {
        return;
      }
      try {
        await registerDevice(reg).unwrap();
      } catch {
        /* best effort — the push just won't arrive until a later launch succeeds */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [enabled, registerDevice]);

  // Foreground presentation + tap handling.
  useEffect(() => {
    if (!available()) {
      return;
    }
    try {
      Notifications.setNotificationHandler({
        handleNotification: async () => ({
          shouldShowAlert: true,
          shouldShowBanner: true,
          shouldShowList: true,
          shouldPlaySound: true,
          shouldSetBadge: false,
        }),
      });
    } catch {
      /* non-fatal */
    }

    let subscription: { remove: () => void } | null = null;
    try {
      subscription = Notifications.addNotificationResponseReceivedListener((response: any) => {
        const data = (response?.notification?.request?.content?.data ?? {}) as PushData;
        if (data?.type === 'ai_service_request') {
          onTapRef.current?.(data);
        }
      });
    } catch {
      subscription = null;
    }
    return () => {
      try {
        subscription?.remove();
      } catch {
        /* ignore */
      }
    };
  }, []);
}
