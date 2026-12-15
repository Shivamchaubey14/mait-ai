/**
 * AI service requests — the CRM desk's requests, as the portal lists them.
 *
 * The backlog by status across the top (tap one to filter), search and the status / priority
 * filters, the list, and one request opened in full: the member, the Mait it went to, why it was
 * raised, who raised it, and how far it has got.
 */

import React, { useEffect, useState } from 'react';
import { BackHandler, Pressable, RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import { useAdminServiceRequestsQuery } from '@api/endpoints';
import type { AdminServiceRequest } from '@api/types';
import { colors, radius, spacing, typography } from '@theme/tokens';

import { adminStyles, RecordHead, SearchBar, useDebounced } from './common';
import { Button, Card, KeyValue, kitStyles, num, when } from './kit';
import { FilterChip, Pill, type ToneName } from './AdminMaitsScreen';

const LIMIT = 25;
const STATUS_TONE: Record<string, ToneName> = {
  pending: 'yolk',
  acknowledged: 'blue',
  in_progress: 'blue',
  completed: 'green',
  cancelled: 'red',
  expired: 'red',
};
const PRIORITY_TONE: Record<string, ToneName> = {
  urgent: 'red',
  high: 'yolk',
  normal: 'blue',
  low: 'slate',
};
const STATUSES = ['pending', 'acknowledged', 'in_progress', 'completed', 'cancelled', 'expired'];
const REASON_LABEL: Record<string, string> = {
  heat: 'Cattle in heat — AI service',
  repeat: 'Repeat breeding',
  follow_up: 'Follow-up visit',
  other: 'Other',
};
const SOURCE_LABEL: Record<string, string> = {
  crm_ticket: 'CRM ticket system',
  portal: 'Admin portal',
  other: 'Other',
};
const PRIORITIES = ['urgent', 'high', 'normal', 'low'];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).replace('_', ' ');

function Count({
  label,
  status,
  tone,
  active,
  onPress,
}: {
  label: string;
  status?: string;
  tone: ToneName;
  active: boolean;
  onPress: () => void;
}) {
  const query = useAdminServiceRequestsQuery({ limit: 1, ...(status ? { status } : {}) });
  return (
    <Pressable onPress={onPress} style={[local.count, active && local.countOn]}>
      <AppText style={local.countValue}>{query.data ? num(query.data.count) : '—'}</AppText>
      <Pill label={label} tone={tone} />
    </Pressable>
  );
}

function Detail({ request, onBack }: { request: AdminServiceRequest; onBack: () => void }) {
  const steps: [string, string | null | undefined][] = [
    ['Raised', request.created_at],
    ['Acknowledged', request.acknowledged_at],
    ['Completed', request.completed_at],
  ];
  return (
    <View style={adminStyles.root}>
      <RecordHead title={`Request #${request.id}`} onBack={onBack} testID="sr-back" />
      <ScrollView contentContainerStyle={kitStyles.body}>
        <View style={kitStyles.row}>
          <Pill
            label={request.status_display || cap(request.status)}
            tone={STATUS_TONE[request.status] ?? 'slate'}
          />
          <Pill
            label={cap(request.priority || '—')}
            tone={PRIORITY_TONE[request.priority] ?? 'slate'}
          />
        </View>
        {request.message ? (
          <Card title="Message from the desk" icon="chatbubble-ellipses" tone="yolk">
            <AppText style={local.body}>{request.message}</AppText>
          </Card>
        ) : null}
        <Card title="Member" icon="person" tone="green">
          <KeyValue label="Name" value={request.member_name} />
          <KeyValue label="Member code" value={request.member_code} />
          <KeyValue label="Mobile" value={request.member_mobile} />
          <KeyValue label="MPP" value={`${request.mpp_name || '—'} (${request.mpp_code || '—'})`} />
        </Card>
        <Card title="Sent to Mait" icon="medkit" tone="blue">
          {request.mait_name ? (
            <>
              <KeyValue label="Name" value={request.mait_name} />
              <KeyValue label="Sahayak code" value={request.mait_code} />
              <KeyValue label="Mobile" value={request.mait_mobile} />
            </>
          ) : (
            <AppText style={kitStyles.muted}>Unassigned — no Mait covers this MPP yet.</AppText>
          )}
        </Card>
        <Card title="Request" icon="clipboard" tone="slate">
          <KeyValue
            label="Reason"
            value={REASON_LABEL[request.reason ?? ''] || request.reason_display || request.reason}
          />
          <KeyValue label="Priority" value={cap(request.priority || '')} />
          <KeyValue label="Caller" value={request.caller_name} />
          <KeyValue label="Caller mobile" value={request.caller_mobile} />
        </Card>
        <Card title="Raised by" icon="person-circle" tone="slate">
          <KeyValue label="Agent" value={request.created_by_name} />
          <KeyValue label="Source" value={SOURCE_LABEL[request.source ?? ''] || request.source} />
          <KeyValue label="Ticket" value={request.external_ref} />
        </Card>
        <Card title="Progress" icon="time" tone="green">
          {steps.map(([label, at]) => (
            <View key={label} style={local.step}>
              <Ionicons
                name={at ? 'checkmark-circle' : 'ellipse-outline'}
                size={18}
                color={at ? colors.primary : colors.textDisabled}
              />
              <AppText style={local.stepLabel}>{label}</AppText>
              <AppText style={kitStyles.muted}>{at ? when(at) : 'Not yet'}</AppText>
            </View>
          ))}
        </Card>
      </ScrollView>
    </View>
  );
}

