/**
 * SAP Mappings — the SAP Sale Generator's configuration, on the handset.
 *
 * Two lists, as on the portal: the order categories (Cattle Feed / Ghee / AI Service — order
 * type, sales org, channel, division, sheet, file name, material columns), each editable; and the
 * product → SAP material mappings, searchable, with add, edit and delete.
 */

import React, { useMemo, useState } from 'react';
import { Alert, Modal, Pressable, ScrollView, StyleSheet, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';

import AppText from '@/components/AppText';
import { Banner } from '@/components';
import {
  useAdminDeleteSapMappingMutation,
  useAdminSapCategoriesQuery,
  useAdminSapMappingsQuery,
  useAdminSaveSapCategoryMutation,
  useAdminSaveSapMappingMutation,
} from '@api/endpoints';
import type { SapCategory, SapMapping } from '@api/types';
import { colors, radius, spacing, typography } from '@theme/tokens';

import { adminStyles, SearchBar } from './common';
import { Button, Card, Check, Input, KeyValue, kitStyles } from './kit';
import { FilterChip, Pill } from './AdminMaitsScreen';

const CATEGORY_LABEL: Record<string, string> = {
  CATTLE_FEED: 'Cattle Feed',
  GHEE: 'Ghee',
  AI: 'AI Service',
};

function problemText(err: unknown): string {
  const data = (err as { data?: Record<string, unknown> })?.data;
  if (!data) {
    return 'Something went wrong.';
  }
  const skip = new Set(['type', 'title', 'status', 'detail', 'errors', 'request_id']);
  const lines: string[] = [];
  Object.entries(data).forEach(([key, value]) => {
    if (!skip.has(key)) {
      (Array.isArray(value) ? value : [value]).forEach(v => v && lines.push(String(v)));
    }
  });
  Object.values((data.errors as Record<string, string[]>) ?? {}).forEach(v => lines.push(...v));
  return lines.length ? lines.join(' ') : String(data.detail ?? 'Something went wrong.');
}

function Sheet({
  visible,
  title,
  onClose,
  children,
}: {
  visible: boolean;
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}): React.JSX.Element {
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <View style={local.backdrop}>
        <View style={local.sheet}>
          <View style={local.sheetHead}>
            <AppText style={local.sheetTitle}>{title}</AppText>
            <Pressable onPress={onClose} hitSlop={10}>
              <Ionicons name="close" size={22} color={colors.textMuted} />
            </Pressable>
          </View>
          <ScrollView contentContainerStyle={local.sheetBody} keyboardShouldPersistTaps="handled">
            {children}
          </ScrollView>
        </View>
      </View>
    </Modal>
  );
}

const EMPTY_MAPPING: Partial<SapMapping> = {
  indent_product_name: '',
  indent_product_code: '',
  category: 'CATTLE_FEED',
  sap_material_code: '',
  sap_material_desc: '',
  notes: '',
  is_active: true,
};

