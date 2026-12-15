/**
 * Backup — the whole database as one ZIP, for a Super Admin only.
 *
 * Built on the server and handed to the share sheet, so it can be saved to Drive or a laptop.
 * It holds every member's personal data, so it is asked for, never just fetched.
 */

import React, { useState } from 'react';
import { Alert, ScrollView } from 'react-native';
import { useStore } from 'react-redux';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import { downloadAndShare } from '@api/files';
import type { RootState } from '@/store';

import { adminStyles } from './common';
import { Button, kitStyles, Note, todayIso } from './kit';

export default function AdminBackupScreen(): React.JSX.Element {
  const store = useStore<RootState>();
  const superAdmin = store.getState().auth.user?.role === 'super_admin';
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const run = async () => {
    const token = store.getState().auth.accessToken;
    if (!token) {
      return;
    }
    setBusy(true);
    setProblem(null);
    setDone(false);
    try {
      await downloadAndShare(
        '/admin/backup/',
        `maitai-backup-${todayIso()}.zip`,
        'application/zip',
        token,
      );
      setDone(true);
    } catch {
      setProblem('The backup could not be built. Nothing was downloaded — try again.');
    } finally {
      setBusy(false);
    }
  };

  const confirm = () =>
    Alert.alert(
      'Download a full backup?',
      'The file holds the whole database, including members’ personal data. Keep it somewhere safe.',
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Download', onPress: run },
      ],
    );

  return (
    <ScrollView style={adminStyles.root} contentContainerStyle={kitStyles.body}>
      <AppText style={kitStyles.title}>Backup</AppText>
      <AppText style={kitStyles.lead}>
        A copy of the whole database as one ZIP file — every table, as of now.
      </AppText>
      {!superAdmin ? <Banner message="Only a Super Admin can download a backup." /> : null}
      {problem ? <Banner message={problem} /> : null}
      {done ? <Banner message="Backup ready — choose where to save it." tone="info" /> : null}
      <Note
        tone="red"
        title="Personal data"
        body="The backup contains members' names, mobile numbers and bank details. Store it only where the dairy's data is allowed to go, and delete stray copies."
      />
      <Button
        label={busy ? 'Building backup…' : 'Download backup'}
        icon="cloud-download"
        onPress={confirm}
        disabled={!superAdmin}
        busy={busy}
        testID="backup-download"
      />
    </ScrollView>
  );
}
