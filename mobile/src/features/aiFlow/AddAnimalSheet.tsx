/**
 * Registering an animal, as a sheet over step 4 (C6).
 *
 * A sheet rather than a screen, because registering is not a step of the flow — it is a
 * detour taken from the list and handed straight back to it. The list stays visible behind,
 * so the Mait can see they have not lost their place, and the tab bar underneath is not
 * covered: nothing here has been committed yet.
 *
 * Four things are asked, in the order a Mait can answer them by looking at the animal: cow or
 * buffalo, her breed, her ear tag if she carries one, and a photograph. The photo is the point
 * of the whole sheet — most animals in this data have no tag, and "the black one" is not a
 * record. Next visit, the row shows her face.
 *
 * **So the photo is required.** She cannot be saved without one: an animal registered with no
 * face and no tag is the duplicate cow of tomorrow, registered again by a Mait who could not
 * tell she was already on the list.
 */

import React, { useEffect, useState } from 'react';
import { Animated, Image, Pressable, ScrollView, StyleSheet, View } from 'react-native';
import PhotoViewer from '@/components/PhotoViewer';
import AppText from '@/components/AppText';
import Ionicons from '@expo/vector-icons/Ionicons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useTranslation } from 'react-i18next';

import { useListBreedsQuery } from '@api/endpoints';
import type { AnimalTypeCode } from '@api/types';
import {
  colors,
  MIN_TOUCH_TARGET,
  radius,
  shadows,
  spacing,
  typography,
  yolk,
} from '@theme/tokens';

import { useSheetMotion } from '@/components/sheetMotion';

import FlowCamera from './FlowCamera';
import {
  Dropdown,
  FlowNotice,
  FlowScroll,
  LabelledField,
  Segmented,
  useRevealOnFocus,
} from './components';

const ANIMAL_TYPES: AnimalTypeCode[] = ['COW', 'BUFF'];

export interface AnimalDraftInput {
  animalType: AnimalTypeCode;
  breed: string | null;
  earTag: string;
  /** Where the camera wrote her portrait. Required: the sheet will not save without it. */
  photoUri: string | null;
}

interface Props {
  /**
   * Open or closed. Passed rather than rendered conditionally so the sheet can play its exit
   * before it leaves the tree — torn out on the closing tap, there is nothing left to animate.
   */
  visible: boolean;
  /** Whose animal this will be, named on the sheet so it cannot be registered to the wrong one. */
  owner: { name: string; code?: string };
  /** The species the list was filtered to when the Mait tapped Add — the likely answer. */
  initialType: AnimalTypeCode;
  saving: boolean;
  /** Per-field messages from the server, keyed as the API sends them. */
  fieldErrors: Record<string, string[]>;
  /**
   * The part of a refusal no field on this sheet can carry, in the server's own words.
   *
   * Drawn against the Save button rather than in the scroll, because that is where the Mait
   * is looking when they tap it — a message further up is a tap that appears to do nothing.
   */
  refusal: string | null;
  onSave: (draft: AnimalDraftInput) => void;
  onClose: () => void;
}

