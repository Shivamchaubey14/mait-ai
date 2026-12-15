/**
 * AI Service Notifications — the Mait's work queue (SRS §6.3, phase 2).
 *
 * The CRM desk raises a request ("a member's cattle is in heat — do the AI") for the Mait who
 * covers that member's MPP. This screen is where the Mait sees those requests: one card per
 * request, carrying who she is, the MPP to visit, and the desk's message (in Hindi). Tapping a
 * card opens the capture flow pre-seeded to that member, landing on her OTP verification.
 *
 * Read-only and additive: it never writes a capture by itself, and the rest of the app does not
 * depend on it. A Mait with no requests sees a calm empty state, not an error.
 */

import React, { useCallback } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import { Pressable } from 'react-native';
import { useTranslation } from 'react-i18next';

import AppText from '@/components/AppText';
import { AppHero } from '@/components/frame';
import { EmptyState, SkeletonList } from '@/components/states';
import Glyph from '@/components/glyph';
import type { ServiceRequest } from '@api/types';
import { useListServiceRequestsQuery } from '@api/endpoints';
import { colors, radius, shadows, spacing, typography } from '@theme/tokens';

interface Props {
  /** Open the capture flow for this request (pre-seeded member → OTP verification). */
  onOpenRequest: (request: ServiceRequest) => void;
  onBack: () => void;
}

/** The tone of the little priority tag — urgent shouts, the rest stay quiet. */
function priorityTone(priority: string): { bg: string; fg: string } {
  switch (priority) {
    case 'urgent':
      return { bg: colors.errorWash, fg: colors.error };
    case 'high':
      return { bg: colors.secondaryWash, fg: colors.secondaryPressed };
    case 'low':
      return { bg: colors.infoWash, fg: colors.info };
    default:
      return { bg: colors.primaryWash, fg: colors.primaryDark };
  }
}

export default function NotificationsScreen({ onOpenRequest, onBack }: Props): React.JSX.Element {
  const { t } = useTranslation();
  // Open = unfulfilled (pending / acknowledged / in progress), matching the home bell. A request
  // the Mait has acknowledged but not yet inseminated stays on this list — acknowledging is not
  // the work — so the list and the bell never disagree about what is still owed.
  const { data, isLoading, isError, isFetching, refetch } = useListServiceRequestsQuery({
    open: true,
  });

  const requests = data?.results ?? [];

  const onRefresh = useCallback(() => {
    refetch();
  }, [refetch]);

  return (
    <View style={styles.root}>
      <AppHero
        eyebrow={t('notifications.eyebrow')}
        title={t('notifications.title')}
        subtitle={t('notifications.subtitle')}
        onBack={onBack}
        pill={requests.length ? t('notifications.countPill', { count: requests.length }) : undefined}
        testID="notifications-hero"
      />

      <ScrollView
        style={styles.scroll}
        contentContainerStyle={styles.content}
        refreshControl={
          <RefreshControl
            refreshing={isFetching && !isLoading}
            onRefresh={onRefresh}
            tintColor={colors.primary}
            colors={[colors.primary]}
          />
        }
      >
        {isLoading && <SkeletonList rows={3} />}

        {isError && !isLoading && (
          <View style={styles.noticeError} testID="notifications-error">
            <Glyph name="alert-circle" size={18} color={colors.error} />
            <AppText style={styles.noticeErrorText}>{t('notifications.loadError')}</AppText>
          </View>
        )}

        {!isLoading && !isError && requests.length === 0 && (
          <EmptyState
            title={t('notifications.emptyTitle')}
            body={t('notifications.emptyBody')}
            testID="notifications-empty"
          />
        )}

        {!isLoading &&
          !isError &&
          requests.map(request => (
            <RequestCard key={request.id} request={request} onPress={() => onOpenRequest(request)} />
          ))}

        <View style={styles.bottomSpacer} />
      </ScrollView>
    </View>
  );
}

