/**
 * MPPs & Maits, for a zonal manager — the portal's MPPs screen on a handset.
 *
 * The assign and search screens answer one code at a time. A zonal doctor running a zone needs
 * the whole round in one place: **every collection point in the zone, each with the Mait it is
 * mapped to**, and the two states that need a person — a point held by nobody, and a point held
 * by a Mait who has never been activated (so nothing can be recorded there while it looks fine).
 *
 * Two views, one screen; the navigator holds which point is open, so back closes the point
 * before the map:
 *
 * - **The map** — search, three filters carrying the zone's counts, and a card per point that
 *   wears whose it is in colour: green working, red blocked, yolk needing a Mait.
 * - **One point** — who holds it and their number (correctable: it is their sign-in), a way to
 *   hand it to another Mait or take it off this one, and its members with their numbers, each
 *   correctable with a reason, exactly as the office does it on the Members screen.
 *
 * The server owns the scope: anything outside the manager's zone is a 404 and never drawn.
 */

import React, { useEffect, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import AppText from '@/components/AppText';
import Ionicons from '@expo/vector-icons/Ionicons';
import { useTranslation } from 'react-i18next';

import {
  useAssignZonalMppMutation,
  useGetZonalMppQuery,
  useListZonalMaitsQuery,
  useListZonalMppsQuery,
  useSetZonalMaitMobileMutation,
  useSetZonalMemberMobileMutation,
  useUnassignZonalMppMutation,
} from '@api/endpoints';
import type {
  ZonalHolder,
  ZonalMait,
  ZonalMapFilter,
  ZonalMapPoint,
  ZonalMember,
} from '@api/types';
import { Banner, Button, EmptyState, ListRow, Loading, TextField } from '@/components';
import { ConfirmDialog } from '@/components/confirmDialog';
import PageHero from '@/components/hero';
import { colors, MIN_TOUCH_TARGET, radius, spacing, typography, yolk } from '@theme/tokens';

import { messageOf, rowStyles, Segmented, zonalStyles } from './parts';
import { useLive } from './live';

const PAGE = 30;

/** The value, once it has stopped changing for `ms`. */
function useDebounced(value: string, ms = 300): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** Ten digits starting 6–9, after a +91 or spaces are taken off — or null. */
export function cleanMobile(text: string): string | null {
  let digits = text.replace(/\D/g, '');
  if (digits.length === 12 && digits.startsWith('91')) {
    digits = digits.slice(2);
  }
  return /^[6-9]\d{9}$/.test(digits) ? digits : null;
}

type HolderTone = 'good' | 'bad' | 'warn';

function holderTone(mait: ZonalHolder | null): HolderTone {
  if (!mait) {
    return 'warn';
  }
  return mait.activated ? 'good' : 'bad';
}

// --------------------------------------------------------------------------------------
// The map
// --------------------------------------------------------------------------------------
function PointCard({
  point,
  onPress,
}: {
  point: ZonalMapPoint;
  onPress: () => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const tone = holderTone(point.mait);
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onPress}
      style={({ pressed }) => [styles.card, pressed && styles.pressed]}
      testID={`coverage-point-${point.mpp_code}`}
    >
      <View style={styles.cardHead}>
        <View style={[styles.chip, styles[`chip_${tone}`]]}>
          <Ionicons name="location" size={16} color={colors.surface} />
        </View>
        <View style={styles.flex}>
          <AppText style={styles.cardTitle} numberOfLines={1}>
            {point.mpp_name}
          </AppText>
          <AppText style={styles.cardMeta} numberOfLines={1}>
            {[
              t('zonal.trCode', { code: point.mpp_code }),
              point.member_count != null
                ? t('zonal.coverageMembers', { count: point.member_count })
                : null,
            ]
              .filter(Boolean)
              .join(' · ')}
          </AppText>
        </View>
        <Ionicons name="chevron-forward" size={18} color={colors.textMuted} />
      </View>
      <View
        style={[styles.holder, styles[`holder_${tone}`]]}
        testID={`coverage-holder-${point.mpp_code}`}
      >
        <Ionicons
          name={point.mait ? 'person' : 'alert-circle'}
          size={13}
          color={tone === 'good' ? colors.primaryDark : tone === 'bad' ? colors.error : yolk[800]}
        />
        <AppText style={styles.holderName} numberOfLines={1}>
          {point.mait ? point.mait.name : t('zonal.coverageNoMait')}
        </AppText>
        <AppText style={styles.holderCode} numberOfLines={1}>
          {point.mait
            ? point.mait.activated
              ? point.mait.sahayak_vendor_code
              : t('zonal.coverageBlocked')
            : t('zonal.coverageNeedsMait')}
        </AppText>
      </View>
    </Pressable>
  );
}