export default function AddAnimalSheet({
  visible,
  owner,
  initialType,
  saving,
  fieldErrors,
  refusal,
  onSave,
  onClose,
}: Props): React.JSX.Element {
  const { t, i18n } = useTranslation();
  const insets = useSafeAreaInsets();
  // The sheet has the same problem the flow's screens had — a Save button riding above the
  // keyboard with the field being typed into hidden behind it — and now the same answer.
  const { scroller, content, overlap: keyboard, api } = useRevealOnFocus();

  const [animalType, setAnimalType] = useState<AnimalTypeCode>(initialType);
  const [breed, setBreed] = useState<string | null>(null);
  const [earTag, setEarTag] = useState('');
  const [photoUri, setPhotoUri] = useState<string | null>(null);
  /** The taken photo shown full screen. */
  const [viewing, setViewing] = useState(false);
  // Her breed and her photo, both required; and nothing while a save is already on its way.
  const ready = !!breed && !!photoUri && !saving;
  const [camera, setCamera] = useState(false);

  const { mounted, translateY, backdropOpacity } = useSheetMotion(visible);

  /**
   * A fresh form each time it opens.
   *
   * The sheet no longer unmounts on close — it stays for its exit — so the state that used to
   * be cleared by remounting has to be cleared here. Without it the next animal opens carrying
   * the last one's breed and ear tag, which is how one cow's tag ends up on another.
   */
  useEffect(() => {
    if (visible) {
      setAnimalType(initialType);
      setBreed(null);
      setEarTag('');
      setPhotoUri(null);
      setCamera(false);
    }
  }, [visible, initialType]);

  const hindi = i18n.language.startsWith('hi');
  const { data: breeds = [] } = useListBreedsQuery(animalType);

  const chooseType = (next: AnimalTypeCode) => {
    setAnimalType(next);
    // The breeds differ per species, so a breed chosen for a cow means nothing once the
    // answer becomes buffalo.
    setBreed(null);
  };

  if (!mounted) {
    return <></>;
  }

  if (camera) {
    return (
      <FlowCamera
        instruction={t('aiFlow.frameTheAnimal')}
        permissionBody={t('aiFlow.animalPhotoBody')}
        testIDPrefix="animal-camera"
        onCaptured={uri => {
          setPhotoUri(uri);
          setCamera(false);
        }}
        onCancel={() => setCamera(false)}
      />
    );
  }

  return (
    <View style={styles.root}>
      {/* Dimmed, not hidden. The question the sheet belongs to stays legible behind it, and
          the tint fades in with the sheet rather than snapping on. */}
      <Animated.View style={[styles.scrim, { opacity: backdropOpacity }]}>
        <Pressable
          style={StyleSheet.absoluteFill}
          accessibilityRole="button"
          accessibilityLabel={t('common.close')}
          onPress={onClose}
          testID="add-animal-scrim"
        />
      </Animated.View>

      {/* The sheet's own padding never changes. It used to grow by the keyboard's height,
          which on Android is counted twice — `adjustResize` has already shrunk the window the
          sheet is measured against — so the whole thing was shoved up by two keyboards and
          the Save button ended up floating high above the keypad with the field being typed
          into nowhere in sight.

          The keyboard belongs to the scroll instead (see below): the sheet stays put, the
          form moves inside it, and what surfaces above the keypad is the field. */}
      <Animated.View
        style={[
          styles.sheet,
          { paddingBottom: spacing[5] + insets.bottom, transform: [{ translateY }] },
        ]}
        testID="add-animal-sheet"
      >
        <View style={styles.grabber} />

        <View style={styles.header}>
          <View style={styles.headerText}>
            <AppText style={styles.title}>{t('aiFlow.addAnimal')}</AppText>
            <AppText style={styles.forWhom} numberOfLines={1}>
              {owner.code
                ? t('aiFlow.forFarmerWithCode', { name: owner.name, code: owner.code })
                : t('aiFlow.forFarmer', { name: owner.name })}
            </AppText>
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={t('common.close')}
            onPress={onClose}
            style={({ pressed }) => [styles.close, pressed && styles.closePressed]}
            testID="add-animal-close"
          >
            <Ionicons name="close" size={20} color={colors.text} />
          </Pressable>
        </View>

        <ScrollView
          ref={scroller}
          innerViewRef={content}
          /* The keyboard, as scroll padding rather than as sheet padding. This is what lets a
             field near the bottom be brought clear of the keypad — without it the scroll runs
             out before the field arrives — and it leaves the sheet itself untouched. */
          contentContainerStyle={keyboard ? { paddingBottom: keyboard } : undefined}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          <FlowScroll.Provider value={api}>
            <AppText style={styles.label}>{t('aiFlow.animalTypeLabel')}</AppText>
            <Segmented
              options={ANIMAL_TYPES.map(code => ({
                value: code,
                label: t(`aiFlow.animalType.${code}`),
              }))}
              value={animalType}
              onChange={chooseType}
              testID="sheet-animal-type"
            />

            <Dropdown
              label={t('aiFlow.breed')}
              placeholder={t('aiFlow.chooseBreed')}
              value={breed}
              options={breeds.map(option => ({
                value: option.code,
                label: (hindi && option.name_hi) || option.name,
              }))}
              onChange={setBreed}
              testID="animal-breed"
            />

            <LabelledField
              label={t('aiFlow.earTagNumber')}
              optionalNote={t('aiFlow.optionalSuffix')}
              tone="primary"
              placeholder={t('aiFlow.earTagExample')}
              error={fieldErrors.ear_tag_no?.[0]}
              value={earTag}
              onChangeText={setEarTag}
              autoCapitalize="characters"
              autoCorrect={false}
              testID="animal-ear-tag"
            />

            {/* Dashed and unfilled while it is empty, like the add card that opened this
                sheet: a place for something, not the thing. */}
            <Pressable
              accessibilityRole="button"
              onPress={() => setCamera(true)}
              style={({ pressed }) => [
                styles.photo,
                !!photoUri && styles.photoTaken,
                pressed && styles.photoPressed,
              ]}
              testID="animal-photo"
            >
              {photoUri ? (
                // Tap the picture itself to see it full size; the rest of the row retakes it.
                <Pressable
                  accessibilityRole="imagebutton"
                  onPress={() => setViewing(true)}
                  testID="animal-photo-view"
                >
                  <Image source={{ uri: photoUri }} style={styles.thumb} resizeMode="cover" />
                </Pressable>
              ) : (
                <View style={styles.photoChip}>
                  <Ionicons name="camera" size={20} color={colors.surface} />
                </View>
              )}

              <View style={styles.photoText}>
                <AppText style={styles.photoTitle}>{t('aiFlow.animalPhotoTitle')}</AppText>
                <AppText style={styles.photoBody}>{t('aiFlow.animalPhotoBody')}</AppText>
              </View>

              <AppText style={styles.take}>
                {photoUri ? t('aiFlow.retake') : t('aiFlow.take')}
              </AppText>
            </Pressable>
            {/* Inside the scroll, with the refusal above it. A button pinned to the sheet's
                floor is a button that rides up on the keyboard, which is the one thing this
                sheet must not do — the Mait is looking at the box they are typing in, and a
                Save bar hovering over the keypad is both in the way and easy to hit by
                accident. It is the last thing in the form, so it is reached by finishing the
                form. */}
            {!!refusal && <FlowNotice tone="error" title={refusal} testID="animal-error" />}
            <PhotoViewer uri={viewing ? photoUri : null} onClose={() => setViewing(false)} />

            {/* Said beside the button it holds back, so a greyed Save is never a mystery. */}
            {!photoUri && (
              <AppText style={styles.photoRequired} testID="animal-photo-required">
                {t('aiFlow.animalPhotoRequired')}
              </AppText>
            )}

            <Pressable
              accessibilityRole="button"
              accessibilityState={{ disabled: !ready, busy: saving }}
              onPress={() => photoUri && onSave({ animalType, breed, earTag, photoUri })}
              disabled={!ready}
              style={({ pressed }) => [
                styles.save,
                ready ? styles.saveEnabled : styles.saveDisabled,
                pressed && ready && styles.savePressed,
              ]}
              testID="animal-save"
            >
              <AppText style={[styles.saveLabel, !ready && styles.saveLabelDisabled]}>
                {t('aiFlow.saveAnimal')}
              </AppText>
            </Pressable>
          </FlowScroll.Provider>
        </ScrollView>
      </Animated.View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { ...StyleSheet.absoluteFill, justifyContent: 'flex-end' },
  scrim: { ...StyleSheet.absoluteFill, backgroundColor: 'rgba(21,35,45,0.45)' },

  // Shrinks rather than overflows. With the keyboard up there is less room, and the sheet
  // giving way is what keeps the button and the field being typed into on screen — the
  // fields scroll inside it.
  sheet: {
    flexShrink: 1,
    backgroundColor: colors.surface,
    borderTopLeftRadius: radius.xl,
    borderTopRightRadius: radius.xl,
    paddingHorizontal: spacing[5],
    paddingTop: spacing[3],
    ...shadows.raised,
  },
  grabber: {
    alignSelf: 'center',
    width: 44,
    height: 4,
    borderRadius: radius.pill,
    backgroundColor: colors.border,
    marginBottom: spacing[4],
  },

  header: { flexDirection: 'row', alignItems: 'flex-start', gap: spacing[3] },
  headerText: { flex: 1 },
  title: { ...typography.h2, color: colors.ink },
  // Green, and carrying the code as well as the name: this sheet writes a record against one
  // farmer, and the code is what a Mait can check it against.
  forWhom: { ...typography.caption, color: colors.primaryDark, marginTop: 2 },
  close: {
    width: 32,
    height: 32,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.background,
  },
  closePressed: { backgroundColor: colors.disabledFill },

  label: {
    ...typography.label,
    color: colors.primaryDark,
    marginTop: spacing[4],
    marginBottom: spacing[2],
  },

  photo: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[3],
    minHeight: MIN_TOUCH_TARGET + spacing[3],
    borderWidth: 1.5,
    borderStyle: 'dashed',
    borderColor: colors.info,
    backgroundColor: colors.infoWash,
    borderRadius: radius.lg,
    padding: spacing[3],
  },
  // Once she has been photographed it is a record, not a space for one.
  photoTaken: {
    borderStyle: 'solid',
    borderColor: colors.primary,
    backgroundColor: colors.primaryWash,
  },
  photoPressed: { opacity: 0.85 },
  photoChip: {
    width: 40,
    height: 40,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.info,
  },
  thumb: { width: 44, height: 44, borderRadius: radius.sm },
  photoText: { flex: 1 },
  photoTitle: { ...typography.bodyStrong, color: colors.ink },
  photoBody: { ...typography.caption, color: colors.info, marginTop: 2 },
  photoRequired: {
    ...typography.caption,
    color: colors.error,
    textAlign: 'center',
    marginTop: spacing[3],
  },
  // Yolk 800: the action here is optional and must not read as the screen's primary green.
  take: { ...typography.bodyStrong, color: yolk[800] },

  save: {
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: 56,
    borderRadius: radius.lg,
    marginTop: spacing[4],
  },
  saveEnabled: { backgroundColor: colors.primary },
  saveDisabled: { backgroundColor: colors.disabledFill },
  savePressed: { backgroundColor: colors.primaryPressed },
  saveLabel: { ...typography.bodyStrong, fontSize: 16, color: colors.surface },
  saveLabelDisabled: { color: colors.textDisabled },
});
