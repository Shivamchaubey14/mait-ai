/**
 * Download SUGAM Format — the demand file SUGAM reads back, for a date window.
 *
 * One row per finalised AI event in the window (Approved / Rejected), eligible members first,
 * with carried-forward balances on top; the demand date on every row is the window's last day.
 * The workbook is built on the server and handed to the share sheet.
 */

import React, { useState } from 'react';
import { ScrollView } from 'react-native';
import { useStore } from 'react-redux';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import DateRangeSheet from '@/components/dateRange';
import { downloadAndShare, XLSX_MIME } from '@api/files';
import type { RootState } from '@/store';

import { adminStyles } from './common';
import { Button, Card, KeyValue, kitStyles, Note, todayIso } from './kit';

export default function AdminSugamDownloadScreen(): React.JSX.Element {
  const store = useStore<RootState>();
  const [from, setFrom] = useState<string | null>(null);
  const [to, setTo] = useState<string>(todayIso());
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const download = async () => {
    const token = store.getState().auth.accessToken;
    if (!token) {
      return;
    }
    if (from && from > to) {
      setProblem('The From date is after the To date. Widen the range.');
      return;
    }
    setProblem(null);
    setDone(null);
    setBusy(true);
    try {
      const query = new URLSearchParams({
        ...(from ? { date_from: from } : {}),
        date_to: to,
      }).toString();
      await downloadAndShare(`/reports/sugam/?${query}`, `sugam-${to}.xlsx`, XLSX_MIME, token);
      setDone('The SUGAM workbook is ready — choose where to save or send it.');
    } catch {
      setProblem('The SUGAM workbook could not be built. Try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView style={adminStyles.root} contentContainerStyle={kitStyles.body}>
      <AppText style={kitStyles.title}>Download SUGAM Format</AppText>
      <AppText style={kitStyles.lead}>
        The demand file the dairy's SUGAM software reads back: one row per finalised AI event in the
        window, in SUGAM's own column order.
      </AppText>
      {problem ? <Banner message={problem} /> : null}
      {done ? <Banner message={done} tone="info" /> : null}

      <Card title="Window" icon="calendar" tone="blue">
        <KeyValue label="From" value={from ?? 'The beginning'} />
        <KeyValue label="To (demand date)" value={to} />
        <Button label="Choose dates" icon="calendar" kind="soft" onPress={() => setPicking(true)} />
      </Card>

      <Note
        tone="blue"
        title="What goes in"
        body={
          'Completed events are Approved demands; cancelled ones are Rejected with their reason. ' +
          'Eligible members come first, then members below the milk bar and non-members (cash). ' +
          'Members carrying an unrecovered AI balance appear at the top as CARRY FORWARDED. ' +
          'A sex-sorted AI is written on product 0662 as Qty 5 × ₹100.'
        }
      />

      <Button
        label={busy ? 'Preparing…' : 'Download SUGAM'}
        icon="download"
        onPress={download}
        busy={busy}
        testID="sugam-download"
      />

      <DateRangeSheet
        visible={picking}
        from={from}
        to={to}
        onClose={() => setPicking(false)}
        onApply={(a, b) => {
          setFrom(a);
          setTo(b);
          setPicking(false);
        }}
        onClear={() => {
          setFrom(null);
          setTo(todayIso());
          setPicking(false);
        }}
      />
    </ScrollView>
  );
}
