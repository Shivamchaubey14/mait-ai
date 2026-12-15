/**
 * SAP Sale Generator — the portal's page, on the handset.
 *
 * The SUGAM demand + the member (vendor) master become the SAP sales-order upload files
 * (Cattle Feed / Ghee / AI Service), zipped. The member master already uploaded on SAP upload is
 * reused unless a different one is chosen here; the material master is optional.
 */

import React, { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useStore } from 'react-redux';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import { useAdminSapMemberMasterQuery } from '@api/endpoints';
import { shareFile, uploadForFile, type PickedFile } from '@api/files';
import type { RootState } from '@/store';
import { colors, spacing, typography } from '@theme/tokens';

import { adminStyles } from './common';
import {
  Button,
  Card,
  Check,
  FileSlot,
  Input,
  kitStyles,
  Note,
  num,
  Tiles,
  todayIso,
  when,
} from './kit';

const ZIP_MIME = 'application/zip';

export default function AdminSapSaleScreen(): React.JSX.Element {
  const store = useStore<RootState>();
  const master = useAdminSapMemberMasterQuery();
  const [demand, setDemand] = useState<PickedFile[]>([]);
  const [member, setMember] = useState<PickedFile[]>([]);
  const [material, setMaterial] = useState<PickedFile[]>([]);
  const [orderDate, setOrderDate] = useState(todayIso());
  const [approvedOnly, setApprovedOnly] = useState(true);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [summary, setSummary] = useState<Record<string, unknown> | null>(null);
  const [file, setFile] = useState<{ uri: string; name: string } | null>(null);

  const onRecord = !!master.data?.available;
  const validDate = /^\d{4}-\d{2}-\d{2}$/.test(orderDate);
  const ready = demand.length > 0 && (member.length > 0 || onRecord) && validDate;

  const generate = async () => {
    const token = store.getState().auth.accessToken;
    if (!token || !ready) {
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const result = await uploadForFile(
        '/admin/sap-order/generate/',
        { order_date: orderDate, approved_only: approvedOnly ? '1' : '0' },
        [
          ...demand.map(f => ({ field: 'demand_files', file: f })),
          ...(member[0] ? [{ field: 'member_file', file: member[0] }] : []),
          ...(material[0] ? [{ field: 'material_file', file: material[0] }] : []),
        ],
        'X-Sap-Summary',
        'SAP_Orders.zip',
        token,
      );
      if (!result.ok) {
        setProblem(result.problem ?? 'The SAP files could not be generated.');
        return;
      }
      setSummary(result.summary ?? {});
      setFile(result.fileUri ? { uri: result.fileUri, name: result.fileName } : null);
    } catch {
      setProblem('Could not reach the server. Check the connection and try again.');
    } finally {
      setBusy(false);
    }
  };

  const s = (summary ?? {}) as Record<string, unknown>;
  const files = (s.files as { filename: string; rows: number }[]) ?? [];
  const unmapped = (s.unmapped_products as { name?: string; code?: string; count: number }[]) ?? [];
  const unknown = (s.unknown_members as { member_code: string; count: number }[]) ?? [];
  const needsLook = Number(s.unmapped_total || 0) + Number(s.unknown_total || 0);
  const notes: string[] = [];
  if (Number(s.unmapped_total)) {
    notes.push(
      `${s.unmapped_total} product(s) have no SAP mapping and were left out: ` +
        unmapped.map(p => `${p.name || p.code} (${p.count})`).join(', ') +
        '. Add them on SAP Mappings to include them.',
    );
  }
  if (Number(s.unknown_total)) {
    notes.push(
      `${s.unknown_total} member(s) were not in the master and were left out: ` +
        unknown.map(m => `${m.member_code} (${m.count})`).join(', ') +
        '.',
    );
  }
  if (Number(s.bad_qty)) {
    notes.push(`${s.bad_qty} line(s) skipped (no quantity).`);
  }

  return (
    <ScrollView style={adminStyles.root} contentContainerStyle={kitStyles.body}>
      <AppText style={kitStyles.title}>SAP Sale Generator</AppText>
      <AppText style={kitStyles.lead}>
        Turn a SUGAM demand into the SAP sales-order upload files — Cattle Feed, Ghee and AI Service
        — in one ZIP.
      </AppText>

      {problem ? <Banner message={problem} /> : null}

      <FileSlot
        title="SUGAM demand sheet"
        hint="One or more demand sheets (.xlsx)."
        files={demand}
        multiple
        onPick={setDemand}
        onClear={() => setDemand([])}
        testID="sap-demand"
      />
      <FileSlot
        title="Member master"
        optional={onRecord}
        hint={
          onRecord
            ? `On record from SAP upload: ${master.data?.file_name ?? 'member master'}` +
              (master.data?.uploaded_at ? ` (${when(master.data.uploaded_at)})` : '') +
              '. Choose a file only to use a different one.'
            : 'No member master on record — upload one here (.xlsx).'
        }
        files={member}
        onPick={setMember}
        onClear={() => setMember([])}
        testID="sap-member"
      />
      <FileSlot
        title="Material master"
        optional
        hint="Only if SAP's material list has changed (.xlsx)."
        files={material}
        onPick={setMaterial}
        onClear={() => setMaterial([])}
        testID="sap-material"
      />

      <Card>
        <Input
          label="Order date (YYYY-MM-DD)"
          value={orderDate}
          onChange={setOrderDate}
          placeholder="2026-12-12"
          testID="sap-order-date"
        />
        <Check label="Approved demand lines only" value={approvedOnly} onChange={setApprovedOnly} />
      </Card>

      <Button
        label={busy ? 'Generating…' : 'Generate SAP files'}
        icon="construct"
        onPress={generate}
        disabled={!ready}
        busy={busy}
        testID="sap-generate"
      />

      {summary ? (
        <>
          <Card
            title="SAP sales orders"
            icon="checkmark-done"
            tone="green"
            right={
              file ? (
                <Button
                  label="Share ZIP"
                  icon="share-social"
                  kind="dark"
                  onPress={() => shareFile(file.uri, ZIP_MIME, file.name)}
                  testID="sap-share"
                />
              ) : null
            }
          >
            <Tiles
              items={[
                { label: 'Rows written', value: num(s.written as number), tone: 'green' },
                { label: 'Files', value: num(files.length) },
                { label: 'Demand lines', value: num(s.total_lines as number) },
                { label: 'Skipped (not Approved)', value: num(s.skipped_status as number) },
                {
                  label: 'Needs a look',
                  value: num(needsLook),
                  tone: needsLook ? 'yolk' : 'slate',
                },
              ]}
            />
          </Card>
          {notes.length ? <Note title="Worth a look" body={notes.join(' ')} /> : null}
          <Card title="Files in the ZIP" icon="folder" tone="blue">
            {files.length === 0 ? (
              <AppText style={kitStyles.muted}>No files.</AppText>
            ) : (
              files.map(f => (
                <View key={f.filename} style={local.fileRow}>
                  <AppText style={local.fileName} numberOfLines={2}>
                    {f.filename}
                  </AppText>
                  <AppText style={kitStyles.muted}>{`${num(f.rows)} rows`}</AppText>
                </View>
              ))
            )}
          </Card>
        </>
      ) : null}
    </ScrollView>
  );
}

const local = StyleSheet.create({
  fileRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    gap: spacing[2],
    paddingVertical: spacing[2],
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  fileName: { ...typography.label, color: colors.ink, flex: 1 },
});
