/**
 * AI verification — the fraud-monitoring desk, on the handset.
 *
 * The figures (evidence checked, flagged, waiting on review, duplicates, value at risk), the
 * queue filtered by risk band / reviewed / search / dates, and one capture's evidence opened in
 * full: the proof photo beside the animal's registration photo, the risk reasons, lighting and
 * detection, duplicate matches, the review history — and the verdict to record.
 */

import React, { useEffect, useState } from 'react';
import {
  BackHandler,
  Image,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  View,
} from 'react-native';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import PhotoViewer from '@/components/PhotoViewer';
import DateRangeSheet from '@/components/dateRange';
import { mediaUrl } from '@/config/env';
import {
  useAdminVerificationDetailQuery,
  useAdminVerificationListQuery,
  useAdminVerificationReviewMutation,
  useAdminVerificationSummaryQuery,
} from '@api/endpoints';
import type { VerificationRow } from '@api/types';
import { colors, radius, spacing, typography } from '@theme/tokens';

import { adminStyles, RecordHead, SearchBar, useDebounced } from './common';
import { Button, Card, Input, KeyValue, kitStyles, num, rupees, Tiles, when } from './kit';
import { FilterChip, Pill, type ToneName } from './AdminMaitsScreen';

const PAGE = 50;
const RISK_TONE: Record<string, ToneName> = {
  critical: 'red',
  high: 'red',
  medium: 'yolk',
  low: 'green',
};
const RISK_LABEL: Record<string, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
};
const DECISIONS = [
  { value: 'approved', label: 'Approve — evidence is genuine' },
  { value: 'rejected', label: 'Reject — evidence does not stand up' },
  { value: 'recapture', label: 'Request recapture' },
  { value: 'escalated', label: 'Escalate for investigation' },
  { value: 'inconclusive', label: 'Inconclusive' },
];
const DECISION_LABEL: Record<string, string> = Object.fromEntries(
  DECISIONS.map(d => [d.value, d.label.split(' — ')[0] ?? d.label]),
);

type Part = { detected?: boolean; confidence?: number | null } | undefined;
const partLabel = (p: Part) =>
  !p
    ? '—'
    : `${p.detected ? 'Detected' : 'Not seen'}${p.confidence != null ? ` (${Math.round(p.confidence * 100)}%)` : ''}`;

function Photo({
  url,
  label,
  onOpen,
}: {
  url?: string;
  label: string;
  onOpen: (uri: string) => void;
}) {
  const uri = url ? mediaUrl(url) : null;
  return (
    <View style={local.photoBox}>
      {uri ? (
        <Pressable onPress={() => onOpen(uri)}>
          <Image source={{ uri }} style={local.photo} resizeMode="cover" />
        </Pressable>
      ) : (
        <View style={[local.photo, local.photoEmpty]}>
          <AppText style={kitStyles.muted}>No photo</AppText>
        </View>
      )}
      <AppText style={kitStyles.muted}>{label}</AppText>
    </View>
  );
}

