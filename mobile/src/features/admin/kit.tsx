/**
 * Small shared pieces for the admin sections that came over from the portal's aside — SUGAM
 * Compiler, SAP Sale Generator, SAP Mappings, AI service requests, AI verification, Download
 * SUGAM Format and Backup. Built from the same tones and type as the rest of the admin app.
 */

import React from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Switch, TextInput, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import * as DocumentPicker from 'expo-document-picker';

import AppText from '@/components/AppText';
import { inputFont } from '@/components/inputFont';
import type { PickedFile } from '@api/files';
import { XLSX_MIME } from '@api/files';
import { colors, MIN_TOUCH_TARGET, radius, spacing, typography } from '@theme/tokens';

import { TONE, type ToneName } from './AdminMaitsScreen';

export function num(n: number | string | null | undefined): string {
  return Number(n ?? 0).toLocaleString('en-IN');
}

export function rupees(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') {
    return '—';
  }
  return `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
}

export function when(iso?: string | null): string {
  if (!iso) {
    return '—';
  }
  const d = new Date(iso);
  const months = [
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ];
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${d.getDate()} ${months[d.getMonth()]} ${d.getFullYear()}, ${hh}:${mm}`;
}

export function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** A white card with a title line. */
export function Card({
  title,
  icon,
  tone = 'blue',
  right,
  children,
  testID,
}: {
  title?: string;
  icon?: string;
  tone?: ToneName;
  right?: React.ReactNode;
  children: React.ReactNode;
  testID?: string;
}): React.JSX.Element {
  return (
    <View style={styles.card} testID={testID}>
      {title ? (
        <View style={styles.cardHead}>
          {icon ? (
            <View style={[styles.cardIcon, { backgroundColor: TONE[tone].solid }]}>
              <Ionicons name={icon as never} size={14} color={TONE[tone].onSolid} />
            </View>
          ) : null}
          <AppText style={styles.cardTitle} numberOfLines={2}>
            {title}
          </AppText>
          {right}
        </View>
      ) : null}
      {children}
    </View>
  );
}

/** The figures across the top of a result, two to a row. */
export function Tiles({
  items,
}: {
  items: { label: string; value: string; tone?: ToneName }[];
}): React.JSX.Element {
  return (
    <View style={styles.tiles}>
      {items.map(item => {
        const look = TONE[item.tone ?? 'slate'];
        return (
          <View
            key={item.label}
            style={[styles.tile, { backgroundColor: look.wash, borderColor: look.border }]}
          >
            <AppText style={[styles.tileValue, { color: look.text }]} numberOfLines={1}>
              {item.value}
            </AppText>
            <AppText style={styles.tileLabel} numberOfLines={2}>
              {item.label}
            </AppText>
          </View>
        );
      })}
    </View>
  );
}

/** One upload slot: what it is, what was chosen, and the button to choose it. */
export function FileSlot({
  title,
  hint,
  files,
  multiple = false,
  optional = false,
  onPick,
  onClear,
  testID,
}: {
  title: string;
  hint: string;
  files: PickedFile[];
  multiple?: boolean;
  optional?: boolean;
  onPick: (files: PickedFile[]) => void;
  onClear: () => void;
  testID: string;
}): React.JSX.Element {
  const chosen = files.length > 0;
  const pick = async () => {
    const result = await DocumentPicker.getDocumentAsync({
      type: [XLSX_MIME, 'application/vnd.ms-excel', 'application/octet-stream'],
      copyToCacheDirectory: true,
      multiple,
    });
    if (result.canceled) {
      return;
    }
    onPick(
      result.assets.map(asset => ({ uri: asset.uri, name: asset.name, mimeType: asset.mimeType })),
    );
  };
  return (
    <View style={[styles.slot, chosen && styles.slotSet]} testID={testID}>
      <View style={styles.slotHead}>
        <Ionicons
          name={chosen ? 'checkmark-circle' : 'document-outline'}
          size={20}
          color={chosen ? colors.primary : colors.textMuted}
        />
        <AppText style={styles.slotTitle} numberOfLines={2}>
          {title}
          {optional ? <AppText style={styles.muted}>{'  (optional)'}</AppText> : null}
        </AppText>
      </View>
      <AppText style={styles.muted}>{hint}</AppText>
      {chosen ? (
        <AppText style={styles.slotFile} numberOfLines={2}>
          {files.length > 1 ? `${files.length} files chosen` : files[0]?.name}
        </AppText>
      ) : null}
      <View style={styles.row}>
        <Button
          label={chosen ? 'Change' : multiple ? 'Choose files' : 'Choose file'}
          icon="folder-open"
          kind="soft"
          onPress={pick}
          testID={`${testID}-pick`}
        />
        {chosen ? <Button label="Clear" kind="plain" onPress={onClear} /> : null}
      </View>
    </View>
  );
}

export function Button({
  label,
  icon,
  kind = 'primary',
  onPress,
  disabled,
  busy,
  testID,
}: {
  label: string;
  icon?: string;
  kind?: 'primary' | 'soft' | 'plain' | 'danger' | 'dark';
  onPress: () => void;
  disabled?: boolean;
  busy?: boolean;
  testID?: string;
}): React.JSX.Element {
  const look = BUTTON[kind];
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled: !!disabled || !!busy }}
      disabled={disabled || busy}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: look.bg, borderColor: look.border },
        (disabled || busy) && styles.off,
        pressed && styles.pressed,
      ]}
      testID={testID}
    >
      {busy ? (
        <ActivityIndicator size="small" color={look.fg} />
      ) : icon ? (
        <Ionicons name={icon as never} size={16} color={look.fg} />
      ) : null}
      <AppText style={[styles.buttonLabel, { color: look.fg }]} numberOfLines={1}>
        {label}
      </AppText>
    </Pressable>
  );
}