export default function AdminSapMappingsScreen(): React.JSX.Element {
  const categories = useAdminSapCategoriesQuery();
  const mappings = useAdminSapMappingsQuery();
  const [saveMapping, mappingState] = useAdminSaveSapMappingMutation();
  const [deleteMapping] = useAdminDeleteSapMappingMutation();
  const [saveCategory, categoryState] = useAdminSaveSapCategoryMutation();

  const [term, setTerm] = useState('');
  const [editing, setEditing] = useState<Partial<SapMapping> | null>(null);
  const [category, setCategory] = useState<SapCategory | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const visible = useMemo(() => {
    const q = term.trim().toLowerCase();
    const all = mappings.data ?? [];
    if (!q) {
      return all;
    }
    return all.filter(m =>
      [m.indent_product_name, m.indent_product_code, m.sap_material_code, m.sap_material_desc]
        .join(' ')
        .toLowerCase()
        .includes(q),
    );
  }, [mappings.data, term]);

  const submitMapping = async () => {
    if (!editing) {
      return;
    }
    setProblem(null);
    try {
      await saveMapping({
        ...editing,
        indent_product_name: (editing.indent_product_name ?? '').trim(),
        indent_product_code: (editing.indent_product_code ?? '').trim(),
        sap_material_code: (editing.sap_material_code ?? '').trim(),
        sap_material_desc: (editing.sap_material_desc ?? '').trim(),
        notes: (editing.notes ?? '').trim(),
      }).unwrap();
      setFlash(editing.id ? 'Mapping updated.' : 'Mapping added.');
      setEditing(null);
    } catch (err) {
      setProblem(problemText(err));
    }
  };

  const confirmDelete = (m: SapMapping) =>
    Alert.alert('Delete mapping', `Delete the mapping for "${m.indent_product_name}"?`, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Delete',
        style: 'destructive',
        onPress: async () => {
          try {
            await deleteMapping(m.id).unwrap();
            setFlash('Mapping deleted.');
          } catch (err) {
            setProblem(problemText(err));
          }
        },
      },
    ]);

  const submitCategory = async () => {
    if (!category) {
      return;
    }
    setProblem(null);
    try {
      await saveCategory({
        id: category.id,
        order_type: category.order_type.trim(),
        spart: category.spart.trim(),
        vkorg: category.vkorg.trim(),
        vtweg: category.vtweg.trim(),
        sheet_name: category.sheet_name.trim(),
        filename: category.filename.trim(),
        material_columns: (category.material_columns ?? '').trim(),
      }).unwrap();
      setFlash('Category updated.');
      setCategory(null);
    } catch (err) {
      setProblem(problemText(err));
    }
  };

  const set = (patch: Partial<SapMapping>) => setEditing(e => (e ? { ...e, ...patch } : e));
  const setCat = (patch: Partial<SapCategory>) => setCategory(c => (c ? { ...c, ...patch } : c));

  return (
    <View style={adminStyles.root}>
      <ScrollView contentContainerStyle={kitStyles.body}>
        <AppText style={kitStyles.title}>SAP Mappings</AppText>
        <AppText style={kitStyles.lead}>
          What the SAP Sale Generator writes: each order category's SAP settings, and which SAP
          material every indent product becomes.
        </AppText>
        {problem && !editing && !category ? <Banner message={problem} /> : null}
        {flash ? <Banner message={flash} tone="info" /> : null}

        <Card title="Order categories" icon="layers" tone="blue">
          {categories.isError ? (
            <AppText style={kitStyles.muted}>Could not load categories.</AppText>
          ) : (categories.data ?? []).length === 0 ? (
            <AppText style={kitStyles.muted}>
              {categories.isLoading ? 'Loading…' : 'No categories configured.'}
            </AppText>
          ) : (
            (categories.data ?? []).map(c => (
              <View key={c.id} style={local.item}>
                <View style={kitStyles.row}>
                  <AppText style={local.itemTitle}>
                    {c.category_display || CATEGORY_LABEL[c.category] || c.category}
                  </AppText>
                  <Button label="Edit" kind="soft" onPress={() => setCategory(c)} />
                </View>
                <AppText style={kitStyles.muted}>
                  {`Order ${c.order_type || '—'} · VKORG ${c.vkorg || '—'} · VTWEG ${c.vtweg || '—'} · SPART ${c.spart || '—'}`}
                </AppText>
                <AppText style={kitStyles.muted}>
                  {`Sheet ${c.sheet_name || '—'} · File ${c.filename || '—'} · ${c.columns?.length ?? 0} columns`}
                </AppText>
              </View>
            ))
          )}
        </Card>

        <Card
          title={`Material mappings (${visible.length})`}
          icon="git-compare"
          tone="green"
          right={
            <Button
              label="Add"
              icon="add"
              onPress={() => {
                setProblem(null);
                setEditing({ ...EMPTY_MAPPING });
              }}
              testID="sap-mapping-add"
            />
          }
        >
          <SearchBar
            value={term}
            onChange={setTerm}
            placeholder="Search product, code or material"
            testID="sap-mapping-search"
          />
          {mappings.isError ? (
            <AppText style={kitStyles.muted}>Could not load mappings.</AppText>
          ) : visible.length === 0 ? (
            <AppText style={kitStyles.muted}>
              {mappings.isLoading ? 'Loading…' : 'No mappings match that search.'}
            </AppText>
          ) : (
            visible.map(m => {
              const flagged = /verify/i.test(m.notes || '');
              return (
                <View key={m.id} style={[local.item, flagged && local.flagged]}>
                  <View style={kitStyles.row}>
                    <AppText style={local.itemTitle}>{m.indent_product_name}</AppText>
                    <Pill
                      label={m.is_active ? 'Active' : 'Off'}
                      tone={m.is_active ? 'green' : 'slate'}
                    />
                    {flagged ? <Pill label="Verify" tone="yolk" /> : null}
                  </View>
                  <AppText style={kitStyles.muted}>
                    {`${m.indent_product_code || '—'} · ${CATEGORY_LABEL[m.category] || m.category}`}
                  </AppText>
                  <AppText style={local.material}>
                    {`SAP ${m.sap_material_code}${m.sap_material_desc ? ' — ' + m.sap_material_desc : ''}`}
                  </AppText>
                  {m.notes ? <AppText style={kitStyles.muted}>{m.notes}</AppText> : null}
                  <View style={kitStyles.row}>
                    <Button
                      label="Edit"
                      kind="soft"
                      onPress={() => {
                        setProblem(null);
                        setEditing({ ...m });
                      }}
                    />
                    <Button label="Delete" kind="danger" onPress={() => confirmDelete(m)} />
                  </View>
                </View>
              );
            })
          )}
        </Card>
      </ScrollView>

      <Sheet
        visible={!!editing}
        title={editing?.id ? 'Edit mapping' : 'Add mapping'}
        onClose={() => setEditing(null)}
      >
        {problem ? <Banner message={problem} /> : null}
        <Input
          label="Indent product name"
          value={editing?.indent_product_name ?? ''}
          onChange={v => set({ indent_product_name: v })}
        />
        <Input
          label="Indent product code"
          value={editing?.indent_product_code ?? ''}
          onChange={v => set({ indent_product_code: v })}
        />
        <AppText style={local.label}>Category</AppText>
        <View style={kitStyles.row}>
          {Object.entries(CATEGORY_LABEL).map(([key, label]) => (
            <FilterChip
              key={key}
              label={label}
              icon="pricetag"
              tone="blue"
              active={editing?.category === key}
              onPress={() => set({ category: key })}
            />
          ))}
        </View>
        <Input
          label="SAP material code"
          value={editing?.sap_material_code ?? ''}
          onChange={v => set({ sap_material_code: v })}
        />
        <Input
          label="SAP material description"
          value={editing?.sap_material_desc ?? ''}
          onChange={v => set({ sap_material_desc: v })}
        />
        <Input
          label="Notes"
          value={editing?.notes ?? ''}
          onChange={v => set({ notes: v })}
          multiline
        />
        <Check label="Active" value={!!editing?.is_active} onChange={v => set({ is_active: v })} />
        <Button
          label="Save mapping"
          icon="checkmark"
          onPress={submitMapping}
          busy={mappingState.isLoading}
          disabled={!editing?.indent_product_name || !editing?.sap_material_code}
        />
      </Sheet>

      <Sheet
        visible={!!category}
        title={`Edit ${category?.category_display || CATEGORY_LABEL[category?.category ?? ''] || ''}`}
        onClose={() => setCategory(null)}
      >
        {problem ? <Banner message={problem} /> : null}
        <Input
          label="Order type"
          value={category?.order_type ?? ''}
          onChange={v => setCat({ order_type: v })}
        />
        <Input
          label="Sales org (VKORG)"
          value={category?.vkorg ?? ''}
          onChange={v => setCat({ vkorg: v })}
        />
        <Input
          label="Channel (VTWEG)"
          value={category?.vtweg ?? ''}
          onChange={v => setCat({ vtweg: v })}
        />
        <Input
          label="Division (SPART)"
          value={category?.spart ?? ''}
          onChange={v => setCat({ spart: v })}
        />
        <Input
          label="Sheet name"
          value={category?.sheet_name ?? ''}
          onChange={v => setCat({ sheet_name: v })}
        />
        <Input
          label="File name"
          value={category?.filename ?? ''}
          onChange={v => setCat({ filename: v })}
        />
        <Input
          label="Material columns"
          value={category?.material_columns ?? ''}
          onChange={v => setCat({ material_columns: v })}
          multiline
        />
        {category?.columns?.length ? (
          <KeyValue label="Columns now" value={String(category.columns.length)} />
        ) : null}
        <Button
          label="Save category"
          icon="checkmark"
          onPress={submitCategory}
          busy={categoryState.isLoading}
        />
      </Sheet>
    </View>
  );
}

const local = StyleSheet.create({
  item: {
    paddingVertical: spacing[2],
    borderTopWidth: 1,
    borderTopColor: colors.border,
    gap: 4,
  },
  flagged: {
    backgroundColor: colors.secondaryWash,
    paddingHorizontal: spacing[2],
    borderRadius: radius.md,
  },
  itemTitle: { ...typography.bodyStrong, color: colors.ink, flexShrink: 1 },
  material: { ...typography.label, color: colors.primaryDark },
  label: { ...typography.label, color: colors.textMuted },
  backdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.45)', justifyContent: 'flex-end' },
  sheet: {
    maxHeight: '90%',
    backgroundColor: colors.surface,
    borderTopLeftRadius: radius.xl,
    borderTopRightRadius: radius.xl,
    paddingTop: spacing[4],
  },
  sheetHead: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: spacing[4],
  },
  sheetTitle: { ...typography.h2, color: colors.ink, flex: 1 },
  sheetBody: { padding: spacing[4], gap: spacing[3], paddingBottom: spacing[7] },
});
