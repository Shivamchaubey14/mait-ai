/**
 * Why the server would not accept the proof photo — in Hindi, as a card, not a system alert.
 *
 * The old path showed `Alert.alert("Could not close", "Validation failed")`, which tells a Mait
 * nothing: not which part was wrong, not what to do. A refusal here is almost always one of a
 * handful of things (the photo itself, the phone's clock, the location), so each field the
 * server named is turned into one plain Hindi line with what to do about it, the server's own
 * words kept underneath for the office.
 */

import React from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';

import AppText from '@/components/AppText';
import type { ProblemDetails } from '@api/client';
import { colors, radius, spacing, typography } from '@theme/tokens';

interface Line {
  hi: string;
  en: string;
}

const GPS_LINE: Line = {
  hi: 'लोकेशन (GPS) सही नहीं मिली। लोकेशन चालू करें और खुले में जाकर दोबारा फोटो लें।',
  en: 'The location (GPS) was not valid. Turn location on, step outside and take the photo again.',
};

const FIELD_LINES: Record<string, Line> = {
  gps_lat: GPS_LINE,
  gps_lng: GPS_LINE,
  gps_source: GPS_LINE,
  photo: {
    hi: 'फोटो स्वीकार नहीं हुई। पशु के पास से साफ़ फोटो लें जिसमें दस्ताने पहना हाथ और AI गन साफ़ दिखाई दें।',
    en: 'The photo was not accepted. Take a clear photo at the animal showing the gloved hand and the AI gun.',
  },
  performed_at: {
    hi: 'फोन की तारीख या समय गलत है। फोन की सेटिंग में तारीख/समय सही करके दोबारा भेजें।',
    en: "The phone's date or time is wrong. Correct it in the phone's settings and send again.",
  },
  photo_source: {
    hi: 'फोटो कैमरा से उसी समय लेनी होगी। गैलरी की पुरानी फोटो नहीं चलेगी।',
    en: 'The photo must be taken with the camera now; an old gallery photo is not accepted.',
  },
};

const GENERIC: Line = {
  hi: 'यह AI दर्ज नहीं हो सका। फोटो में पशु, दस्ताने पहना हाथ और AI गन साफ़ दिखाएँ और दोबारा कोशिश करें। फिर भी न हो तो ऑफिस से संपर्क करें।',
  en: 'This AI could not be recorded. Show the animal, the gloved hand and the AI gun clearly and try again. If it still fails, call the office.',
};

/** The Hindi/English lines for a refusal, one per field the server named. */
export function explainPhotoProblem(body?: ProblemDetails | null, fallback?: string): Line[] {
  const lines: Line[] = [];
  const seen = new Set<Line>();
  Object.entries(body?.errors ?? {}).forEach(([field, messages]) => {
    const known = FIELD_LINES[field];
    if (known) {
      if (!seen.has(known)) {
        seen.add(known);
        lines.push(known);
      }
      return;
    }
    const text = (messages ?? []).join(' ');
    if (text) {
      lines.push({ hi: text, en: '' });
    }
  });
  if (lines.length === 0) {
    const detail = body?.detail || fallback || '';
    // "Validation failed" alone is the server's title, not an explanation — say what it means.
    if (!detail || /^validation failed\.?$/i.test(detail.trim())) {
      return [GENERIC];
    }
    return [{ hi: GENERIC.hi, en: detail }];
  }
  return lines;
}

export default function PhotoProblemCard({
  visible,
  problemBody,
  problem,
  onRetake,
  onClose,
}: {
  visible: boolean;
  problemBody?: ProblemDetails | null;
  problem?: string | null;
  onRetake: () => void;
  onClose: () => void;
}): React.JSX.Element {
  const lines = explainPhotoProblem(problemBody, problem ?? undefined);
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <View style={styles.backdrop}>
        <View style={styles.card} testID="photo-problem-card">
          <View style={styles.icon}>
            <Ionicons name="alert-circle" size={32} color={colors.surface} />
          </View>
          <AppText style={styles.title}>AI दर्ज नहीं हुआ</AppText>
          <AppText style={styles.subtitle}>क्या गलत हुआ:</AppText>
          <ScrollView style={styles.list} contentContainerStyle={styles.listBody}>
            {lines.map((line, index) => (
              <View key={index} style={styles.line}>
                <Ionicons name="close-circle" size={18} color={colors.error} />
                <View style={styles.flex}>
                  <AppText style={styles.lineHi}>{line.hi}</AppText>
                  {line.en ? <AppText style={styles.lineEn}>{line.en}</AppText> : null}
                </View>
              </View>
            ))}
          </ScrollView>
          <Pressable
            accessibilityRole="button"
            onPress={onRetake}
            style={({ pressed }) => [styles.primary, pressed && styles.pressed]}
            testID="photo-problem-retake"
          >
            <Ionicons name="camera" size={18} color={colors.surface} />
            <AppText style={styles.primaryLabel}>दोबारा फोटो लें</AppText>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            onPress={onClose}
            style={styles.secondary}
            testID="photo-problem-close"
          >
            <AppText style={styles.secondaryLabel}>बंद करें</AppText>
          </Pressable>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.55)',
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing[4],
  },
  card: {
    width: '100%',
    maxWidth: 420,
    maxHeight: '85%',
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: spacing[5],
    alignItems: 'center',
  },
  icon: {
    width: 56,
    height: 56,
    borderRadius: 28,
    backgroundColor: colors.error,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: spacing[3],
  },
  title: { ...typography.h2, color: colors.ink, textAlign: 'center' },
  subtitle: {
    ...typography.label,
    color: colors.textMuted,
    alignSelf: 'flex-start',
    marginTop: spacing[3],
    marginBottom: spacing[2],
  },
  list: { alignSelf: 'stretch', flexGrow: 0 },
  listBody: { gap: spacing[3] },
  flex: { flex: 1 },
  line: {
    flexDirection: 'row',
    gap: spacing[2],
    backgroundColor: '#FDECEA',
    borderRadius: radius.md,
    padding: spacing[3],
  },
  lineHi: { ...typography.body, color: colors.ink },
  lineEn: { ...typography.caption, color: colors.textMuted, marginTop: 2 },
  primary: {
    marginTop: spacing[4],
    alignSelf: 'stretch',
    flexDirection: 'row',
    justifyContent: 'center',
    alignItems: 'center',
    gap: spacing[2],
    backgroundColor: colors.primary,
    borderRadius: radius.md,
    paddingVertical: spacing[3],
  },
  pressed: { opacity: 0.85 },
  primaryLabel: { ...typography.bodyStrong, color: colors.surface },
  secondary: { marginTop: spacing[2], paddingVertical: spacing[2] },
  secondaryLabel: { ...typography.bodyStrong, color: colors.textMuted },
});
