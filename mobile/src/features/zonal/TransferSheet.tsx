/**
 * Transfer semen from one location to another — the zonal manager's answer to "Maits at this
 * centre are empty, that depot has straws to spare".
 *
 * Four questions, top to bottom: from which depot, which breed (with what that depot can spare),
 * to where (another depot in the zone, or straight to one of the zone's Maits), and how many.
 * The server is the authority on what is available; the counts here only keep the Mait from
 * asking for something the shelf plainly does not have.
 */

import React, { useMemo, useState } from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, TextInput, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import { useTranslation } from 'react-i18next';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import AppText from '@/components/AppText';
import { useTransferZonalStockMutation } from '@api/endpoints';
import { splitRejection } from '@api/problem';
import type { ZoneStock } from '@api/types';
import { useBreedName } from '@api/useBreedName';
import { colors, radius, spacing, typography } from '@theme/tokens';
import { inputFont } from '@/components/inputFont';

type Destination = 'store' | 'mait';

function Chip({
  label,
  selected,
  onPress,
  testID,
}: {
  label: string;
  selected: boolean;
  onPress: () => void;
  testID?: string;
}): React.JSX.Element {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ selected }}
      onPress={onPress}
      style={[styles.chip, selected && styles.chipOn]}
      testID={testID}
    >
      <AppText style={[styles.chipLabel, selected && styles.chipLabelOn]}>{label}</AppText>
    </Pressable>
  );
}

