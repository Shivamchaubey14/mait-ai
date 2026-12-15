/**
 * Step 4 of the AI capture flow — which animal (SRS §6.3 step 3, C6).
 *
 * Two jobs on one screen, because in the yard they are one decision: pick an animal already
 * on record, or register the one standing in front of you. Splitting them across two screens
 * would make the Mait guess which they need before they have looked at the list.
 *
 * Cow or buffalo sits above the list as a segmented control, filtering it. Registering happens
 * in a sheet over the top (AddAnimalSheet) rather than by replacing the screen: it is a detour
 * from the list, handed straight back to it, and the question stays legible behind.
 *
 * Rows lead with her photograph where there is one. Most animals in this data carry no ear
 * tag, so a face is the difference between "the black one" and a record.
 */

import React, { useEffect, useMemo, useState } from 'react';
import { Image, Pressable, StyleSheet, View } from 'react-native';
import PhotoViewer from '@/components/PhotoViewer';
import { useTranslation } from 'react-i18next';

import { registerAnimal } from '@api/capture';
import { readQueue } from '@api/queue';
import { useListBreedsQuery } from '@api/endpoints';
import { splitRejection } from '@api/problem';
import type { Animal, AnimalTypeCode } from '@api/types';
import { mediaUrl } from '@/config/env';
import { radius } from '@theme/tokens';

import AddAnimalSheet, { AnimalDraftInput } from './AddAnimalSheet';
import { AddCard, FlowNotice, FlowScreen, OptionCard, Segmented } from './components';

interface Props {
  /** Who the animal belongs to. One of the two codes is always present. */
  owner: { name: string; memberCode?: string; nonMemberId?: number };
  /** Animals already registered to this farmer, from their detail record. */
  animals: Animal[];
  /**
   * The Mait's token, or null while the session is being restored.
   *
   * Passed in rather than read from the store, the way every other write in the flow gets it.
   * Null goes straight to the queue, which is correct — there is nobody to send as.
   */
  accessToken: string | null;
  onSelect: (animal: Animal) => void;
  onBack: () => void;
}

const ANIMAL_TYPES: AnimalTypeCode[] = ['COW', 'BUFF'];

/**
 * The keys the add-animal sheet draws under a box of its own.
 *
 * `member_code` and `non_member_id` are deliberately absent: the sheet never asks for the
 * owner, so a refusal about them has to be spoken rather than filed under a field.
 */
const OWNED_FIELDS = ['ear_tag_no', 'breed', 'animal_type'];

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * "14 Mar 2026" — with the year, unlike the timelines elsewhere in the app.
 *
 * A last insemination can be eighteen months back, and that is precisely the case the Mait is
 * reading the line to catch. "14 Mar" would look like this year.
 */