/** One request, as a rounded card the Mait taps to begin. */
function RequestCard({
  request,
  onPress,
}: {
  request: ServiceRequest;
  onPress: () => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const tone = priorityTone(request.priority);
  const priorityLabel = t(`notifications.priority.${request.priority}`, {
    defaultValue: request.priority,
  });

  return (
    <Pressable
      style={({ pressed }) => [styles.card, pressed && styles.cardPressed]}
      onPress={onPress}
      accessibilityRole="button"
      testID={`notification-${request.id}`}
    >
      {/* Top: member + priority */}
      <View style={styles.cardTop}>
        <View style={styles.avatar}>
          <Glyph name="person" size={20} color={colors.primaryDark} />
        </View>
        <View style={styles.cardIdentity}>
          <AppText style={styles.memberName} numberOfLines={1}>
            {request.member_name || request.member_code}
          </AppText>
          <AppText style={styles.memberCode} numberOfLines={1}>
            {request.member_code}
            {request.member_mobile ? ` · ${request.member_mobile}` : ''}
          </AppText>
        </View>
        <View style={[styles.priorityTag, { backgroundColor: tone.bg }]}>
          <AppText style={[styles.priorityText, { color: tone.fg }]}>{priorityLabel}</AppText>
        </View>
      </View>

      {/* A request already acknowledged (or under way) stays on the list until the AI is done, so
          it is tagged — otherwise it looks identical to a brand-new one and the Mait cannot tell
          which they have already taken on. */}
      {(request.status === 'acknowledged' || request.status === 'in_progress') && (
        <View style={styles.statusTag} testID={`notification-status-${request.id}`}>
          <Glyph name="time" size={13} color={colors.secondaryPressed} />
          <AppText style={styles.statusTagText}>
            {request.status === 'acknowledged'
              ? t('notifications.acknowledgedTag')
              : t('notifications.inProgressTag')}
          </AppText>
        </View>
      )}

      {/* MPP to visit */}
      <View style={styles.infoRow}>
        <Glyph name="storefront" size={16} color={colors.textMuted} />
        <AppText style={styles.infoLabel}>{t('notifications.mppLabel')}</AppText>
        <AppText style={styles.infoValue} numberOfLines={1}>
          {request.mpp_name || '—'}
          {request.mpp_code ? ` (${request.mpp_code})` : ''}
        </AppText>
      </View>

      {/* Reason */}
      {!!(request.reason_display || request.reason) && (
        <View style={styles.infoRow}>
          <Glyph name="medical" size={16} color={colors.textMuted} />
          <AppText style={styles.infoLabel}>{t('notifications.reasonLabel')}</AppText>
          <AppText style={styles.infoValue} numberOfLines={1}>
            {request.reason_display || request.reason}
          </AppText>
        </View>
      )}

      {/* The desk's message (Hindi + English + semen type) */}
      {!!request.note && (
        <View style={styles.messageBox}>
          <View style={styles.messageHeader}>
            <Glyph name="chatbubble-ellipses" size={14} color={colors.primaryDark} />
            <AppText style={styles.messageLabel}>{t('notifications.messageLabel')}</AppText>
          </View>
          <AppText style={styles.messageText}>{request.note}</AppText>
        </View>
      )}

      {/* Call to action */}
      <View style={styles.cardCta}>
        <AppText style={styles.ctaText}>{t('notifications.tapToVerify')}</AppText>
        <Glyph name="arrow-forward" size={18} color={colors.primary} />
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.background },
  scroll: { flex: 1 },
  content: { padding: spacing[4], gap: spacing[3] },
  bottomSpacer: { height: spacing[7] },

  noticeError: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
    backgroundColor: colors.errorWash,
    borderRadius: radius.md,
    padding: spacing[4],
  },
  noticeErrorText: { ...typography.body, color: colors.text, flex: 1 },

  card: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: spacing[4],
    gap: spacing[3],
    borderWidth: 1,
    borderColor: colors.border,
    ...shadows.card,
  },
  cardPressed: { backgroundColor: colors.primaryWash, borderColor: colors.primary },

  cardTop: { flexDirection: 'row', alignItems: 'center', gap: spacing[3] },
  avatar: {
    width: 42,
    height: 42,
    borderRadius: radius.md,
    backgroundColor: colors.primaryWash,
    alignItems: 'center',
    justifyContent: 'center',
  },
  cardIdentity: { flex: 1, minWidth: 0 },
  memberName: { ...typography.h3, color: colors.text },
  memberCode: { ...typography.caption, color: colors.textMuted, marginTop: 2 },

  priorityTag: {
    borderRadius: radius.pill,
    paddingHorizontal: spacing[3],
    paddingVertical: spacing[1],
  },
  priorityText: { ...typography.label, fontSize: 11 },

  statusTag: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    gap: spacing[1],
    marginTop: spacing[2],
    paddingHorizontal: spacing[2],
    paddingVertical: spacing[1],
    borderRadius: radius.pill,
    backgroundColor: colors.secondaryWash,
  },
  statusTagText: { ...typography.label, fontSize: 11, color: colors.secondaryPressed },

  infoRow: { flexDirection: 'row', alignItems: 'center', gap: spacing[2] },
  infoLabel: { ...typography.caption, color: colors.textMuted },
  infoValue: { ...typography.bodyStrong, color: colors.text, flex: 1 },

  messageBox: {
    backgroundColor: colors.primaryWash,
    borderRadius: radius.md,
    padding: spacing[3],
    gap: spacing[1],
  },
  messageHeader: { flexDirection: 'row', alignItems: 'center', gap: spacing[1] },
  messageLabel: {
    ...typography.caption,
    color: colors.primaryDark,
    textTransform: 'uppercase',
    letterSpacing: 0.4,
  },
  messageText: { ...typography.body, color: colors.text },

  cardCta: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'flex-end',
    gap: spacing[2],
    borderTopWidth: 1,
    borderTopColor: colors.border,
    paddingTop: spacing[3],
  },
  ctaText: { ...typography.bodyStrong, color: colors.primary },
});