export default function TransferSheet({
  visible,
  stock,
  onClose,
  onDone,
}: {
  visible: boolean;
  stock: ZoneStock | undefined;
  onClose: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const insets = useSafeAreaInsets();
  const breedName = useBreedName();
  const [transfer, state] = useTransferZonalStockMutation();

  const [fromId, setFromId] = useState<number | null>(null);
  const [breed, setBreed] = useState<string | null>(null);
  const [destination, setDestination] = useState<Destination>('store');
  const [toStoreId, setToStoreId] = useState<number | null>(null);
  const [toMaitId, setToMaitId] = useState<number | null>(null);
  const [qty, setQty] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string | null>(null);

  const stores = useMemo(() => stock?.stores ?? [], [stock]);
  const from = stores.find(store => store.id === fromId) ?? null;
  const breeds = useMemo(
    () => Object.entries(from?.by_breed ?? {}).sort((a, b) => b[1] - a[1]),
    [from],
  );
  const available = breed ? (from?.by_breed?.[breed] ?? 0) : 0;
  const count = parseInt(qty, 10) || 0;
  const destinationChosen = destination === 'store' ? toStoreId !== null : toMaitId !== null;
  const ready = !!from && !!breed && destinationChosen && count > 0 && count <= available;

  const reset = () => {
    setFromId(null);
    setBreed(null);
    setDestination('store');
    setToStoreId(null);
    setToMaitId(null);
    setQty('');
    setNote('');
    setError(null);
  };

  const close = () => {
    reset();
    onClose();
  };

  const submit = async () => {
    if (!ready || !from || !breed) {
      return;
    }
    setError(null);
    try {
      await transfer({
        from_store_id: from.id,
        ...(destination === 'store' ? { to_store_id: toStoreId ?? undefined } : {}),
        ...(destination === 'mait' ? { to_mait_id: toMaitId ?? undefined } : {}),
        breed,
        qty: count,
        note: note.trim() || undefined,
      }).unwrap();
      const target =
        destination === 'store'
          ? (stores.find(store => store.id === toStoreId)?.name ?? '')
          : (stock?.maits.find(mait => mait.mait_id === toMaitId)?.name ?? '');
      reset();
      onDone(t('zonal.transferDone', { count, breed: breedName(breed), to: target }));
    } catch (err) {
      setError(splitRejection(err, [], t('errors.generic')).message);
    }
  };

  return (
    <Modal visible={visible} animationType="slide" transparent onRequestClose={close}>
      <View style={styles.backdrop}>
        <View style={[styles.sheet, { paddingBottom: insets.bottom + spacing[4] }]}>
          <View style={styles.head}>
            <AppText style={styles.title}>{t('zonal.transferTitle')}</AppText>
            <Pressable onPress={close} hitSlop={10} testID="transfer-close">
              <Ionicons name="close" size={24} color={colors.textMuted} />
            </Pressable>
          </View>

          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.body}>
            <AppText style={styles.label}>{t('zonal.transferFrom')}</AppText>
            <View style={styles.chips}>
              {stores.map(store => (
                <Chip
                  key={store.id}
                  label={`${store.name} · ${store.straws_available}`}
                  selected={store.id === fromId}
                  onPress={() => {
                    setFromId(store.id);
                    setBreed(null);
                    if (toStoreId === store.id) {
                      setToStoreId(null);
                    }
                  }}
                  testID={`transfer-from-${store.id}`}
                />
              ))}
            </View>
            {!stores.length && <AppText style={styles.hint}>{t('zonal.transferNoStores')}</AppText>}

            {from && (
              <>
                <AppText style={styles.label}>{t('zonal.transferBreed')}</AppText>
                <View style={styles.chips}>
                  {breeds.map(([code, n]) => (
                    <Chip
                      key={code}
                      label={`${breedName(code)} · ${n}`}
                      selected={code === breed}
                      onPress={() => setBreed(code)}
                      testID={`transfer-breed-${code}`}
                    />
                  ))}
                </View>
                {!breeds.length && (
                  <AppText style={styles.hint}>{t('zonal.transferNothingSpare')}</AppText>
                )}
              </>
            )}

            <AppText style={styles.label}>{t('zonal.transferTo')}</AppText>
            <View style={styles.chips}>
              <Chip
                label={t('zonal.transferToStore')}
                selected={destination === 'store'}
                onPress={() => setDestination('store')}
                testID="transfer-to-store"
              />
              <Chip
                label={t('zonal.transferToMait')}
                selected={destination === 'mait'}
                onPress={() => setDestination('mait')}
                testID="transfer-to-mait"
              />
            </View>
            <View style={styles.chips}>
              {destination === 'store'
                ? stores
                    .filter(store => store.id !== fromId)
                    .map(store => (
                      <Chip
                        key={store.id}
                        label={store.name}
                        selected={store.id === toStoreId}
                        onPress={() => setToStoreId(store.id)}
                        testID={`transfer-to-store-${store.id}`}
                      />
                    ))
                : (stock?.maits ?? []).map(mait => (
                    <Chip
                      key={mait.mait_id}
                      label={`${mait.name} · ${mait.total}`}
                      selected={mait.mait_id === toMaitId}
                      onPress={() => setToMaitId(mait.mait_id)}
                      testID={`transfer-to-mait-${mait.mait_id}`}
                    />
                  ))}
            </View>

            <AppText style={styles.label}>
              {breed ? t('zonal.transferQtyOf', { available }) : t('zonal.transferQty')}
            </AppText>
            <TextInput
              value={qty}
              onChangeText={text => setQty(text.replace(/\D/g, '').slice(0, 4))}
              keyboardType="number-pad"
              placeholder="0"
              placeholderTextColor={colors.textDisabled}
              style={[styles.input, inputFont()]}
              testID="transfer-qty"
            />
            {count > available && breed ? (
              <AppText style={styles.error}>{t('zonal.transferTooMany', { available })}</AppText>
            ) : null}

            <AppText style={styles.label}>{t('zonal.transferNote')}</AppText>
            <TextInput
              value={note}
              onChangeText={setNote}
              placeholder={t('zonal.transferNotePlaceholder')}
              placeholderTextColor={colors.textDisabled}
              style={[styles.input, inputFont()]}
              maxLength={200}
              testID="transfer-note"
            />

            {error ? <AppText style={styles.error}>{error}</AppText> : null}

            <Pressable
              accessibilityRole="button"
              accessibilityState={{ disabled: !ready || state.isLoading }}
              disabled={!ready || state.isLoading}
              onPress={submit}
              style={[styles.cta, (!ready || state.isLoading) && styles.ctaOff]}
              testID="transfer-submit"
            >
              <Ionicons name="swap-horizontal" size={18} color={colors.surface} />
              <AppText style={styles.ctaLabel}>
                {state.isLoading ? t('common.loading') : t('zonal.transferSubmit')}
              </AppText>
            </Pressable>
          </ScrollView>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.45)', justifyContent: 'flex-end' },
  sheet: {
    maxHeight: '90%',
    backgroundColor: colors.surface,
    borderTopLeftRadius: radius.xl,
    borderTopRightRadius: radius.xl,
    paddingTop: spacing[4],
  },
  head: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: spacing[4],
    marginBottom: spacing[2],
  },
  title: { ...typography.h2, color: colors.ink },
  body: { paddingHorizontal: spacing[4], paddingBottom: spacing[4], gap: spacing[2] },
  label: { ...typography.label, color: colors.textMuted, marginTop: spacing[3] },
  hint: { ...typography.caption, color: colors.textMuted },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing[2] },
  chip: {
    paddingVertical: spacing[2],
    paddingHorizontal: spacing[3],
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
  },
  chipOn: { backgroundColor: colors.primary, borderColor: colors.primary },
  chipLabel: { ...typography.label, color: colors.ink },
  chipLabelOn: { color: colors.surface },
  input: {
    ...typography.body,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: spacing[3],
    paddingVertical: spacing[2],
    color: colors.ink,
  },
  error: { ...typography.caption, color: colors.error },
  cta: {
    marginTop: spacing[4],
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing[2],
    backgroundColor: colors.primary,
    borderRadius: radius.md,
    paddingVertical: spacing[3],
  },
  ctaOff: { opacity: 0.5 },
  ctaLabel: { ...typography.bodyStrong, color: colors.surface },
});