function MapView({ onOpen }: { onOpen: (code: string) => void }): React.JSX.Element {
  const { t } = useTranslation();
  const [term, setTerm] = useState('');
  const [filter, setFilter] = useState<ZonalMapFilter>('all');
  const [limit, setLimit] = useState(PAGE);
  const q = useDebounced(term.trim());

  // A new question starts from the first page again.
  useEffect(() => setLimit(PAGE), [q, filter]);

  const page = useListZonalMppsQuery({ q, filter, limit }, useLive());
  const rows = page.data?.results ?? [];
  const summary = page.data?.summary;
  const more = (page.data?.count ?? 0) > rows.length;

  return (
    <ScrollView
      contentContainerStyle={zonalStyles.body}
      keyboardShouldPersistTaps="handled"
      refreshControl={
        <RefreshControl refreshing={page.isFetching && !!page.data} onRefresh={page.refetch} />
      }
    >
      <TextField
        label={t('zonal.coverageSearchLabel')}
        placeholder={t('zonal.coverageSearchPlaceholder')}
        value={term}
        onChangeText={setTerm}
        autoCorrect={false}
        testID="coverage-search"
      />
      <Segmented<ZonalMapFilter>
        value={filter}
        onChange={setFilter}
        testID="coverage-filter"
        options={[
          { key: 'all', label: t('zonal.coverageAll', { count: summary?.total ?? 0 }) },
          {
            key: 'unassigned',
            label: t('zonal.coverageUnassigned', { count: summary?.unassigned ?? 0 }),
          },
          {
            key: 'blocked',
            label: t('zonal.coverageBlockedTab', { count: summary?.blocked ?? 0 }),
          },
        ]}
      />

      {page.isLoading ? (
        <Loading />
      ) : page.isError ? (
        <Banner tone="error" message={messageOf(page.error, t('zonal.coverageLoadFailed'))} />
      ) : rows.length === 0 ? (
        <EmptyState
          message={q ? t('zonal.searchNoResults', { query: q }) : t('zonal.coverageNoMpps')}
        />
      ) : (
        <>
          <AppText style={rowStyles.section}>
            {t('zonal.coverageShowing', { shown: rows.length, count: page.data?.count ?? 0 })}
          </AppText>
          {rows.map(point => (
            <PointCard key={point.mpp_code} point={point} onPress={() => onOpen(point.mpp_code)} />
          ))}
          {more && (
            <Button
              label={t('zonal.coverageMore')}
              variant="ghost"
              loading={page.isFetching}
              onPress={() => setLimit(current => current + PAGE)}
              testID="coverage-more"
            />
          )}
        </>
      )}
    </ScrollView>
  );
}

// --------------------------------------------------------------------------------------
// One point
// --------------------------------------------------------------------------------------