function Evidence({ eventId, onBack }: { eventId: number; onBack: () => void }) {
  const detail = useAdminVerificationDetailQuery(eventId);
  const [review, reviewState] = useAdminVerificationReviewMutation();
  const [decision, setDecision] = useState('');
  const [note, setNote] = useState('');
  const [viewing, setViewing] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const data = detail.data;
  useEffect(() => {
    if (data?.review?.decision) {
      setDecision(data.review.decision);
      setNote(data.review.note ?? '');
    }
  }, [data?.review?.decision, data?.review?.note]);

  const submit = async () => {
    setProblem(null);
    try {
      await review({ id: eventId, decision, note: note.trim() }).unwrap();
      setSaved(true);
    } catch (err) {
      const d = (err as { data?: { detail?: string } })?.data;
      setProblem(d?.detail ?? 'The verdict could not be saved.');
    }
  };

  const det = (data?.checks?.object_detection ?? null) as Record<string, unknown> | null;
  const event = data?.event;

  return (
    <View style={adminStyles.root}>
      <RecordHead title={`Evidence · AI #${eventId}`} onBack={onBack} testID="verif-back" />
      <ScrollView contentContainerStyle={kitStyles.body}>
        {detail.isError ? <Banner message="Could not load this evidence." /> : null}
        {!data ? (
          <AppText style={kitStyles.muted}>Loading…</AppText>
        ) : (
          <>
            <View style={kitStyles.row}>
              <Pill
                label={RISK_LABEL[data.risk_level] ?? data.risk_level}
                tone={RISK_TONE[data.risk_level] ?? 'blue'}
              />
              {data.risk_score != null ? (
                <AppText style={kitStyles.muted}>{`Score ${data.risk_score}`}</AppText>
              ) : null}
            </View>
            <AppText style={kitStyles.muted}>
              {`${event?.mait_name || '—'} · ${event?.mpp_name || event?.mpp_code || '—'} · ${when(event?.performed_at || event?.created_at)}`}
            </AppText>

            <View style={local.photos}>
              <Photo url={event?.proof_photo_url} label="AI proof photo" onOpen={setViewing} />
              <Photo
                url={event?.animal_photo_url}
                label="Animal at registration"
                onOpen={setViewing}
              />
            </View>

            <Card title="Capture" icon="document-text" tone="slate">
              <KeyValue label="Owner" value={event?.owner_name} />
              <KeyValue label="Straw" value={event?.straw_unique_no} />
              <KeyValue label="Photo source" value={event?.photo_source} />
              <KeyValue
                label="GPS"
                value={
                  event?.gps_lat
                    ? `${event.gps_lat}, ${event.gps_lng} (${event.gps_source})`
                    : `None (${event?.gps_source ?? '—'})`
                }
              />
            </Card>

            <Card title="Risk reasons" icon="warning" tone="yolk">
              {data.reasons?.length ? (
                data.reasons.map((r, i) => (
                  <AppText key={i} style={local.reason}>{`• ${r}`}</AppText>
                ))
              ) : (
                <AppText style={kitStyles.muted}>No risk reasons on file.</AppText>
              )}
            </Card>

            {det ? (
              <Card title="Lighting & detection" icon="eye" tone="blue">
                {det.status === 'not_run' ? (
                  <AppText style={kitStyles.muted}>
                    {`Object detection: ${String(det.note || 'not run in this build')}` +
                      (det.low_light === true ? ' · captured in low light (evening/night).' : '')}
                  </AppText>
                ) : (
                  <>
                    <KeyValue
                      label="Lighting"
                      value={`${det.low_light === true ? 'Low light' : 'Well lit'}${det.brightness != null ? ` (luma ${String(det.brightness)}/255)` : ''}`}
                    />
                    <KeyValue label="Person" value={partLabel(det.person as Part)} />
                    <KeyValue label="Animal" value={partLabel(det.animal as Part)} />
                    {det.quality === 'inconclusive_low_light' ? (
                      <AppText style={kitStyles.muted}>
                        {String(
                          det.note ||
                            'Low light (evening/night AI is routine) — content could not be confirmed; treated as inconclusive, not missing.',
                        )}
                      </AppText>
                    ) : null}
                  </>
                )}
                <AppText style={kitStyles.muted}>
                  AI gun & gloves: not detected in this build (no model).
                </AppText>
              </Card>
            ) : null}

            <Card
              title={`Duplicate matches (${data.duplicates?.length ?? 0})`}
              icon="copy"
              tone="red"
            >
              {data.duplicates?.length ? (
                data.duplicates.map(d => (
                  <View key={`${d.matched_event_id}-${d.kind}`} style={local.dup}>
                    {d.thumbnail_url ? (
                      <Pressable
                        onPress={() => setViewing(mediaUrl(d.photo_url || d.thumbnail_url) ?? null)}
                      >
                        <Image
                          source={{ uri: mediaUrl(d.thumbnail_url) ?? undefined }}
                          style={local.thumb}
                        />
                      </Pressable>
                    ) : null}
                    <View style={local.flex}>
                      <AppText
                        style={local.reason}
                      >{`AI #${d.matched_event_id} · ${d.kind}${d.distance != null ? ` (distance ${d.distance})` : ''}`}</AppText>
                      <AppText
                        style={kitStyles.muted}
                      >{`${d.mait_name || '—'} · ${when(d.performed_at)}`}</AppText>
                    </View>
                  </View>
                ))
              ) : (
                <AppText style={kitStyles.muted}>No other capture shares this photo.</AppText>
              )}
            </Card>

            <Card title="Review history" icon="time" tone="slate">
              {data.reviews?.length ? (
                data.reviews.map((r, i) => (
                  <View key={i} style={local.dup}>
                    <View style={local.flex}>
                      <AppText style={local.reason}>
                        {DECISION_LABEL[r.decision] ?? r.decision}
                      </AppText>
                      {r.note ? <AppText style={kitStyles.muted}>{r.note}</AppText> : null}
                      <AppText
                        style={kitStyles.muted}
                      >{`${r.actor || '—'} · ${when(r.created_at)}`}</AppText>
                    </View>
                  </View>
                ))
              ) : (
                <AppText style={kitStyles.muted}>Not reviewed yet.</AppText>
              )}
            </Card>

            <Card title="Record a verdict" icon="checkmark-circle" tone="green">
              {problem ? <Banner message={problem} /> : null}
              {saved ? <Banner message="Verdict saved." tone="info" /> : null}
              {DECISIONS.map(d => (
                <Pressable
                  key={d.value}
                  onPress={() => {
                    setDecision(d.value);
                    setSaved(false);
                  }}
                  style={[local.choice, decision === d.value && local.choiceOn]}
                  testID={`verif-decision-${d.value}`}
                >
                  <AppText style={local.reason}>{d.label}</AppText>
                </Pressable>
              ))}
              <Input
                label="Note"
                value={note}
                onChange={setNote}
                multiline
                placeholder="What you saw"
              />
              <Button
                label="Save verdict"
                icon="checkmark"
                onPress={submit}
                disabled={!decision}
                busy={reviewState.isLoading}
                testID="verif-save"
              />
            </Card>
          </>
        )}
      </ScrollView>
      <PhotoViewer uri={viewing} onClose={() => setViewing(null)} />
    </View>
  );
}

