/**
 * The offline banner — the Distributor Management System's pattern, in this app.
 *
 * A slim strip across the top in warning colours, shown only when it has something to say:
 * offline (and when the phone last reached the server), and how many records are waiting to
 * send. Tapping it opens the waiting list. Online with nothing waiting, it is not there at all.
 *
 * It takes the top inset itself and tells the screens under it that none is left, so their own
 * safe-area padding does not double up beneath it. The tree is the same whether or not it shows,
 * so the screens below never remount when the signal comes and goes.
 */

import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import { SafeAreaInsetsContext, useSafeAreaInsets } from 'react-native-safe-area-context';
import { useTranslation } from 'react-i18next';

import AppText from '@/components/AppText';
import { spacing, typography } from '@theme/tokens';

/** DMS's warning palette: soft yolk wash, a darker rule, brown text that reads on it. */
const WARN = { soft: '#FDF5D8', border: '#F2DD94', text: '#8A5300' };

export default function OfflineBanner({
  online,
  pending,
  lastSyncAt,
  onPress,
  children,
}: {
  online: boolean;
  /** Records on the phone waiting to reach the server. */
  pending: number;
  /** When the phone last synced, already formatted for display (e.g. "4:05 pm"). */
  lastSyncAt?: string | null;
  onPress?: () => void;
  children: React.ReactNode;
}): React.JSX.Element {
  const { t } = useTranslation();
  const insets = useSafeAreaInsets();
  const show = !online || pending > 0;

  const parts = [
    !online
      ? lastSyncAt
        ? t('offline.bannerOffline', { time: lastSyncAt })
        : t('offline.bannerOfflineNever')
      : null,
    pending > 0 ? t('offline.bannerPending', { count: pending }) : null,
  ].filter(Boolean);

  return (
    <View style={styles.root}>
      {show ? (
        <Pressable
          accessibilityRole="button"
          accessibilityLiveRegion="polite"
          onPress={onPress}
          style={[styles.bar, { paddingTop: insets.top + 6 }]}
          testID="offline-banner"
        >
          <Ionicons
            name={online ? 'sync-outline' : 'cloud-offline-outline'}
            size={16}
            color={WARN.text}
          />
          <View style={styles.flex}>
            <AppText style={styles.text}>{parts.join(' · ')}</AppText>
            {!online ? <AppText style={styles.sub}>{t('offline.bannerSaved')}</AppText> : null}
          </View>
          {onPress ? <Ionicons name="chevron-forward" size={16} color={WARN.text} /> : null}
        </Pressable>
      ) : null}
      <SafeAreaInsetsContext.Provider value={show ? { ...insets, top: 0 } : insets}>
        <View style={styles.flex}>{children}</View>
      </SafeAreaInsetsContext.Provider>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  flex: { flex: 1 },
  bar: {
    paddingBottom: 6,
    paddingHorizontal: spacing[4],
    backgroundColor: WARN.soft,
    borderBottomWidth: 1,
    borderBottomColor: WARN.border,
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
  },
  text: { ...typography.label, color: WARN.text },
  sub: { ...typography.caption, color: WARN.text },
});
