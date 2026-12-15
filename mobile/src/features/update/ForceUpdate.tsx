/**
 * The forced update.
 *
 * Maits do not update the app on their own, so the server decides: when this build is older
 * than `MOBILE_MIN_VERSION` the whole app is replaced by one bilingual card with an Update
 * button that opens the new APK, and nothing else can be done until it is installed.
 *
 * Two ways in, so it holds whichever the Mait hits first:
 *  - the app asks `GET /auth/app-version/` at launch and every time it comes back to the
 *    foreground, and compares its own version;
 *  - any API call the server refused with **426** (`app_update_required`) trips the same card —
 *    the server is the authority, so a build that thinks it is current still obeys it.
 */

import React, { useCallback, useEffect, useState } from 'react';
import { AppState, Linking, Pressable, StyleSheet, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import Constants from 'expo-constants';

import AppText from '@/components/AppText';
import { colors, radius, spacing, typography } from '@theme/tokens';

/** This build's own version (app.json `expo.version`). */
export const APP_VERSION: string = Constants.expoConfig?.version ?? '0.0.0';

export interface UpdateInfo {
  min: string;
  latest?: string;
  update_url?: string;
  message?: { en?: string; hi?: string };
}

function parts(version: string): number[] {
  const out = (version || '').split('.').map(piece => parseInt(piece.replace(/\D/g, ''), 10) || 0);
  while (out.length < 3) {
    out.push(0);
  }
  return out;
}

export function versionBelow(version: string, minimum: string): boolean {
  const a = parts(version);
  const b = parts(minimum);
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
    const x = a[i] ?? 0;
    const y = b[i] ?? 0;
    if (x !== y) {
      return x < y;
    }
  }
  return false;
}

// -- a tiny store the API client can write to without importing React -------------------------
let required: UpdateInfo | null = null;
const listeners = new Set<(info: UpdateInfo | null) => void>();

/** Called by the API client on a 426, and by the launch check. */
export function requireUpdate(info: UpdateInfo): void {
  required = info;
  listeners.forEach(listener => listener(info));
}

function useRequiredUpdate(): UpdateInfo | null {
  const [info, setInfo] = useState<UpdateInfo | null>(required);
  useEffect(() => {
    listeners.add(setInfo);
    return () => {
      listeners.delete(setInfo);
    };
  }, []);
  return info;
}

/**
 * Ask the server what it requires. Silent on any failure — a handset with no signal keeps
 * working offline; the 426 path catches it the moment it next reaches the server.
 */
async function checkServer(apiBase: () => string): Promise<void> {
  try {
    const response = await fetch(`${apiBase()}/auth/app-version/`, {
      headers: { Accept: 'application/json', 'X-App-Version': APP_VERSION },
    });
    if (!response.ok) {
      return;
    }
    const info = (await response.json()) as UpdateInfo;
    if (info?.min && versionBelow(APP_VERSION, info.min)) {
      requireUpdate(info);
    }
  } catch {
    // Offline or unreachable: nothing to decide.
  }
}

export function ForceUpdateGate({
  apiBase,
  children,
}: {
  apiBase: () => string;
  children: React.ReactNode;
}): React.JSX.Element {
  const info = useRequiredUpdate();

  const check = useCallback(() => checkServer(apiBase), [apiBase]);

  useEffect(() => {
    check();
    const subscription = AppState.addEventListener('change', state => {
      if (state === 'active') {
        check();
      }
    });
    return () => subscription.remove();
  }, [check]);

  if (!info) {
    return <>{children}</>;
  }

  const url = info.update_url ?? '';
  return (
    <View style={styles.root} testID="force-update">
      <View style={styles.card}>
        <View style={styles.icon}>
          <Ionicons name="cloud-download" size={36} color={colors.surface} />
        </View>
        <AppText style={styles.title}>नया संस्करण ज़रूरी है</AppText>
        <AppText style={styles.titleEn}>Update required</AppText>
        <AppText style={styles.body}>
          {info.message?.hi ??
            'Mait AI का नया संस्करण ज़रूरी है। आगे बढ़ने के लिए कृपया नया संस्करण इंस्टॉल करें।'}
        </AppText>
        <AppText style={styles.bodyEn}>
          {info.message?.en ??
            'A new version of Mait AI is required. Please install it to continue.'}
        </AppText>
        <AppText style={styles.version}>
          {`आपका संस्करण / Your version: ${APP_VERSION}  ·  ज़रूरी / Required: ${info.min}`}
        </AppText>
        {url ? (
          <Pressable
            accessibilityRole="button"
            onPress={() => Linking.openURL(url)}
            style={({ pressed }) => [styles.button, pressed && styles.buttonPressed]}
            testID="force-update-install"
          >
            <Ionicons name="download" size={20} color={colors.surface} />
            <AppText style={styles.buttonLabel}>अपडेट करें / Update</AppText>
          </Pressable>
        ) : (
          <AppText style={styles.bodyEn}>
            ऑफिस से नया ऐप लें / Ask the office for the new app.
          </AppText>
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: colors.ink,
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing[5],
  },
  card: {
    width: '100%',
    maxWidth: 420,
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: spacing[5],
    alignItems: 'center',
    gap: spacing[2],
  },
  icon: {
    width: 64,
    height: 64,
    borderRadius: 32,
    backgroundColor: colors.primary,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: spacing[2],
  },
  title: { ...typography.h2, color: colors.ink, textAlign: 'center' },
  titleEn: { ...typography.bodyStrong, color: colors.textMuted, textAlign: 'center' },
  body: { ...typography.body, color: colors.ink, textAlign: 'center', marginTop: spacing[2] },
  bodyEn: { ...typography.caption, color: colors.textMuted, textAlign: 'center' },
  version: { ...typography.caption, color: colors.textMuted, textAlign: 'center' },
  button: {
    marginTop: spacing[4],
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing[2],
    backgroundColor: colors.primary,
    borderRadius: radius.md,
    paddingVertical: spacing[3],
    paddingHorizontal: spacing[5],
    alignSelf: 'stretch',
  },
  buttonPressed: { opacity: 0.85 },
  buttonLabel: { ...typography.bodyStrong, color: colors.surface },
});