export default function AdminVerificationScreen(): React.JSX.Element {
  const [risk, setRisk] = useState('');
  const [reviewed, setReviewed] = useState<'' | 'true' | 'false'>('false');
  const [search, setSearch] = useState('');
  const [range, setRange] = useState<{ from: string; to: string } | null>(null);
  const [picking, setPicking] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const [open, setOpen] = useState<number | null>(null);
  const term = useDebounced(search);

  const summary = useAdminVerificationSummaryQuery();
  const list = useAdminVerificationListQuery({
    ...(risk ? { risk_level: risk } : { flagged: 'true' }),
    ...(reviewed ? { reviewed } : {}),
    ...(term ? { search: term } : {}),
    ...(range ? { from_date: range.from, to_date: range.to } : {}),
    limit,
    offset: 0,
  });

  useEffect(() => setLimit(PAGE), [risk, reviewed, term, range]);
  useEffect(() => {
    if (open === null) {
      return;
    }
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      setOpen(null);
      return true;
    });
    return () => sub.remove();
  }, [open]);

  if (open !== null) {
    return <Evidence eventId={open} onBack={() => setOpen(null)} />;
  }

  const s = summary.data;
  const exposure = Object.values(s?.exposure ?? {}).reduce<number>(
    (sum, v) => sum + Number(v || 0),
    0,
  );
  const rows: VerificationRow[] = list.data?.results ?? [];
  const total = list.data?.count ?? 0;

  return (
    <ScrollView
      style={adminStyles.root}
      contentContainerStyle={kitStyles.body}
      refreshControl={
        <RefreshControl
          refreshing={list.isFetching && !list.isLoading}
          onRefresh={() => {
            summary.refetch();
            list.refetch();
          }}
        />
      }
    >
      <AppText style={kitStyles.title}>AI verification</AppText>
      <AppText style={kitStyles.lead}>
        Every proof photo is checked for duplicates and risk. Review what was flagged and record a
        verdict.
      </AppText>

      <Tiles
        items={[
          { label: `Checked · ${num(s?.by_status?.pending)} processing`, value: num(s?.total) },
          { label: 'Flagged', value: num(s?.flagged), tone: 'red' },
          { label: 'Waiting on review', value: num(s?.pending_review), tone: 'yolk' },
          {
            label: `Duplicates · ${num(s?.exact_duplicate_events)} exact`,
            value: num(s?.duplicate_events),
            tone: 'red',
          },
          { label: 'Value at risk', value: rupees(exposure), tone: 'blue' },
        ]}
      />

      <AppText style={kitStyles.muted}>Risk</AppText>
      <View style={kitStyles.row}>
        <FilterChip
          label="All flagged"
          icon="flag"
          tone="slate"
          active={!risk}
          onPress={() => setRisk('')}
        />
        {['critical', 'high', 'medium', 'low'].map(r => (
          <FilterChip
            key={r}
            label={RISK_LABEL[r] ?? r}
            icon="warning"
            tone={RISK_TONE[r] ?? 'slate'}
            active={risk === r}
            onPress={() => setRisk(r)}
          />
        ))}
      </View>
      <AppText style={kitStyles.muted}>Review</AppText>
      <View style={kitStyles.row}>
        <FilterChip
          label="Not reviewed"
          icon="hourglass"
          tone="yolk"
          active={reviewed === 'false'}
          onPress={() => setReviewed('false')}
        />
        <FilterChip
          label="Reviewed"
          icon="checkmark"
          tone="green"
          active={reviewed === 'true'}
          onPress={() => setReviewed('true')}
        />
        <FilterChip
          label="Both"
          icon="apps"
          tone="slate"
          active={reviewed === ''}
          onPress={() => setReviewed('')}
        />
      </View>
      <SearchBar
        value={search}
        onChange={setSearch}
        placeholder="Search Mait, MPP or owner"
        testID="verif-search"
      />
      <View style={kitStyles.row}>
        <Button
          label={range ? `${range.from} → ${range.to}` : 'Any date'}
          icon="calendar"
          kind="soft"
          onPress={() => setPicking(true)}
        />
        {range ? <Button label="Clear dates" kind="plain" onPress={() => setRange(null)} /> : null}
      </View>

      {list.isError ? <Banner message="Could not load the queue." /> : null}
      <AppText style={kitStyles.muted}>{`${num(total)} in the queue`}</AppText>

      {rows.length === 0 && !list.isLoading ? (
        <AppText style={kitStyles.muted}>Nothing here — no evidence matches these filters.</AppText>
      ) : (
        rows.map(row => {
          const thumb = row.thumbnail_url ? mediaUrl(row.thumbnail_url) : null;
          return (
            <Pressable
              key={row.event_id}
              onPress={() => setOpen(row.event_id)}
              style={({ pressed }) => [local.row, pressed && local.pressed]}
              testID={`verif-${row.event_id}`}
            >
              {thumb ? (
                <Image source={{ uri: thumb }} style={local.thumb} />
              ) : (
                <View style={[local.thumb, local.photoEmpty]} />
              )}
              <View style={local.flex}>
                <View style={kitStyles.row}>
                  <Pill
                    label={RISK_LABEL[row.risk_level] ?? row.risk_level}
                    tone={RISK_TONE[row.risk_level] ?? 'blue'}
                  />
                  {row.reviewed ? (
                    <Pill
                      label={DECISION_LABEL[row.review_decision ?? ''] ?? 'Reviewed'}
                      tone="green"
                    />
                  ) : (
                    <Pill label="Review" tone="yolk" />
                  )}
                </View>
                <AppText
                  style={local.reason}
                >{`${row.mait_name || '—'} · ${row.mpp_name || row.mpp_code || '—'}`}</AppText>
                <AppText
                  style={kitStyles.muted}
                >{`${row.owner_name || '—'} · ${when(row.performed_at || row.created_at)}`}</AppText>
                {row.reasons?.[0] ? (
                  <AppText style={kitStyles.muted}>{row.reasons[0]}</AppText>
                ) : null}
                {row.duplicate_count ? (
                  <AppText
                    style={local.dupText}
                  >{`${row.duplicate_count} duplicate match(es)`}</AppText>
                ) : null}
              </View>
            </Pressable>
          );
        })
      )}

      {rows.length < total ? (
        <Button
          label="Load more"
          kind="plain"
          onPress={() => setLimit(limit + PAGE)}
          busy={list.isFetching}
        />
      ) : null}

      <DateRangeSheet
        visible={picking}
        from={range?.from ?? null}
        to={range?.to ?? null}
        onClose={() => setPicking(false)}
        onApply={(from, to) => {
          setRange({ from, to });
          setPicking(false);
        }}
        onClear={() => {
          setRange(null);
          setPicking(false);
        }}
      />
    </ScrollView>
  );
}

const local = StyleSheet.create({
  flex: { flex: 1, gap: 2 },
  row: {
    flexDirection: 'row',
    gap: spacing[3],
    padding: spacing[3],
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
  },
  pressed: { opacity: 0.85 },
  thumb: { width: 56, height: 56, borderRadius: radius.md, backgroundColor: colors.background },
  photos: { flexDirection: 'row', gap: spacing[2] },
  photoBox: { flex: 1, gap: 4 },
  photo: {
    width: '100%',
    aspectRatio: 3 / 4,
    borderRadius: radius.md,
    backgroundColor: colors.background,
  },
  photoEmpty: { alignItems: 'center', justifyContent: 'center' },
  reason: { ...typography.label, color: colors.ink },
  dupText: { ...typography.caption, color: colors.error },
  dup: {
    flexDirection: 'row',
    gap: spacing[2],
    alignItems: 'center',
    paddingVertical: spacing[2],
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  choice: {
    padding: spacing[3],
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
  },
  choiceOn: { borderColor: colors.primary, backgroundColor: colors.primaryWash },
});