export default function AdminServiceRequestsScreen(): React.JSX.Element {
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [priority, setPriority] = useState('');
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<AdminServiceRequest | null>(null);
  const term = useDebounced(search);

  const list = useAdminServiceRequestsQuery({
    limit: LIMIT,
    offset,
    ...(term ? { search: term } : {}),
    ...(status ? { status } : {}),
    ...(priority ? { priority } : {}),
  });

  useEffect(() => setOffset(0), [term, status, priority]);
  useEffect(() => {
    if (!open) {
      return;
    }
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      setOpen(null);
      return true;
    });
    return () => sub.remove();
  }, [open]);

  if (open) {
    return <Detail request={open} onBack={() => setOpen(null)} />;
  }

  const rows = list.data?.results ?? [];
  const count = list.data?.count ?? 0;

  return (
    <ScrollView
      style={adminStyles.root}
      contentContainerStyle={kitStyles.body}
      refreshControl={
        <RefreshControl refreshing={list.isFetching && !list.isLoading} onRefresh={list.refetch} />
      }
    >
      <AppText style={kitStyles.title}>AI service requests</AppText>
      <AppText style={kitStyles.lead}>
        Requests the CRM desk raised for a member's insemination, and the Mait each one went to.
      </AppText>

      <View style={local.counts}>
        <Count label="All" tone="slate" active={!status} onPress={() => setStatus('')} />
        <Count
          label="Pending"
          status="pending"
          tone="yolk"
          active={status === 'pending'}
          onPress={() => setStatus('pending')}
        />
        <Count
          label="Acknowledged"
          status="acknowledged"
          tone="blue"
          active={status === 'acknowledged'}
          onPress={() => setStatus('acknowledged')}
        />
        <Count
          label="Completed"
          status="completed"
          tone="green"
          active={status === 'completed'}
          onPress={() => setStatus('completed')}
        />
      </View>

      <SearchBar
        value={search}
        onChange={setSearch}
        placeholder="Search member, MPP or Mait"
        testID="sr-search"
      />
      <AppText style={kitStyles.muted}>Status</AppText>
      <View style={kitStyles.row}>
        <FilterChip
          label="Any"
          icon="apps"
          tone="slate"
          active={!status}
          onPress={() => setStatus('')}
        />
        {STATUSES.map(s => (
          <FilterChip
            key={s}
            label={cap(s)}
            icon="flag"
            tone={STATUS_TONE[s] ?? 'slate'}
            active={status === s}
            onPress={() => setStatus(s)}
          />
        ))}
      </View>
      <AppText style={kitStyles.muted}>Priority</AppText>
      <View style={kitStyles.row}>
        <FilterChip
          label="Any"
          icon="apps"
          tone="slate"
          active={!priority}
          onPress={() => setPriority('')}
        />
        {PRIORITIES.map(p => (
          <FilterChip
            key={p}
            label={cap(p)}
            icon="alert"
            tone={PRIORITY_TONE[p] ?? 'slate'}
            active={priority === p}
            onPress={() => setPriority(p)}
          />
        ))}
      </View>

      {list.isError ? <Banner message="Could not load requests." /> : null}
      <AppText style={kitStyles.muted}>{`${num(count)} matching · showing ${rows.length}`}</AppText>

      {rows.length === 0 && !list.isLoading ? (
        <AppText style={kitStyles.muted}>No requests match these filters.</AppText>
      ) : (
        rows.map(r => (
          <Pressable
            key={r.id}
            onPress={() => setOpen(r)}
            style={({ pressed }) => [local.row, pressed && local.pressed]}
            testID={`sr-${r.id}`}
          >
            <View style={kitStyles.row}>
              <AppText style={local.id}>{`#${r.id}`}</AppText>
              <Pill
                label={r.status_display || cap(r.status)}
                tone={STATUS_TONE[r.status] ?? 'slate'}
              />
              <Pill label={cap(r.priority || '—')} tone={PRIORITY_TONE[r.priority] ?? 'slate'} />
            </View>
            <AppText style={local.name}>{`${r.member_name} · ${r.member_code}`}</AppText>
            <AppText style={kitStyles.muted}>{`${r.mpp_name} (${r.mpp_code})`}</AppText>
            <AppText style={kitStyles.muted}>
              {r.mait_name ? `Mait: ${r.mait_name}` : 'Unassigned'} · {when(r.created_at)}
            </AppText>
          </Pressable>
        ))
      )}

      {count > LIMIT ? (
        <View style={kitStyles.row}>
          <Button
            label="Previous"
            kind="plain"
            disabled={offset === 0}
            onPress={() => setOffset(Math.max(0, offset - LIMIT))}
          />
          <AppText
            style={kitStyles.muted}
          >{`${offset + 1}–${Math.min(offset + LIMIT, count)} of ${num(count)}`}</AppText>
          <Button
            label="Next"
            kind="plain"
            disabled={offset + LIMIT >= count}
            onPress={() => setOffset(offset + LIMIT)}
          />
        </View>
      ) : null}
    </ScrollView>
  );
}

const local = StyleSheet.create({
  counts: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing[2] },
  count: {
    flexBasis: '47%',
    flexGrow: 1,
    padding: spacing[3],
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
    gap: 4,
  },
  countOn: { borderColor: colors.primary, backgroundColor: colors.primaryWash },
  countValue: { ...typography.h2, color: colors.ink },
  row: {
    padding: spacing[3],
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
    gap: 4,
  },
  pressed: { opacity: 0.85 },
  id: { ...typography.label, color: colors.textMuted },
  name: { ...typography.bodyStrong, color: colors.ink },
  body: { ...typography.body, color: colors.ink },
  step: { flexDirection: 'row', alignItems: 'center', gap: spacing[2], paddingVertical: 4 },
  stepLabel: { ...typography.bodyStrong, color: colors.ink, flex: 1 },
});
