/**
 * Step 2 — conventional or sex-sorted semen.
 *
 * Asked straight after the member/non-member fork because the answer changes everything after
 * it: a sex-sorted insemination costs a member ₹500 against her milk (a conventional one ₹100),
 * so the member list's eligibility pill is read against a different bar, and the breed step
 * offers only straws of the chosen kind.
 *
 * The sex-sorted card says how many sexed straws the Mait is carrying and is blocked when the
 * flask has none — choosing it then would only dead-end at the breed step.
 */

import React, { useMemo, useState } from 'react';
import { StyleSheet } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { useTranslation } from 'react-i18next';

import AppText from '@/components/AppText';
import { useGetInventorySummaryQuery, useListBreedsQuery } from '@api/endpoints';
import { colors, spacing, typography } from '@theme/tokens';

import { FlowScreen, FlowSpacer, OptionCard } from './components';

export type SemenType = 'conventional' | 'sexed';

export default function SemenTypeScreen({
  initial = 'conventional',
  onBack,
  onContinue,
}: {
  initial?: SemenType;
  onBack: () => void;
  onContinue: (choice: SemenType) => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const [choice, setChoice] = useState<SemenType>(initial);
  const { data: breeds = [] } = useListBreedsQuery(undefined);
  const { data: stock, isLoading } = useGetInventorySummaryQuery();

  // Straws in the flask of each kind. A breed flagged sex-sorted on the portal is sexed semen.
  const { sexed, conventional } = useMemo(() => {
    const sexedCodes = new Set(breeds.filter(b => b.is_sex_sorted).map(b => b.code));
    let sx = 0;
    let cv = 0;
    Object.entries(stock?.by_breed ?? {}).forEach(([code, qty]) => {
      if (sexedCodes.has(code)) {
        sx += qty;
      } else {
        cv += qty;
      }
    });
    return { sexed: sx, conventional: cv };
  }, [breeds, stock]);

  const noSexed = !isLoading && sexed <= 0;

  return (
    <FlowScreen
      step={1}
      title={t('aiFlow.semenTypeTitle')}
      subtitle={t('aiFlow.semenTypeSubtitle')}
      onBack={onBack}
      cta={{
        label: t('common.continue'),
        onPress: () => onContinue(noSexed && choice === 'sexed' ? 'conventional' : choice),
        testID: 'semen-type-continue',
      }}
    >
      <OptionCard
        tone="info"
        size="roomy"
        title={t('aiFlow.semenConventional')}
        subtitle={t('aiFlow.semenConventionalSubtitle', { count: conventional })}
        iconNode={<MaterialCommunityIcons name="test-tube" size={24} color={colors.surface} />}
        selected={choice === 'conventional'}
        check
        onPress={() => setChoice('conventional')}
        testID="semen-conventional"
      />

      <OptionCard
        tone="accent"
        size="roomy"
        title={t('aiFlow.semenSexed')}
        subtitle={t('aiFlow.semenSexedSubtitle', { count: sexed })}
        pill={sexed > 0 ? t('aiFlow.semenInStock', { count: sexed }) : undefined}
        blockedReason={noSexed ? t('aiFlow.semenSexedNone') : undefined}
        iconNode={<MaterialCommunityIcons name="gender-female" size={24} color={colors.ink} />}
        selected={choice === 'sexed'}
        check
        onPress={() => setChoice('sexed')}
        testID="semen-sexed"
      />

      <AppText style={styles.note}>{t('aiFlow.semenTypeNote')}</AppText>

      <FlowSpacer />
    </FlowScreen>
  );
}

const styles = StyleSheet.create({
  note: {
    ...typography.caption,
    color: colors.textMuted,
    marginTop: spacing[4],
  },
});