/** A number, its edit box, and a save — shared by the Mait card and each member row. */
function NumberEditor({
  current,
  needsReason,
  onSave,
  onCancel,
  testID,
}: {
  current: string;
  needsReason: boolean;
  onSave: (mobile: string, reason: string) => Promise<string | null>;
  onCancel: () => void;
  testID: string;
}): React.JSX.Element {
  const { t } = useTranslation();
  const [mobile, setMobile] = useState(current);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const save = async () => {
    const digits = cleanMobile(mobile);
    if (!digits) {
      setError(t('zonal.coverageBadNumber'));
      return;
    }
    if (digits === current) {
      setError(t('zonal.coverageSameNumber'));
      return;
    }
    if (needsReason && reason.trim().length < 4) {
      setReasonError(t('zonal.coverageReasonNeeded'));
      return;
    }
    setSaving(true);
    const problem = await onSave(digits, reason.trim());
    setSaving(false);
    if (problem) {
      setError(problem);
    }
  };

  return (
    <View style={styles.editor} testID={testID}>
      <TextField
        label={t('zonal.coverageNewNumber')}
        value={mobile}
        onChangeText={text => {
          setMobile(text);
          setError(null);
        }}
        keyboardType="phone-pad"
        maxLength={16}
        error={error}
        testID={`${testID}-input`}
      />
      {needsReason && (
        <TextField
          label={t('zonal.coverageReason')}
          placeholder={t('zonal.coverageReasonPlaceholder')}
          value={reason}
          onChangeText={text => {
            setReason(text);
            setReasonError(null);
          }}
          error={reasonError}
          maxLength={255}
          testID={`${testID}-reason`}
        />
      )}
      <View style={styles.editorActions}>
        <View style={styles.flex}>
          <Button
            label={t('common.cancel')}
            variant="ghost"
            onPress={onCancel}
            testID={`${testID}-cancel`}
          />
        </View>
        <View style={styles.flex}>
          <Button
            label={t('zonal.coverageSaveNumber')}
            onPress={save}
            loading={saving}
            testID={`${testID}-save`}
          />
        </View>
      </View>
    </View>
  );
}

