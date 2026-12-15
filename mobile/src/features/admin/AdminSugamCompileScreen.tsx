/**
 * SUGAM Compiler — the portal's page, on the handset.
 *
 * Three uploads (the product rate master, the Sarthak procurement sheet, one or more SUGAM
 * demand sheets) are valued against each member's milk money. The result: the summary tiles,
 * the members over budget with what to remove, anything worth a look, and the compiled workbook
 * to share.
 */

import React, { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useStore } from 'react-redux';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import { shareFile, uploadForFile, XLSX_MIME, type PickedFile } from '@api/files';
import type { RootState } from '@/store';
import { colors, spacing, typography } from '@theme/tokens';

import { adminStyles } from './common';
import { Button, Card, Check, FileSlot, kitStyles, Note, num, rupees, Tiles } from './kit';
import { Pill } from './AdminMaitsScreen';

interface ActionRow {
  member_name?: string;
  member_code?: string;
  mpp_name?: string;
  vendor_code?: string;
  total_value?: number;
  available?: number;
  deficit?: number;
  settled?: number;
  reason?: string;
  remove?: { product: string; value: number }[];
}

export default function AdminSugamCompileScreen(): React.JSX.Element {
  const store = useStore<RootState>();
  const [rate, setRate] = useState<PickedFile[]>([]);
  const [money, setMoney] = useState<PickedFile[]>([]);
  const [demand, setDemand] = useState<PickedFile[]>([]);
  const [approvedOnly, setApprovedOnly] = useState(true);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [summary, setSummary] = useState<Record<string, unknown> | null>(null);
  const [file, setFile] = useState<{ uri: string; name: string } | null>(null);

  const ready = rate.length > 0 && money.length > 0 && demand.length > 0;

  const compile = async () => {
    const token = store.getState().auth.accessToken;
    if (!token || !ready) {
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const result = await uploadForFile(
        '/admin/sugam/compile/',
        { approved_only: approvedOnly ? '1' : '0' },
        [
          { field: 'rate_file', file: rate[0]! },
          { field: 'money_file', file: money[0]! },
          ...demand.map(f => ({ field: 'demand_files', file: f })),
        ],
        'X-Sugam-Summary',
        'SUGAM_Compiled.xlsx',
        token,
      );
      if (!result.ok) {
        setProblem(result.problem ?? 'The demand could not be compiled. Check the three files.');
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

  const s = (summary ?? {}) as Record<string, number | unknown[]>;
  const over = ((summary?.action_needed as ActionRow[]) ?? []) as ActionRow[];
  const unmatched =
    (summary?.unmatched_products as { name?: string; code?: string; count: number }[]) ?? [];
  const notes: string[] = [];
  if (Number(s.unmatched_total)) {
    notes.push(
      `${s.unmatched_total} product(s) had no rate and were not valued: ` +
        unmatched.map(p => `${p.name || p.code} (${p.count})`).join(', ') +
        '.',
    );
  }
  if (Number(s.skipped_status)) {
    notes.push(`${s.skipped_status} line(s) skipped (not Approved).`);
  }
  if (Number(s.bad_qty)) {
    notes.push(`${s.bad_qty} line(s) skipped (no quantity).`);
  }

  return (
    <ScrollView style={adminStyles.root} contentContainerStyle={kitStyles.body}>
      <AppText style={kitStyles.title}>SUGAM Compiler</AppText>
      <AppText style={kitStyles.lead}>
        Value each member's SUGAM demand against the rate master and the milk money the dairy can
        deduct, and see who is over budget — with what to remove — before the order goes out.
      </AppText>

      {problem ? <Banner message={problem} /> : null}

      <FileSlot
        title="Product rate master"
        hint="The price book — product name to final rate (.xlsx)."
        files={rate}
        onPick={setRate}
        onClear={() => setRate([])}
        testID="sugam-rate"
      />
      <FileSlot
        title="Procurement sheet (Sarthak)"
        hint="MemberWise procurement — each member's milk amount this cycle (.xlsx)."
        files={money}
        onPick={setMoney}
        onClear={() => setMoney([])}
        testID="sugam-money"
      />
      <FileSlot
        title="SUGAM demand sheet"
        hint="One or more demand sheets, one row per product per member (.xlsx)."
        files={demand}
        multiple
        onPick={setDemand}
        onClear={() => setDemand([])}
        testID="sugam-demand"
      />

      <Card>
        <Check
          label="Approved demand lines only"
          value={approvedOnly}
          onChange={setApprovedOnly}
          testID="sugam-approved-only"
        />
      </Card>

      <Button
        label={busy ? 'Compiling…' : 'Compile demand'}
        icon="calculator"
        onPress={compile}
        disabled={!ready}
        busy={busy}
        testID="sugam-compile"
      />

      {summary ? (
        <>
          <Card
            title="Compiled demand"
            icon="checkmark-done"
            tone="green"
            right={
              file ? (
                <Button
                  label="Share"
                  icon="share-social"
                  kind="dark"
                  onPress={() => shareFile(file.uri, XLSX_MIME, file.name)}
                  testID="sugam-share"
                />
              ) : null
            }
          >
            <Tiles
              items={[
                { label: 'Members', value: num(s.members as number) },
                { label: 'Within budget', value: num(s.within_budget as number), tone: 'green' },
                { label: 'Over budget', value: num(s.over_budget as number), tone: 'red' },
                { label: 'No milk on record', value: num(s.no_milk_on_record as number) },
                { label: 'Total deficit', value: rupees(s.total_deficit as number), tone: 'yolk' },
              ]}
            />
          </Card>

          {notes.length ? <Note title="Worth a look" body={notes.join(' ')} /> : null}

          <Card title={`Action needed (${over.length})`} icon="alert-circle" tone="red">
            {over.length === 0 ? (
              <AppText style={kitStyles.muted}>
                Every member's demand settles within their milk money.
              </AppText>
            ) : (
              over.map((a, index) => {
                const noMilk = /no milk/i.test(a.reason || '');
                return (
                  <View key={`${a.member_code}-${index}`} style={rowStyle}>
                    <View style={kitStyles.row}>
                      <AppText style={nameStyle}>{a.member_name || '—'}</AppText>
                      {a.reason ? (
                        <Pill
                          label={noMilk ? 'No milk' : 'Over budget'}
                          tone={noMilk ? 'red' : 'yolk'}
                        />
                      ) : null}
                    </View>
                    <AppText style={kitStyles.muted}>
                      {[a.member_code, a.mpp_name, a.vendor_code].filter(Boolean).join(' · ')}
                    </AppText>
                    <AppText style={kitStyles.muted}>
                      {`Demand ${rupees(a.total_value)} · Available ${rupees(a.available)} · Deficit ${rupees(a.deficit)} · Settles ${rupees(a.settled)}`}
                    </AppText>
                    {(a.remove ?? []).length ? (
                      <AppText style={removeStyle}>
                        {'Remove: ' +
                          (a.remove ?? []).map(r => `${r.product} (${rupees(r.value)})`).join(', ')}
                      </AppText>
                    ) : null}
                  </View>
                );
              })
            )}
          </Card>
        </>
      ) : null}
    </ScrollView>
  );
}

const local = StyleSheet.create({
  row: { paddingVertical: spacing[2], borderTopWidth: 1, borderTopColor: colors.border, gap: 2 },
  name: { ...typography.bodyStrong, color: colors.ink },
  remove: { ...typography.label, color: colors.error },
});
const rowStyle = local.row;
const nameStyle = local.name;
const removeStyle = local.remove;
