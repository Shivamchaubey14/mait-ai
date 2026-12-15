/**
 * The admin app's sections — the portal's sidebar, on a handset.
 *
 * The same list, in the same order, as the browser's aside (`admin-web/assets/js/shell.js`):
 * an admin who knows the portal should find the drawer reads the same way. Labels are kept in
 * English here as they are there — the portal is an English surface and these are the words an
 * office account already navigates by, so they are not translated like the Mait-facing screens.
 *
 * `built` marks the sections that have a screen on the handset yet. The rest are shown in the
 * drawer so the whole surface is visible and findable, and open a short "coming soon" note —
 * they arrive in later rounds (AI events and Members are the first).
 */

import type { ComponentProps } from 'react';
import type Ionicons from '@expo/vector-icons/Ionicons';

type IoniconName = ComponentProps<typeof Ionicons>['name'];

export interface AdminSection {
  key: string;
  label: string;
  icon: IoniconName;
  /** A handset screen exists for it. Unbuilt sections open a placeholder. */
  built?: boolean;
  /**
   * The portal grant this rides on, when it is not its own — exactly as the portal's aside
   * (`admin-web/assets/js/shell.js`): the SUGAM / SAP tools sit under SAP upload, AI service
   * requests under AI events, Download SUGAM under Reports.
   */
  parent?: string;
  /** Shown to a Super Admin only (Backup), as on the portal. */
  superAdminOnly?: boolean;
  /** Carries the count of things waiting on a person (Exceptions). */
  badge?: boolean;
}

export const ADMIN_SECTIONS: AdminSection[] = [
  { key: 'dashboard', label: 'Dashboard', icon: 'speedometer', built: true },
  { key: 'uploads', label: 'SAP upload', icon: 'cloud-upload', built: true },
  {
    key: 'sugam-compile',
    label: 'SUGAM Compiler',
    icon: 'calculator',
    built: true,
    parent: 'uploads',
  },
  {
    key: 'sap-sale',
    label: 'SAP Sale Generator',
    icon: 'construct',
    built: true,
    parent: 'uploads',
  },
  {
    key: 'sap-mappings',
    label: 'SAP Mappings',
    icon: 'git-compare',
    built: true,
    parent: 'uploads',
  },
  { key: 'ai-events', label: 'AI events', icon: 'document-text', built: true },
  {
    key: 'ai-service-requests',
    label: 'AI service requests',
    icon: 'notifications',
    built: true,
    parent: 'ai-events',
  },
  { key: 'verification', label: 'AI verification', icon: 'shield-half', built: true },
  { key: 'maits', label: 'Maits', icon: 'people', built: true },
  { key: 'mpps', label: 'MPPs', icon: 'location', built: true },
  { key: 'assignments', label: 'Assignment', icon: 'git-branch', built: true },
  { key: 'members', label: 'Members', icon: 'person', built: true },
  { key: 'non-members', label: 'Non-members', icon: 'person-add', built: true },
  { key: 'inventory', label: 'Inventory', icon: 'cube', built: true },
  { key: 'products', label: 'Products', icon: 'pricetags', built: true },
  { key: 'rates', label: 'Rates', icon: 'cash', built: true },
  { key: 'indents', label: 'Indents', icon: 'clipboard', built: true },
  { key: 'stores', label: 'Stores', icon: 'storefront', built: true },
  { key: 'leaderboard', label: 'Leaderboard', icon: 'trophy', built: true },
  { key: 'pregnancy', label: 'Pregnancy', icon: 'heart', built: true },
  { key: 'exceptions', label: 'Exceptions', icon: 'alert-circle', built: true, badge: true },
  { key: 'reports', label: 'Reports', icon: 'bar-chart', built: true },
  {
    key: 'sugam',
    label: 'Download SUGAM Format',
    icon: 'download',
    built: true,
    parent: 'reports',
  },
  { key: 'mait-payment', label: 'Mait payment', icon: 'wallet', built: true },
  { key: 'users', label: 'Users & roles', icon: 'shield-checkmark', built: true },
  { key: 'super-otp', label: 'Super OTP', icon: 'key', built: true },
  { key: 'otp-pipeline', label: 'OTP pipeline', icon: 'git-commit', built: true },
  { key: 'zones', label: 'Zones', icon: 'map', built: true },
  { key: 'logs', label: 'Audit log', icon: 'list', built: true },
  { key: 'backup', label: 'Backup', icon: 'archive', built: true, superAdminOnly: true },
];

/**
 * The section the admin app opens on: the dashboard, as the portal does — the day's numbers
 * and what needs a person, before any one list.
 */
export const ADMIN_HOME = 'dashboard';

const FALLBACK: AdminSection = {
  key: 'ai-events',
  label: 'AI events',
  icon: 'document-text',
  built: true,
};

/**
 * The sections this account may open, in drawer order — the grant set on the Users screen,
 * exactly as the web portal reads it. `undefined` (a session from before this was stored) shows
 * every section rather than none; the server guards each endpoint regardless.
 */
export function visibleSections(allowed?: string[] | null, role?: string | null): AdminSection[] {
  const superAdmin = role === 'super_admin';
  const sections = ADMIN_SECTIONS.filter(section => !section.superAdminOnly || superAdmin);
  if (!allowed) {
    return sections;
  }
  const held = new Set(allowed);
  // A sub-section rides on its parent's grant; Backup on the role alone.
  return sections.filter(section =>
    section.superAdminOnly ? superAdmin : held.has(section.parent ?? section.key),
  );
}

/** Where the app opens: the dashboard if granted, else the first section the account holds. */
export function homeFor(allowed?: string[] | null, role?: string | null): string {
  const visible = visibleSections(allowed, role);
  if (visible.some(section => section.key === ADMIN_HOME)) {
    return ADMIN_HOME;
  }
  return visible[0]?.key ?? ADMIN_HOME;
}

export function sectionFor(key: string): AdminSection {
  return ADMIN_SECTIONS.find(section => section.key === key) ?? ADMIN_SECTIONS[0] ?? FALLBACK;
}

/**
 * A section's name in the language the app is in. The labels above are English and were shown
 * as they are, so the drawer stayed in English for a Hindi reader; the names live in the
 * translations now, with the label as the fallback for a section added before its name is.
 */
export function sectionName(
  t: (key: string, options?: { defaultValue: string }) => string,
  section: AdminSection,
): string {
  return t(`admin.sections.${section.key}`, { defaultValue: section.label });
}