function MemberRow({
  member,
  editing,
  onEdit,
  onDone,
  onSaved,
}: {
  member: ZonalMember;
  editing: boolean;
  onEdit: () => void;
  onDone: () => void;
  onSaved: (text: string) => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const [save] = useSetZonalMemberMobileMutation();
  return (
    <View style={styles.member} testID={`coverage-member-${member.member_code}`}>
      <View style={styles.cardHead}>
        <View style={styles.flex}>
          <AppText style={styles.memberName} numberOfLines={1}>
            {member.member_name}
          </AppText>
          <AppText style={styles.cardMeta} numberOfLines={1}>
            {[member.member_code, member.father_husband_name].filter(Boolean).join(' · ')}
          </AppText>
        </View>
        {!editing && (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={t('zonal.coverageChangeNumberFor', { name: member.member_name })}
            onPress={onEdit}
            style={({ pressed }) => [styles.numberPill, pressed && styles.pressed]}
            testID={`coverage-member-edit-${member.member_code}`}
          >
            <Ionicons name="call" size={13} color={colors.primaryDark} />
            <AppText style={styles.numberText}>
              {member.mobile_no || t('zonal.coverageNoNumber')}
            </AppText>
            <Ionicons name="create-outline" size={14} color={colors.primaryDark} />
          </Pressable>
        )}
      </View>
      {editing && (
        <NumberEditor
          current={member.mobile_no}
          needsReason
          onCancel={onDone}
          testID={`coverage-member-editor-${member.member_code}`}
          onSave={async (mobile, reason) => {
            try {
              const result = await save({
                memberCode: member.member_code,
                mobileNo: mobile,
                expectedMobile: member.mobile_no,
                reason,
              }).unwrap();
              const shared = result.shared_with.map(other => other.member_name).join(', ');
              onSaved(
                [
                  t('zonal.coverageMemberSaved', { name: member.member_name, mobile }),
                  shared ? t('zonal.coverageShared', { names: shared }) : null,
                ]
                  .filter(Boolean)
                  .join(' '),
              );
              onDone();
              return null;
            } catch (error) {
              return messageOf(error, t('zonal.coverageSaveFailed'));
            }
          }}
        />
      )}
    </View>
  );
}

function PointView({ code }: { code: string }): React.JSX.Element {
  const { t } = useTranslation();
  const [memberTerm, setMemberTerm] = useState('');
  const memberQ = useDebounced(memberTerm.trim());
  const detail = useGetZonalMppQuery({ code, q: memberQ || undefined }, useLive());

  const [editingMait, setEditingMait] = useState(false);
  const [editingMember, setEditingMember] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [maitTerm, setMaitTerm] = useState('');
  const [target, setTarget] = useState<ZonalMait | null>(null);
  const [confirmUnassign, setConfirmUnassign] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'info' | 'error' | 'warning'; text: string } | null>(
    null,
  );

  const maits = useListZonalMaitsQuery({ search: maitTerm.trim() }, { skip: !picking });
  const [assign] = useAssignZonalMppMutation();
  const [unassign] = useUnassignZonalMppMutation();
  const [setMaitMobile] = useSetZonalMaitMobileMutation();

  if (detail.isLoading) {
    return <Loading />;
  }
  if (detail.isError || !detail.data) {
    return (
      <View style={zonalStyles.body}>
        <Banner tone="error" message={messageOf(detail.error, t('zonal.coverageLoadFailed'))} />
      </View>
    );
  }

  const point = detail.data.mpp;
  const mait = point.mait;
  const tone = holderTone(mait);
  const members = detail.data.members;

  const doAssign = async () => {
    if (!target) {
      return;
    }
    const chosen = target;
    setTarget(null);
    try {
      const result = await assign({
        sahayakVendorCode: chosen.sahayak_vendor_code,
        mppCode: point.mpp_code,
      }).unwrap();
      setPicking(false);
      setMaitTerm('');
      setNotice({
        tone: result.already_assigned ? 'warning' : 'info',
        text: result.already_assigned
          ? t('zonal.assignAlready', { name: result.mait.name, mpp: point.mpp_code })
          : [
              t('zonal.assignDone', { name: result.mait.name, mpp: point.mpp_code }),
              result.moved_from
                ? t('zonal.assignMovedFrom', { name: result.moved_from.name })
                : null,
            ]
              .filter(Boolean)
              .join(' '),
      });
    } catch (error) {
      setNotice({ tone: 'error', text: messageOf(error, t('zonal.assignFailed')) });
    }
  };

  const doUnassign = async () => {
    setConfirmUnassign(false);
    try {
      const result = await unassign(point.mpp_code).unwrap();
      setNotice({
        tone: 'info',
        text: result.moved_from
          ? t('zonal.coverageUnassignedDone', { name: result.moved_from.name, mpp: point.mpp_code })
          : t('zonal.coverageAlreadyFree', { mpp: point.mpp_code }),
      });
    } catch (error) {
      setNotice({ tone: 'error', text: messageOf(error, t('zonal.coverageSaveFailed')) });
    }
  };

  return (
    <ScrollView
      contentContainerStyle={zonalStyles.body}
      keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={detail.isFetching} onRefresh={detail.refetch} />}
    >
      {notice && <Banner tone={notice.tone} message={notice.text} testID="coverage-notice" />}

      {/* The point itself. */}
      <View style={styles.card} testID="coverage-point-detail">
        <View style={styles.cardHead}>
          <View style={[styles.chip, styles[`chip_${tone}`]]}>
            <Ionicons name="location" size={16} color={colors.surface} />
          </View>
          <View style={styles.flex}>
            <AppText style={styles.cardTitle}>{point.mpp_name}</AppText>
            <AppText style={styles.cardMeta}>
              {[t('zonal.trCode', { code: point.mpp_code }), point.plant_name]
                .filter(Boolean)
                .join(' · ')}
            </AppText>
          </View>
        </View>
        {!!point.sahayak_name && (
          <AppText style={styles.cardMeta}>
            {t('zonal.coverageSahayak', { name: point.sahayak_name })}
          </AppText>
        )}
      </View>

      {/* Who holds it. */}
      <AppText style={rowStyles.section}>{t('zonal.coverageMaitSection')}</AppText>
      <View style={[styles.card, styles[`maitCard_${tone}`]]} testID="coverage-mait-card">
        {mait ? (
          <>
            <View style={styles.cardHead}>
              <View style={[styles.chip, styles[`chip_${tone}`]]}>
                <Ionicons name="person" size={16} color={colors.surface} />
              </View>
              <View style={styles.flex}>
                <AppText style={styles.cardTitle} numberOfLines={1}>
                  {mait.name}
                </AppText>
                <AppText style={styles.cardMeta} numberOfLines={1}>
                  {mait.sahayak_vendor_code}
                  {mait.activated ? '' : ` · ${t('zonal.coverageBlocked')}`}
                </AppText>
              </View>
            </View>
            {editingMait ? (
              <NumberEditor
                current={mait.mobile_no}
                needsReason={false}
                onCancel={() => setEditingMait(false)}
                testID="coverage-mait-editor"
                onSave={async mobile => {
                  try {
                    await setMaitMobile({
                      vendorCode: mait.sahayak_vendor_code,
                      mobileNo: mobile,
                      expectedMobile: mait.mobile_no,
                    }).unwrap();
                    setEditingMait(false);
                    setNotice({
                      tone: 'info',
                      text: t('zonal.coverageMaitSaved', { name: mait.name, mobile }),
                    });
                    return null;
                  } catch (error) {
                    return messageOf(error, t('zonal.coverageSaveFailed'));
                  }
                }}
              />
            ) : (
              <Pressable
                accessibilityRole="button"
                onPress={() => setEditingMait(true)}
                style={({ pressed }) => [styles.numberRow, pressed && styles.pressed]}
                testID="coverage-mait-edit"
              >
                <Ionicons name="call" size={16} color={colors.primaryDark} />
                <View style={styles.flex}>
                  <AppText style={styles.numberLabel}>{t('zonal.coverageMaitNumber')}</AppText>
                  <AppText style={styles.numberValue}>
                    {mait.mobile_no || t('zonal.coverageNoNumber')}
                  </AppText>
                </View>
                <AppText style={styles.numberAction}>{t('zonal.coverageChangeNumber')}</AppText>
              </Pressable>
            )}
          </>
        ) : (
          <View style={styles.cardHead}>
            <Ionicons name="alert-circle" size={20} color={yolk[800]} />
            <AppText style={[styles.flex, styles.warnText]}>
              {t('zonal.coverageNoMaitBody')}
            </AppText>
          </View>
        )}
      </View>

      {/* Hand it on, or take it off. */}
      {picking ? (
        <View style={styles.picker} testID="coverage-picker">
          <TextField
            label={t('zonal.assignPickMait')}
            placeholder={t('zonal.assignSearchMaits')}
            value={maitTerm}
            onChangeText={setMaitTerm}
            autoCorrect={false}
            hint={t('zonal.assignSearchHint')}
            testID="coverage-picker-search"
          />
          {maits.isLoading ? (
            <Loading />
          ) : (maits.data?.results ?? []).length === 0 ? (
            <EmptyState message={t('zonal.assignNoMaits')} />
          ) : (
            <View style={styles.list}>
              {(maits.data?.results ?? []).map(row => (
                <ListRow
                  key={row.id}
                  title={row.name}
                  subtitle={row.sahayak_vendor_code}
                  meta={
                    row.sahayak_vendor_code === mait?.sahayak_vendor_code
                      ? t('zonal.assignAlreadyTheirs')
                      : t('zonal.assignCoverage', { count: row.mpp_count })
                  }
                  disabled={row.sahayak_vendor_code === mait?.sahayak_vendor_code}
                  onPress={() => setTarget(row)}
                  testID={`coverage-picker-${row.sahayak_vendor_code}`}
                />
              ))}
            </View>
          )}
          <Button
            label={t('common.cancel')}
            variant="ghost"
            onPress={() => setPicking(false)}
            testID="coverage-picker-cancel"
          />
        </View>
      ) : (
        <View style={styles.actions}>
          <Button
            label={mait ? t('zonal.coverageReassign') : t('zonal.coverageAssign')}
            onPress={() => {
              setNotice(null);
              setPicking(true);
            }}
            testID="coverage-reassign"
          />
          {mait && (
            <Pressable
              accessibilityRole="button"
              onPress={() => setConfirmUnassign(true)}
              style={({ pressed }) => [styles.dangerButton, pressed && styles.pressed]}
              testID="coverage-unassign"
            >
              <Ionicons name="remove-circle-outline" size={18} color={colors.error} />
              <AppText style={styles.dangerLabel}>{t('zonal.coverageUnassign')}</AppText>
            </Pressable>
          )}
        </View>
      )}

      {/* Its members and their numbers. */}
      <AppText style={[rowStyles.section, styles.membersHead]}>
        {t('zonal.coverageMembersSection', { count: point.member_count ?? members.length })}
      </AppText>
      <TextField
        label={t('zonal.coverageMemberSearch')}
        placeholder={t('zonal.coverageMemberSearchPlaceholder')}
        value={memberTerm}
        onChangeText={setMemberTerm}
        autoCorrect={false}
        testID="coverage-member-search"
      />
      {members.length === 0 ? (
        <EmptyState
          message={
            memberQ ? t('zonal.searchNoResults', { query: memberQ }) : t('zonal.coverageNoMembers')
          }
        />
      ) : (
        <View style={styles.list}>
          {members.map(member => (
            <MemberRow
              key={member.id}
              member={member}
              editing={editingMember === member.member_code}
              onEdit={() => {
                setNotice(null);
                setEditingMember(member.member_code);
              }}
              onDone={() => setEditingMember(null)}
              onSaved={text => setNotice({ tone: 'info', text })}
            />
          ))}
          {members.length >= detail.data.members_shown_max && (
            <AppText style={styles.quiet}>
              {t('zonal.coverageMembersCapped', { max: detail.data.members_shown_max })}
            </AppText>
          )}
        </View>
      )}

      <ConfirmDialog
        visible={!!target}
        tone="primary"
        icon="git-branch"
        title={t('zonal.coverageConfirmAssignTitle', { mpp: point.mpp_name })}
        body={
          mait
            ? t('zonal.coverageConfirmMove', { from: mait.name, to: target?.name ?? '' })
            : t('zonal.coverageConfirmGive', { to: target?.name ?? '' })
        }
        confirmLabel={t('zonal.assignButton')}
        cancelLabel={t('common.cancel')}
        onConfirm={doAssign}
        onCancel={() => setTarget(null)}
        testID="coverage-confirm-assign"
      />
      <ConfirmDialog
        visible={confirmUnassign}
        icon="remove-circle"
        title={t('zonal.coverageConfirmUnassignTitle', { mpp: point.mpp_name })}
        body={t('zonal.coverageConfirmUnassignBody', { name: mait?.name ?? '' })}
        confirmLabel={t('zonal.coverageUnassign')}
        cancelLabel={t('common.cancel')}
        onConfirm={doUnassign}
        onCancel={() => setConfirmUnassign(false)}
        testID="coverage-confirm-unassign"
      />
    </ScrollView>
  );
}