const BUTTON = {
  primary: { bg: colors.primary, border: colors.primary, fg: colors.surface },
  dark: { bg: colors.ink, border: colors.ink, fg: colors.surface },
  soft: { bg: colors.infoWash, border: colors.border, fg: colors.info },
  plain: { bg: colors.surface, border: colors.border, fg: colors.ink },
  danger: { bg: colors.surface, border: colors.error, fg: colors.error },
};

export function Check({
  label,
  value,
  onChange,
  testID,
}: {
  label: string;
  value: boolean;
  onChange: (v: boolean) => void;
  testID?: string;
}): React.JSX.Element {
  return (
    <View style={styles.check}>
      <AppText style={styles.checkLabel}>{label}</AppText>
      <Switch value={value} onValueChange={onChange} testID={testID} />
    </View>
  );
}

export function Input({
  label,
  value,
  onChange,
  placeholder,
  multiline,
  testID,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  multiline?: boolean;
  testID?: string;
}): React.JSX.Element {
  return (
    <View style={styles.inputWrap}>
      <AppText style={styles.inputLabel}>{label}</AppText>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholder={placeholder}
        placeholderTextColor={colors.textDisabled}
        multiline={multiline}
        style={[styles.input, multiline && styles.inputMulti, inputFont(value)]}
        testID={testID}
      />
    </View>
  );
}

/** A line of note, worn as a coloured strip. */
export function Note({
  tone = 'yolk',
  title,
  body,
}: {
  tone?: ToneName;
  title?: string;
  body: string;
}): React.JSX.Element {
  const look = TONE[tone];
  return (
    <View style={[styles.note, { backgroundColor: look.wash, borderColor: look.border }]}>
      {title ? <AppText style={[styles.noteTitle, { color: look.text }]}>{title}</AppText> : null}
      <AppText style={styles.noteBody}>{body}</AppText>
    </View>
  );
}

export function KeyValue({ label, value }: { label: string; value?: string | null }) {
  return (
    <View style={styles.kv}>
      <AppText style={styles.kvLabel}>{label}</AppText>
      <AppText style={styles.kvValue}>{value || '—'}</AppText>
    </View>
  );
}

export const kitStyles = StyleSheet.create({
  body: { padding: spacing[4], gap: spacing[3], paddingBottom: spacing[7] },
  muted: { ...typography.caption, color: colors.textMuted },
  row: { flexDirection: 'row', gap: spacing[2], flexWrap: 'wrap', alignItems: 'center' },
  title: { ...typography.h2, color: colors.ink },
  lead: { ...typography.body, color: colors.textMuted },
});

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing[3],
    gap: spacing[2],
  },
  cardHead: { flexDirection: 'row', alignItems: 'center', gap: spacing[2] },
  cardIcon: {
    width: 24,
    height: 24,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  cardTitle: { ...typography.h3, color: colors.ink, flex: 1 },
  tiles: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing[2] },
  tile: {
    flexBasis: '47%',
    flexGrow: 1,
    borderRadius: radius.md,
    borderWidth: 1,
    padding: spacing[3],
  },
  tileValue: { ...typography.h2 },
  tileLabel: { ...typography.caption, color: colors.textMuted },
  slot: {
    borderRadius: radius.md,
    borderWidth: 1,
    borderStyle: 'dashed',
    borderColor: colors.border,
    padding: spacing[3],
    gap: spacing[2],
    backgroundColor: colors.surface,
  },
  slotSet: {
    borderStyle: 'solid',
    borderColor: colors.primary,
    backgroundColor: colors.primaryWash,
  },
  slotHead: { flexDirection: 'row', alignItems: 'center', gap: spacing[2] },
  slotTitle: { ...typography.bodyStrong, color: colors.ink, flex: 1 },
  slotFile: { ...typography.label, color: colors.primaryDark },
  muted: { ...typography.caption, color: colors.textMuted },
  row: { flexDirection: 'row', gap: spacing[2], flexWrap: 'wrap', alignItems: 'center' },
  button: {
    minHeight: MIN_TOUCH_TARGET - 4,
    paddingHorizontal: spacing[3],
    borderRadius: radius.md,
    borderWidth: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing[2],
  },
  buttonLabel: { ...typography.bodyStrong },
  off: { opacity: 0.5 },
  pressed: { opacity: 0.85 },
  check: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing[2],
  },
  checkLabel: { ...typography.body, color: colors.ink, flex: 1 },
  inputWrap: { gap: 4 },
  inputLabel: { ...typography.label, color: colors.textMuted },
  input: {
    ...typography.body,
    color: colors.ink,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: spacing[3],
    paddingVertical: spacing[2],
    backgroundColor: colors.surface,
  },
  inputMulti: { minHeight: 72, textAlignVertical: 'top' },
  note: { borderRadius: radius.md, borderWidth: 1, padding: spacing[3], gap: 2 },
  noteTitle: { ...typography.bodyStrong },
  noteBody: { ...typography.caption, color: colors.ink },
  kv: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    gap: spacing[3],
    paddingVertical: spacing[2],
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  kvLabel: { ...typography.caption, color: colors.textMuted },
  kvValue: { ...typography.label, color: colors.ink, flexShrink: 1, textAlign: 'right' },
});