function longDate(iso: string): string | null {
  const d = new Date(iso);
  if (isNaN(d.getTime())) {
    return null;
  }
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

/**
 * Why she cannot be served today, in the Mait's words — or null when she can.
 *
 * The dairy's rule (`ai_events/rules.py`): one semen per animal, the next 21 days later if
 * she has not conceived. The server says so with every animal and refuses an AI that breaks
 * it; saying it here is what stops a straw being drawn for an AI that will then be refused.
 * `queued` is this phone's own knowledge: an AI on her waiting to send, which the server — and
 * so the copy in the pack — cannot know about yet.
 */
function servingBlock(
  animal: Animal,
  queued: boolean,
  t: (key: string, options?: Record<string, unknown>) => string,
): string | null {
  if (queued) {
    return t('aiFlow.blockQueued');
  }
  const from = animal.next_ai_on ? longDate(`${animal.next_ai_on}T00:00:00`) : null;
  switch (animal.next_ai_block) {
    case 'open':
      return t('aiFlow.blockOpen');
    case 'pregnant':
      return t('aiFlow.blockPregnant', { date: from ?? '' });
    case 'too_soon':
      return t('aiFlow.blockTooSoon', {
        last: animal.last_ai_at ? longDate(animal.last_ai_at) : '',
        date: from ?? '',
      });
    default:
      return null;
  }
}

export default function SelectAnimalScreen({
  owner,
  animals,
  accessToken,
  onSelect,
  onBack,
}: Props): React.JSX.Element {
  const { t, i18n } = useTranslation();

  // The list first, always — even when it is empty. It used to open straight into the form
  // for a farmer with nothing on record, which was wrong twice over: the Mait lost the "add"
  // card and the empty line that explains it, and an animal list still loading looks exactly
  // like an empty one, so a farmer with four cows was landing on a registration form.
  const [adding, setAdding] = useState(false);
  /** An animal's photo opened full screen from the list. */
  const [viewing, setViewing] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  // Opens on the species the farmer actually keeps, so a buffalo household does not land on
  // an empty Cow list and conclude their animals are missing.
  const [animalType, setAnimalType] = useState<AnimalTypeCode>(animals[0]?.animal_type ?? 'COW');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string[]>>({});
  /** Whatever the refusal said that the sheet has no box for. */
  const [refusal, setRefusal] = useState<string | null>(null);

  // Read only to put a name to the breed codes already on the farmer's animals; the sheet asks
  // for its own list when it opens.
  const { data: breeds = [] } = useListBreedsQuery(animalType);
  const [saving, setSaving] = useState(false);

  /**
   * Animals with an AI on this phone that has not reached the server yet — by row id, or by
   * the key of a cow registered here with no signal. The server cannot hold these back until
   * it has heard of them, so the phone does.
   */
  const [queued, setQueued] = useState<{ ids: Set<number>; refs: Set<string> }>({
    ids: new Set(),
    refs: new Set(),
  });
  useEffect(() => {
    let alive = true;
    readQueue().then(jobs => {
      if (!alive) {
        return;
      }
      const ids = new Set<number>();
      const refs = new Set<string>();
      jobs
        .filter(job => job.kind === 'createEvent')
        .forEach(job => {
          if (typeof job.payload.animal_id === 'number') {
            ids.add(job.payload.animal_id);
          }
          if (typeof job.payload.animal_client_uuid === 'string') {
            refs.add(job.payload.animal_client_uuid);
          }
        });
      setQueued({ ids, refs });
    });
    return () => {
      alive = false;
    };
  }, []);
  const isQueued = (animal: Animal) =>
    queued.ids.has(animal.id) || (!!animal.client_uuid && queued.refs.has(animal.client_uuid));

  const hindi = i18n.language.startsWith('hi');
  const breedName = useMemo(
    () => (code: string) => {
      const match = breeds.find(row => row.code === code);
      if (!match) {
        return code;
      }
      return (hindi && match.name_hi) || match.name;
    },
    [breeds, hindi],
  );

  /**
   * C1, C2, B1 — a handle for an animal with no photograph and no tag.
   *
   * Numbered across the farmer's whole record rather than the filtered list, so a cow keeps
   * the same handle whichever half of the toggle is showing.
   */
  const tokens = useMemo(() => {
    const counts: Partial<Record<AnimalTypeCode, number>> = {};
    const out: Record<number, string> = {};
    for (const animal of animals) {
      const next = (counts[animal.animal_type] ?? 0) + 1;
      counts[animal.animal_type] = next;
      out[animal.id] = `${t(`aiFlow.animalInitial.${animal.animal_type}`)}${next}`;
    }
    return out;
  }, [animals, t]);

  // Newest first: the animal a Mait has just registered is the one they are most likely to be
  // standing in front of, and at the foot of a long list it was the one they had to scroll for.
  const onRecord = animals
    .filter(animal => animal.animal_type === animalType)
    .sort(
      (a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0) || b.id - a.id,
    );

  const chooseType = (next: AnimalTypeCode) => {
    setAnimalType(next);
    // A cow chosen from the list is not in it once the answer becomes buffalo.
    setSelectedId(null);
  };

  const title = (animal: Animal) => {
    const type = t(`aiFlow.animalType.${animal.animal_type}`);
    return animal.ear_tag_no
      ? t('aiFlow.animalWithTag', { type, tag: animal.ear_tag_no })
      : t('aiFlow.noEarTag', { type });
  };

  /**
   * When she was last served, and what she is — the two things that tell one cow from another.
   *
   * Her breed can be blank on older records, and the line then carries the date alone rather
   * than a dangling separator.
   */
  const describe = (animal: Animal) => {
    const when = animal.last_ai_at ? longDate(animal.last_ai_at) : null;
    const breedLabel = animal.breed ? breedName(animal.breed) : null;
    if (when && breedLabel) {
      return t('aiFlow.lastAi', { date: when, breed: breedLabel });
    }
    if (when) {
      return t('aiFlow.lastAiOnly', { date: when });
    }
    return breedLabel
      ? t('aiFlow.neverServed', { breed: breedLabel })
      : t('aiFlow.neverServedOnly');
  };

  /**
   * Register her, then send her portrait.
   *
   * Two writes, and the photo is the one allowed to fail: the flow is standing on the new
   * animal by the time it is sent, and a Mait with a farmer waiting should not be sent back
   * to the start of the step because a village connection dropped a JPEG.
   *
   * Both go through `api/capture`, so a yard with no signal registers her all the same: she
   * comes back with a provisional id, the flow carries on, and the queue turns it into a real
   * one when the handset finds a tower. Her key is minted before any of that, which is what
   * stops a dropped response leaving the farmer with two identical cows.
   */
  const handleSave = async (draft: AnimalDraftInput) => {
    setFieldErrors({});
    setRefusal(null);
    setSaving(true);

    const outcome = await registerAnimal(
      {
        ...(owner.memberCode
          ? { member_code: owner.memberCode }
          : { non_member_id: owner.nonMemberId }),
        animal_type: draft.animalType,
        ...(draft.breed ? { breed: draft.breed } : {}),
        ...(draft.earTag.trim() ? { ear_tag_no: draft.earTag.trim() } : {}),
      },
      // Enough of an animal for the step to show her and the capture to name her. Everything
      // else on the shape is what the server fills in.
      {
        owner_type: owner.memberCode ? 'member' : 'non_member',
        member: null,
        non_member: owner.nonMemberId ?? null,
        owner_name: owner.name,
        animal_type: draft.animalType,
        animal_type_display: t(`aiFlow.animalType.${draft.animalType}`),
        breed: draft.breed ?? '',
        ear_tag_no: draft.earTag.trim() || null,
        photo_url: '',
        ai_event_count: 0,
        last_ai_at: null,
        created_at: new Date().toISOString(),
      },
      accessToken,
      draft.photoUri,
      owner.name,
    );
    setSaving(false);

    if (outcome.animal) {
      setAdding(false);
      onSelect(outcome.animal);
      return;
    }

    // The server is the authority on the ear tag being free and the breed being real; surface
    // its per-field message so the Mait knows which box to fix. Everything it names that this
    // sheet has no box for — an owner it will not accept, a farmer at another Mait's MPP — is
    // said against the button instead of being dropped. Nothing reaches here that a retry
    // would fix: no signal at all is queued rather than refused.
    const { fields, message } = splitRejection(
      { data: outcome.problemBody },
      OWNED_FIELDS,
      t('errors.generic'),
    );
    setFieldErrors(fields);
    setRefusal(message || outcome.problem || t('errors.generic'));
  };

  const picked = animals.find(animal => animal.id === selectedId) ?? null;
  // A blocked animal can never be the one carried forward, whatever was tapped before the
  // queue was read.
  const chosen = picked && !servingBlock(picked, isQueued(picked), t) ? picked : null;

  return (
    <View style={styles.root}>
      <FlowScreen
        step={4}
        title={t('aiFlow.whichAnimal')}
        subtitle={
          animals.length === 0
            ? t('aiFlow.nothingOnRecord', { name: owner.name })
            : t('aiFlow.onRecordCount', { name: owner.name, count: animals.length })
        }
        onBack={onBack}
        cta={{
          label: t('common.continue'),
          onPress: () => chosen && onSelect(chosen),
          disabled: !chosen,
          testID: 'animal-continue',
        }}
      >
        <Segmented
          options={ANIMAL_TYPES.map(code => ({
            value: code,
            label: t(`aiFlow.animalType.${code}`),
          }))}
          value={animalType}
          onChange={chooseType}
          testID="animal-type"
        />

        {/* Straight under the cow / buffalo switch and above the list, whatever is on record:
            registering the animal in front of the Mait is as likely as finding her, and it
            should not sit under a list that grows. Dashed — a place for an animal rather than
            another animal. */}
        <AddCard
          title={t('aiFlow.addAnimal')}
          subtitle={t('aiFlow.earTagOptionalHint')}
          onPress={() => setAdding(true)}
          testID="animal-add-card"
        />

        {onRecord.length === 0 && (
          <FlowNotice
            tone="info"
            title={t(`aiFlow.noneOfType.${animalType}`)}
            body={t('aiFlow.noneOfTypeBody')}
            testID="animal-none-of-type"
          />
        )}

        {onRecord.map(animal => {
          const block = servingBlock(animal, isQueued(animal), t);
          return (
            <OptionCard
              key={animal.id}
              swatchLabel={animal.photo_url ? undefined : tokens[animal.id]}
              iconNode={
                animal.photo_url ? (
                  // Tap the photo to see her full size before choosing her.
                  <Pressable
                    accessibilityRole="imagebutton"
                    onPress={() => setViewing(mediaUrl(animal.photo_url ?? '') ?? null)}
                    testID={`animal-photo-${animal.id}`}
                  >
                    <Image
                      source={{ uri: mediaUrl(animal.photo_url) }}
                      style={styles.portrait}
                      resizeMode="cover"
                      accessibilityIgnoresInvertColors
                    />
                  </Pressable>
                ) : undefined
              }
              title={title(animal)}
              subtitle={describe(animal)}
              // Shown, never hidden: a Mait who cannot find the cow in front of them concludes
              // the app lost her. Greyed with the reason, she is found and the reason is read.
              blockedReason={block ?? undefined}
              pill={block ? t('aiFlow.notToday') : undefined}
              pillTone="error"
              tone="accent"
              check
              selected={!block && selectedId === animal.id}
              onPress={() => setSelectedId(animal.id)}
              testID={`animal-${animal.id}`}
            />
          );
        })}

        {/* The rule itself, once, under the list — whenever it is holding an animal back. */}
        {onRecord.some(animal => servingBlock(animal, isQueued(animal), t)) && (
          <FlowNotice tone="accent" body={t('aiFlow.oneSemenRule')} testID="animal-rule" />
        )}
      </FlowScreen>

      {/* Always rendered, opened by the prop. Torn out of the tree on the closing tap it
          would have nothing left to animate, and the sheet would vanish rather than leave —
          it renders nothing of its own once the exit has played out. */}
      <AddAnimalSheet
        visible={adding}
        owner={{ name: owner.name, code: owner.memberCode }}
        initialType={animalType}
        saving={saving}
        fieldErrors={fieldErrors}
        refusal={refusal}
        onSave={handleSave}
        onClose={() => setAdding(false)}
      />
      <PhotoViewer uri={viewing} onClose={() => setViewing(null)} />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  // Fills the swatch the token would have used, so a list of photographed and unphotographed
  // animals still reads as one column.
  portrait: { width: 40, height: 40, borderRadius: radius.sm },
});