/**
 * `point` — the MPP open over the map, or null — is held by the navigator, so the one back
 * handler there closes it first and the map second, in that order, every time.
 */
export default function CoverageScreen({
  point,
  onOpen,
  onClose,
}: {
  point: string | null;
  onOpen: (code: string) => void;
  onClose: () => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  return (
    <View style={zonalStyles.root}>
      <PageHero
        title={t('zonal.coverageTitle')}
        subtitle={point ? t('zonal.coveragePointSubtitle') : t('zonal.coverageSubtitle')}
      />
      {point ? (
        <>
          <Pressable
            accessibilityRole="button"
            onPress={onClose}
            style={({ pressed }) => [styles.backRow, pressed && styles.pressed]}
            testID="coverage-back"
          >
            <Ionicons name="arrow-back" size={18} color={colors.primaryDark} />
            <AppText style={styles.backLabel}>{t('zonal.coverageBack')}</AppText>
          </Pressable>
          <PointView key={point} code={point} />
        </>
      ) : (
        <MapView onOpen={onOpen} />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  pressed: { opacity: 0.85 },
  list: { gap: spacing[2] },

  card: {
    padding: spacing[4],
    marginBottom: spacing[3],
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    gap: spacing[3],
  },
  maitCard_good: { borderColor: colors.primary, backgroundColor: colors.primaryWash },
  maitCard_bad: { borderColor: colors.error, backgroundColor: colors.errorWash },
  maitCard_warn: { borderColor: yolk[300], backgroundColor: colors.secondaryWash },
  cardHead: { flexDirection: 'row', alignItems: 'center', gap: spacing[3] },
  chip: {
    width: 36,
    height: 36,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chip_good: { backgroundColor: colors.primary },
  chip_bad: { backgroundColor: colors.error },
  chip_warn: { backgroundColor: yolk[500] },
  cardTitle: { ...typography.h3, color: colors.ink },
  cardMeta: { ...typography.caption, color: colors.textMuted, marginTop: 2 },

  // Whose round the point is on: green working, red blocked, yolk needing a Mait.
  holder: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
    paddingVertical: spacing[2],
    paddingHorizontal: spacing[3],
    borderRadius: radius.md,
  },
  holder_good: { backgroundColor: colors.primaryWash },
  holder_bad: { backgroundColor: colors.errorWash },
  holder_warn: { backgroundColor: colors.secondaryWash },
  holderName: { ...typography.body, color: colors.ink, flex: 1 },
  holderCode: {
    ...typography.caption,
    fontFamily: typography.label.fontFamily,
    color: colors.ink,
    maxWidth: '45%',
  },

  numberRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[3],
    minHeight: MIN_TOUCH_TARGET,
    paddingHorizontal: spacing[3],
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  numberLabel: { ...typography.caption, color: colors.textMuted },
  numberValue: { ...typography.bodyStrong, color: colors.ink },
  numberAction: { ...typography.label, color: colors.primaryDark },
  warnText: { ...typography.body, color: yolk[900] },

  editor: { gap: spacing[1] },
  editorActions: { flexDirection: 'row', gap: spacing[2] },

  actions: { gap: spacing[2], marginBottom: spacing[4] },
  dangerButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing[2],
    minHeight: MIN_TOUCH_TARGET,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.error,
    backgroundColor: colors.surface,
  },
  dangerLabel: { ...typography.bodyStrong, color: colors.error },
  picker: { marginBottom: spacing[4], gap: spacing[2] },

  membersHead: { marginTop: spacing[2] },
  member: {
    padding: spacing[3],
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    gap: spacing[2],
  },
  memberName: { ...typography.bodyStrong, color: colors.ink },
  numberPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[1],
    minHeight: MIN_TOUCH_TARGET - 8,
    paddingHorizontal: spacing[3],
    borderRadius: radius.pill,
    backgroundColor: colors.primaryWash,
  },
  numberText: { ...typography.label, color: colors.primaryDark },

  backRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
    minHeight: MIN_TOUCH_TARGET,
    paddingHorizontal: spacing[4],
  },
  backLabel: { ...typography.label, color: colors.primaryDark },
  quiet: { ...typography.caption, color: colors.textMuted, textAlign: 'center' },
});
