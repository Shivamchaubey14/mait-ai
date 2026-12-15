/**
 * Step 3 of the AI capture flow — which member (SRS §6.3 step 2, C3).
 *
 * Reached only when step 1 said Member. The roster is this MPP's, searched by code, name or
 * mobile, because a Mait is told a name in the yard and reads a code off a passbook.
 *
 * A member whose record has no usable mobile number is shown but not selectable, with the
 * reason on the row. 1.5% of the real member data is in that state, and starting a flow for
 * one would strand the Mait at the payment step with the insemination already performed and
 * no way to close the event (docs/DATA_FINDINGS.md §2). Hiding those rows instead would be
 * worse: a Mait who cannot find a farmer they know is registered concludes the app is broken.
 * So the row stays, greyed, and one line under the list says what to do about it — the fix is
 * at the collection point, not on this screen.
 */

import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useListMembersQuery } from '@api/endpoints';
import type { Member, MPP } from '@api/types';

import {
  FlowNotice,
  FlowScreen,
  FlowSpacer,
  groupedMobile,
  initials,
  OptionCard,
  SearchField,
} from './components';
import type { SemenType } from './SemenTypeScreen';

interface Props {
  mpp: MPP;
  /** Step 2's answer. Sex-sorted reads eligibility against the ₹500 bar instead of ₹100. */
  semenType?: SemenType | null;
  onSelectMember: (member: Member) => void;
  onAddNonMember: () => void;
  onBack: () => void;
}

export default function SelectFarmerScreen({
  mpp,
  semenType,
  onSelectMember,
  onAddNonMember,
  onBack,
}: Props): React.JSX.Element {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<string | null>(null);

  const { data, isLoading, isError, isFetching, refetch } = useListMembersQuery({
    mppCode: mpp.mpp_code,
    search: search.length >= 2 ? search : undefined,
  });

  const members = data?.results ?? [];
  const chosen = members.find(member => member.member_code === selected) ?? null;
  const anyBlocked = members.some(member => !member.mobile_no);

  return (
    <FlowScreen
      step={3}
      title={t('aiFlow.whichMember')}
      subtitle={t('aiFlow.whichMemberSubtitle')}
      onBack={onBack}
      refresh={{ refreshing: isFetching && !isLoading, onRefresh: refetch }}
      // Pinned under the hero rather than scrolling with the list: the control that filters a
      // roster of hundreds has to stay reachable while the roster moves.
      stickyTop={
        <SearchField
          value={search}
          onChangeText={setSearch}
          placeholder={t('aiFlow.searchMemberHint')}
          autoCorrect={false}
          testID="member-search"
        />
      }
      cta={{
        label: t('common.continue'),
        onPress: () => chosen && onSelectMember(chosen),
        disabled: !chosen,
        testID: 'farmer-continue',
      }}
      // Not a second card in the list: it is a different kind of answer to the question the
      // screen is asking, and it leaves the flow rather than advancing it. A blue button rather
      // than a text link, so a Mait standing with a non-member can find the way to register her.
      link={{
        label: t('aiFlow.sheIsNotAMember'),
        onPress: onAddNonMember,
        testID: 'add-non-member',
        button: true,
      }}
    >
      {isError && <FlowNotice tone="error" title={t('errors.generic')} testID="member-error" />}
      {isLoading && <FlowNotice tone="info" title={t('common.loading')} />}

      {!isLoading && !isError && members.length === 0 && (
        <FlowNotice
          tone="info"
          title={search ? t('aiFlow.noMembersMatch') : t('aiFlow.noMembers')}
          testID="member-empty"
        />
      )}

      {members.map(member => {
        const unreachable = !member.mobile_no;
        // The eligibility gate is only meaningful once the dairy has uploaded procurement
        // (`gated`). Until then every member is eligible by default and we say nothing.
        const gated = member.procurement?.gated === true;
        // Only a genuine `false` flags her: `undefined` (older payload) or `true` (clears the
        // bar, or the gate is off) shows nothing, so the pill appears only on members finance
        // cannot yet recover the AI charge from. Informational — she stays selectable.
        // On a sex-sorted capture the verdict is the ₹500 one; an older server without the field
        // falls back to the conventional verdict rather than to nothing.
        const sexed = semenType === 'sexed';
        const verdict = sexed
          ? (member.procurement_eligible_sexed ?? member.procurement_eligible)
          : member.procurement_eligible;
        const ineligible = verdict === false;
        // A positive, reassuring pill when the gate is live and she clears it — so a Mait sees
        // "she is eligible" at a glance, not only the absence of a warning.
        const eligible = gated && verdict === true;
        // Her procurement figures are the dairy's private milk record and are deliberately not
        // shown to a Mait in the yard — only the eligibility verdict below, which is the one
        // thing the round turns on. The figures stay on the portal for the office.
        const base = member.mobile_no
          ? `${member.member_code} · ${groupedMobile(member.mobile_no)}`
          : member.member_code;
        return (
          <OptionCard
            key={member.member_code}
            swatchLabel={initials(member.member_name)}
            tone="info"
            round
            // Stretched like the two steps before it. It costs about one row per screenful on
            // a long roster, which is the trade — but a Mait picking the wrong Kavita is a
            // capture recorded against the wrong household, and the name and the code both
            // have room to be read here rather than skimmed.
            size="roomy"
            title={member.member_name}
            // Just her code and number: the procurement figures that used to ride a second line
            // here are the office's to see, not the Mait's.
            subtitle={base}
            blockedReason={unreachable ? t('aiFlow.memberNoMobile') : undefined}
            // The unreachable "Blocked" tag wins the one pill slot — she cannot be picked at all,
            // so that is the more urgent thing to say. Then a muted "Not eligible" tag, or a
            // green "Eligible" tag when the gate is live and she clears it.
            pill={
              unreachable
                ? t('aiFlow.blocked')
                : ineligible
                  ? t(sexed ? 'aiFlow.notEligibleSexed' : 'aiFlow.notEligible')
                  : eligible
                    ? t(sexed ? 'aiFlow.eligibleSexed' : 'aiFlow.eligible')
                    : undefined
            }
            pillTone={!unreachable && ineligible ? 'muted' : 'primary'}
            check
            selected={selected === member.member_code}
            onPress={() => setSelected(member.member_code)}
            testID={`member-${member.member_code}`}
          />
        );
      })}

      {anyBlocked && (
        <FlowNotice
          tone="info"
          body={t('aiFlow.memberNoMobileBody')}
          testID="member-blocked-note"
        />
      )}

      <FlowSpacer />
    </FlowScreen>
  );
}
