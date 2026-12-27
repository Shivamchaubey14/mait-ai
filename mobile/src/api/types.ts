/**
 * Types mirroring the API contract (docs/API_CONTRACT.md).
 *
 * Hand-written rather than generated, because the generated client would be another moving
 * part on a 30-day build. They must stay in step with `backend/openapi.yaml` — if a field
 * here disagrees with the schema, the schema is right.
 */

/** `store` is a store keeper: same app, same OTP sign-in, a different shell entirely. */
export type UserRole = 'super_admin' | 'admin' | 'mait' | 'store';

export interface TokenPair {
  access: string;
  refresh: string;
}

export interface CurrentUser {
  id: number;
  username: string;
  full_name: string;
  email: string;
  mobile_no: string;
  role: UserRole;
  role_display: string;
  is_active: boolean;
  last_login_at: string | null;
  mait_id: number | null;
  sahayak_vendor_code: string | null;
  /** The MPPs this Mait may work at. Scopes everything the app shows (SRS §6.2.3). */
  assigned_mpp_codes: string[];
  /** The store a keeper works. Null for everyone else — and what decides which shell opens. */
  store?: { id: number; code: string; name: string } | null;
  /**
   * How much of the network this account sees, by name.
   *
   * `scoped` on an office account is what makes them a zonal manager rather than head
   * office, and it is the other half of what decides which shell opens. Optional because a
   * session written to disk before the zonal app existed has no such field, and reading one
   * back must not invalidate it.
   */
  zones?: { scoped: boolean; names: string[] };
  /** The portal sections this account may open — the same grant drives the admin app's drawer. */
  portal_sections?: string[];
  /** The mobile-app sections switched on for this field account (tabs and screens). */
  app_sections?: string[];
}

export interface Paginated<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

/** The status split of the whole filtered set, carried beside a page of AI events. */
export interface AiEventsSummary {
  completed: number;
  unfinished: number;
  cancelled: number;
}

/** A page of AI events for the admin list, with the set-wide status counts. */
export interface AdminAiEventsPage extends Paginated<AIEvent> {
  summary: AiEventsSummary;
}

/** A Mait as the admin roster lists them (GET /admin/users/maits/). */
export interface AdminMait {
  id: number;
  sahayak_vendor_code: string;
  name: string;
  mobile_no: string;
  needs_mobile: boolean;
  is_active: boolean;
  /** Holds a login. */
  activated: boolean;
  /** The login is switched on, or null for a Mait who never activated. */
  account_active: boolean | null;
  mpp_codes: string[];
  mpp_count: number;
}

/** The roster page, with counts over the whole roster rather than the filtered page. */
export interface AdminMaitRoster extends Paginated<AdminMait> {
  summary?: { total: number; activated: number; without_mobile: number; deactivated: number };
}

/** One Mait in the activation queue (GET /admin/users/pending-maits/). */
export interface PendingMait {
  sahayak_vendor_code: string;
  name: string;
  mobile_no: string;
  needs_mobile: boolean;
  mpp_count: number;
}

export interface PendingMaitsPage extends Paginated<PendingMait> {
  summary?: { pending_total: number; without_mobile: number };
}

/** A field-registered farmer as the admin roster lists them (GET /admin/non-members/). */
export interface AdminNonMember {
  id: number;
  name: string;
  father_husband_name: string;
  relation: string;
  relation_display: string;
  mobile_no: string;
  address: string;
  masked_aadhar: string;
  aadhar_front_captured: boolean;
  aadhar_back_captured: boolean;
  mpp: number | null;
  mpp_code: string;
  mpp_name: string;
  registered_by: string;
  registered_by_code: string;
  animal_count: number;
  ai_event_count: number;
  cattle_cows: number | null;
  cattle_buffaloes: number | null;
  cattle_total: number | null;
  daily_yield_litres: string | null;
  /** When she agreed to be on file. Null on rows registered before consent was captured. */
  consent_captured_at?: string | null;
  created_at: string;
}

/** One payment a non-member made, and what proves it (on GET /admin/non-members/{id}/). */
export interface NonMemberPayment {
  ai_event: number;
  amount: string;
  mode: 'CASH' | 'ONLINE' | string;
  mode_display: string;
  status: string;
  status_display: string;
  is_verified: boolean;
  utr_number: string;
  payment_screenshot_url: string;
  created_at: string;
}

/** One field-registered farmer, whole: the card images, her animals and her payments. */
export interface AdminNonMemberDetail extends AdminNonMember {
  aadhar_front_url: string;
  aadhar_back_url: string;
  animals: Animal[];
  payments: NonMemberPayment[];
}

/** One Mait's straw holding on the admin inventory oversight (GET /admin/inventory/). */
export interface InventoryOversightRow {
  mait_id: number;
  name: string;
  sahayak_vendor_code: string;
  mpp_codes: string[];
  by_breed: Record<string, number>;
  total: number;
}

export interface InventoryOversight {
  summary: {
    total_straws: number;
    maits: number;
    low: number;
    at_zero: number;
    low_stock_threshold: number;
    stores: number;
    store_straws: number;
  };
  results: InventoryOversightRow[];
  /** Every open store in reach and what is on its shelf. Absent from an older server. */
  stores?: OversightStore[];
}

/** One store's shelf as the oversight screen shows it (in GET /admin/inventory/). */
export interface OversightStore {
  id: number;
  code: string;
  name: string;
  zone_name: string;
  plant_names: string[];
  lines: StoreStockLine[];
  straws_on_hand: number;
  /** Packed for a Mait who has not typed their collection code yet. */
  straws_set_aside: number;
  /** Approved indents waiting at this counter. */
  open_indents: number;
}

/** What a Mait's or a store's stock can be changed with — breeds and catalogue products. */
export interface StockCatalogue {
  breeds: { code: string; name: string; name_hi?: string; animal_type: string }[];
  products: {
    id: number;
    code?: string;
    name: string;
    unit: string;
    category: 'consumable' | 'asset';
  }[];
}

/** One consumable or piece of equipment a Mait holds. */
export interface MaitStockItem {
  code: string;
  name: string;
  unit: string;
  qty: number;
}

/** One Mait's stock for the admin (GET/POST /admin/inventory/{mait_id}/). */
export interface MaitStockDetail {
  mait_id: number;
  mait_name: string;
  sahayak_vendor_code: string;
  total_straws: number;
  is_low_stock: boolean;
  by_breed: Record<string, number>;
  consumables: MaitStockItem[];
  assets: MaitStockItem[];
  catalogue: StockCatalogue;
}

/** An office adjustment to a Mait's stock. Straws by breed, the rest by catalogue id. */
export interface MaitStockAdjustment {
  product_type: 'straw' | 'consumable';
  breed?: string;
  product_ref_id?: number;
  qty: number;
  direction: 'add' | 'remove';
  note?: string;
}

/** A store's shelf for the admin (GET/POST /admin/stores/{id}/stock/). */
export interface AdminStoreStock {
  store: StoreAdmin;
  lines: StoreStockLine[];
  catalogue: StockCatalogue;
}

/** The office changing a store's shelf: a delivery that adds, or a count that replaces. */
export interface StoreStockUpdate {
  mode: 'receive' | 'count';
  product_type: 'straw' | 'consumable';
  breed?: string;
  product_ref_id?: number;
  qty: number;
  note?: string;
}

/** What a pregnancy diagnosis costs, flat across every breed (GET /admin/pregnancy/rate/). */
export interface PregnancyRateConfig {
  service: string;
  member_rate: string;
  non_member_rate: string;
  updated_at?: string;
}

/** A breed on the semen list, as the admin edits it (GET /admin/breeds/). */
export interface AdminBreed {
  id: number;
  code: string;
  name: string;
  /** What a Mait reads with the app in Hindi. */
  name_hi: string;
  animal_type: 'COW' | 'BUFF';
  rate: string;
  non_member_rate?: string;
  display_order: number;
  is_active: boolean;
}

/** What the product editor writes — a catalogue product or a breed. */
export interface CatalogueWrite {
  code?: string;
  name?: string;
  name_hi?: string;
  animal_type?: 'COW' | 'BUFF';
  category?: 'consumable' | 'asset';
  unit?: string;
  rate?: string | number;
  /** A breed's second price: what a non-member pays in cash. */
  non_member_rate?: string | number;
  display_order?: number;
  is_active?: boolean;
}

/** A catalogue product with its recovery rate (GET /admin/products/). */
export interface ProductAdmin {
  id: number;
  code: string;
  name: string;
  category: 'consumable' | 'asset';
  unit: string;
  /** Rupees per unit, as a decimal string. Zero means not priced. */
  rate: string;
  display_order: number;
  is_active: boolean;
}

/** The payout scheme (GET /reports/mait-payment/scheme/). */
export interface PayoutScheme {
  commission_per_ai: string;
  monthly_fixed_amount: string;
  fixed_min_ai: number;
  straw_rate?: string;
}

/** One Mait's line on the payout preview (masked). */
export interface MaitPaymentRow {
  serial: number;
  mait_id: number;
  mcc_name: string;
  mait_name: string;
  vendor_code: string;
  ai_performed: number;
  commission: string;
  fixed_amount: string;
  gross: string;
  /** Straws and consumables issued in the month, by material — counts, never money. */
  quantities: Record<string, number>;
  /** What each material recovers, in rupees. */
  recoveries?: Record<string, string>;
  /** Stock the office credited by hand: shown beside the issued, never folded into it. */
  admin_quantities?: Record<string, number>;
  deduction: string;
  after_deduction: string;
  tagging: string;
  net_payable: string;
  /** Masked to the last four digits; the workbook carries it whole. */
  bank_account_no: string;
  ifsc_code: string;
  pan_no: string;
  has_bank_details: boolean;
  overdrawn: boolean;
}

export interface MaitPaymentReport {
  month: string;
  in_progress: boolean;
  scheme: { commission_per_ai: string; monthly_fixed_amount: string; fixed_min_ai: number };
  rates: Record<string, string>;
  rows: MaitPaymentRow[];
  totals: {
    maits: number;
    ai_performed: number;
    commission?: string;
    fixed_amount?: string;
    gross: string;
    quantities?: Record<string, number>;
    deduction: string;
    after_deduction?: string;
    tagging?: string;
    net_payable: string;
    overdrawn: number;
  };
}

/** One Mait on the leaderboard (GET /dashboard/mait-performance/). Money as decimal strings. */
export interface LeaderboardRow {
  mait_id: number;
  name: string;
  sahayak_vendor_code: string;
  ai_count: number;
  amount_collected: string;
  /** The cash part of it — collected by the Mait on the spot. */
  cod_amount: string;
  online_amount: string;
}

export interface Leaderboard {
  /** The range actually counted — the server clamps a future date or a span over a year. */
  date_from: string;
  date_to: string;
  /** Calendar days in the range, Sundays included. */
  days: number;
  /** Everyone who worked in the range; `results` is capped, so this can be larger. */
  count: number;
  totals: {
    ai_count: number;
    amount_collected: string;
    cod_amount: string;
    online_amount?: string;
  };
  results: LeaderboardRow[];
}

/** One Mait's pregnancy standing (GET /admin/pregnancy/). */
export interface PregnancyRow {
  mait_id: number;
  name: string;
  sahayak_vendor_code: string;
  open: number;
  overdue: number;
  due_this_week: number;
  recorded: number;
  pregnant: number;
  not_pregnant: number;
  unsure: number;
  declined: number;
  /** The villages the round spans. */
  mpp_codes: string[];
  /** Conceived of settled inseminations, as a percentage; null until one has settled. */
  conception_rate: number | null;
  conceived: number;
  decided: number;
}

export interface PregnancyOversight {
  summary: {
    maits: number;
    open: number;
    overdue: number;
    due_this_week: number;
    recorded: number;
    pregnant: number;
    not_pregnant: number;
    unsure: number;
    declined: number;
    alert_window_days?: number;
    conception_rate: number | null;
    conceived: number;
    decided: number;
  };
  results: PregnancyRow[];
}

/** `due` is open checks oldest first, `done` what was recorded, `all` both. */
export type PregnancyWindow = 'due' | 'done' | 'all';

/** One Mait's round (GET /admin/pregnancy/{mait_id}/). */
export interface MaitPregnancyChecks extends Paginated<PregnancyCheck> {
  mait: { mait_id: number; name: string; sahayak_vendor_code: string; mpp_codes: string[] };
  summary: {
    open: number;
    overdue: number;
    due_this_week: number;
    recorded: number;
    pregnant: number;
    not_pregnant: number;
    unsure: number;
    declined: number;
    conception_rate: number | null;
    conceived: number;
    decided: number;
    alert_window_days?: number;
  };
}

/** One sampled row inside an exception queue. */
export interface ExceptionRow {
  label: string;
  meta: string;
  severity: string;
}

export interface ExceptionGroup {
  count: number;
  rows: ExceptionRow[];
  more: number;
}

/** The tone a queue gives a cause or a state; null is neutral. */
export type QueueTone = 'bad' | 'warn' | 'info' | 'good' | null;

/** One line of an expanded queue row. An empty value is the answer, not a missing field. */
export interface QueueFact {
  label: string;
  value: string;
  href: string | null;
}

/**
 * One row of any exception queue (GET /admin/exceptions/{queue}/, /admin/otp-failures/).
 * Every queue answers in this shape, so one screen reads all six.
 */
export interface QueueRow {
  id: string | number;
  /** The cause it sits under — what the filter chips narrow by. */
  bucket?: string;
  title: string;
  subtitle: string;
  detail: string;
  state: { label: string; tone: QueueTone };
  metric: string;
  /** ISO instant, or blank. */
  when: string;
  /** Who to ring and why: the cause decides the call. */
  guidance: string;
  facts: QueueFact[];
  /** Where it is worked, as a portal page (`ai-event.html?id=12`). */
  link: { href: string; label: string } | null;
  /** Failed OTPs only: the number the code went to. */
  mobile_no?: string;
}

export interface QueueBucket {
  key: string;
  label: string;
  tone: QueueTone;
  count: number;
}

export type QueueName =
  | 'pending-payments'
  | 'failed-otps'
  | 'low-stock'
  | 'stale-indents'
  | 'overdue-checks'
  | 'declined-checks';

export interface ExceptionQueue {
  queue: QueueName;
  title: string;
  subtitle: string;
  count: number;
  shown: number;
  filter: string;
  truncated: boolean;
  windowed: boolean;
  window_days: number;
  buckets: QueueBucket[];
  results: QueueRow[];
  /** Failed OTPs only: distinct numbers, because one person failing eleven times is one call. */
  people?: number;
}

export interface DashboardExceptions {
  pending_payments: ExceptionGroup;
  failed_otps: ExceptionGroup;
  low_stock: ExceptionGroup;
  stale_indents?: ExceptionGroup;
  overdue_checks?: ExceptionGroup;
  declined_checks?: ExceptionGroup;
}

export interface DashboardSummary {
  today: number;
  today_delta_percent: number | null;
  this_week: number;
  this_month: number;
  last_month_to_same_day: number;
  lifetime: number;
  since: string | null;
  /** The busiest day and month on record, as the portal shows them under the tiles. */
  highest_day?: { value: number; label: string } | null;
  highest_month?: { value: number; label: string } | null;
  exceptions: DashboardExceptions;
  /**
   * The outcome of the checks. `conception_rate` is what the server sends — the app read
   * `rate`, which never arrived, so the dashboard's conception tile was always blank.
   */
  pregnancy: {
    conception_rate: number | null;
    conceived: number;
    decided: number;
    overdue: number;
    declined_30d: number;
  };
}

/** One day of AI events (GET /dashboard/trends/): finished, and still open. */
export interface DashboardTrendDay {
  date: string;
  label: string;
  short_label: string;
  completed: number;
  pending: number;
}

export interface DashboardTrends {
  days: number;
  results: DashboardTrendDay[];
}

/** One zone's share of the AI events over a window (GET /dashboard/zones/). */
export interface ZonePerformanceRow {
  code: string;
  name: string;
  plants: number;
  events: number;
  share_percent: number;
}

export interface ZonePerformance {
  days: number;
  results: ZonePerformanceRow[];
}

/** One audit-trail entry (GET /admin/audit/). */
export interface AuditEntry {
  id: number;
  when: string;
  action: string;
  action_label: string;
  tone: string | null;
  entity_type: string;
  entity_label: string;
  entity_id: string;
  summary: string;
  actor: { name: string; role?: string; initials?: string; username?: string; system?: boolean };
  ip_address: string;
  /** A real before/after, where the call site recorded one. Most entries have none. */
  changes?: { field: string; from: string; to: string }[];
  /** The rest of the metadata, labelled. */
  facts?: { label: string; value: string }[];
  /** Ties one request's rows together — a state change and the payment behind it. */
  request_id?: string;
}

/** A filter chip or option, with the count it would show (`facets` on GET /admin/audit/). */
export interface AuditFacet {
  key: string;
  label: string;
  tone?: string | null;
  count: number;
}

/** The audit trail, one page of it, with the last-30-days figures and its filters' counts. */
export interface AuditTrail {
  count: number;
  limit: number;
  offset: number;
  results: AuditEntry[];
  summary: {
    window_days: number;
    total: number;
    today: number;
    people: number;
    pii_access: number;
  };
  facets: { actions: AuditFacet[]; entity_types: AuditFacet[] };
}

/** What the trail is narrowed by — the same on screen and in the workbook. */
export interface AuditQuery {
  search?: string;
  action?: string;
  entity_type?: string;
  date_from?: string;
  date_to?: string;
}

/** A portal account on the admin roster (GET /admin/users/). */
export interface AdminUser {
  id: number;
  username: string;
  full_name: string;
  email: string;
  mobile_no: string;
  role: string;
  role_display: string;
  is_active: boolean;
  fixed_otp_enabled: boolean;
  last_login_at: string | null;
  mait_name: string | null;
  sahayak_vendor_code: string | null;
  assigned_mpp_count: number;
  portal_sections: string[];
  portal_section_total: number;
  /** Zone codes held. Empty is the whole network. */
  zones: string[];
  zone_names: string[];
  created_at?: string;
}

/** The fields Users & roles can change on an account (PATCH /admin/users/{id}/). */
export interface AdminUserPatch {
  username?: string;
  full_name?: string;
  email?: string;
  mobile_no?: string;
  is_active?: boolean;
  fixed_otp_enabled?: boolean;
  role?: string;
  password?: string;
  portal_sections?: string[];
  zones?: string[];
}

/** A new office account (POST /admin/users/). */
export interface AdminUserCreate {
  username: string;
  full_name: string;
  email: string;
  mobile_no: string;
  role: 'admin' | 'super_admin' | 'normal_user';
  password: string;
  portal_sections?: string[];
}

/** One section an Admin can be given (GET /admin/users/portal-sections/). */
export interface PortalSectionEntry {
  key: string;
  label: string;
}

/** A zone on the admin roster (GET /admin/zones/). */
export interface Zone {
  id: number;
  code: string;
  name: string;
  description: string;
  is_active: boolean;
  /** The BMC/MCC codes it holds — the whole set, on read and on write. */
  plants?: string[];
  plant_names: string[];
  mpp_count: number;
  member_count: number;
  /** Active accounts narrowed to it: the number that makes deleting it consequential. */
  user_count: number;
  created_at?: string;
}

/** A zone as written (POST/PATCH /admin/zones/). `code` only on create; it never changes. */
export interface ZoneWrite {
  code?: string;
  name?: string;
  description?: string;
  is_active?: boolean;
  plants?: string[];
}

/** One BMC/MCC the master data knows about, and the zone holding it (GET /admin/zones/plants/). */
export interface ZonePlantRow {
  plant_code: string;
  plant_name: string;
  mpp_count: number;
  member_count: number;
  /** Empty when it is in no zone yet. */
  zone_code: string;
  zone_name: string;
}

/** An account narrowed to a zone, as the Zones screen reads it (GET /admin/zones/managers/). */
export interface ZoneManager {
  id: number;
  full_name: string;
  username: string;
  email: string;
  mobile_no: string;
  is_active: boolean;
  zone_codes: string[];
  /** Live zones only; a switched-off one is in `inactive_zones`. */
  zone_names: string[];
  inactive_zones: string[];
  sections: string[];
  last_login_at: string | null;
  /** A live zone and a number to send the code to — whether the handset app opens at all. */
  app_access: boolean;
  /** Active Maits under their live zones. */
  maits: number;
  activity: {
    actions: number;
    approved: number;
    rejected: number;
    last_action_at: string | null;
  };
}

export interface ZoneManagers {
  days: number;
  count: number;
  without_mobile: number;
  idle: number;
  results: ZoneManager[];
}

/** What the zone's managers have done (GET /admin/zones/activity/) — audit rows, as sentences. */
export interface ZoneActivity {
  days: number;
  count: number;
  results: AuditEntry[];
}

/** A store/depot for the admin roster (GET /admin/stores/). */
export interface StoreAdmin {
  id: number;
  code: string;
  name: string;
  /** The zone it is grouped under, for grouping only. Null when none. */
  zone?: number | null;
  zone_name: string;
  description: string;
  is_active: boolean;
  /** The BMC/MCC codes it serves — the whole set, on read and on write. */
  plants?: string[];
  plant_names: string[];
  mpp_count: number;
  keepers: StoreKeeper[];
  /** The shelf, one line per item, as the roster shows it. */
  stock?: { item_name: string; on_hand: number; category: 'straw' | 'consumable' | 'asset' }[];
  open_indents: number;
  created_at: string;
}

/** Somebody who stands at a store's counter and signs in to the app with their number. */
export interface StoreKeeper {
  id?: number;
  full_name: string;
  mobile_no: string;
  is_active: boolean;
  last_login_at?: string | null;
}

/** One BMC/MCC and the store serving it (GET /admin/stores/plants/). */
export interface StorePlantRow {
  plant_code: string;
  plant_name: string;
  mpp_count: number;
  member_count?: number;
  zone_code?: string;
  zone_name?: string;
  store_id: number | null;
  store_name: string;
}

/** What the store editor writes. `plants` is the whole set it serves. */
export interface StoreWrite {
  code?: string;
  name?: string;
  zone?: number | null;
  is_active?: boolean;
  plants?: string[];
}

export interface MPP {
  id: number;
  mpp_code: string;
  mpp_name: string;
  /**
   * The dairy this collection point reports into, and the only name the app has for where a
   * Mait's indent goes. There is no plant master — the code and the name ride on every MPP
   * row in the SAP export — so the app reads it off the MPPs it already loaded.
   */
  plant_code: string;
  plant_name: string;
  district_code: string;
  tehsil_code: string;
  village_code: string;
  mobile_no: string;
  is_active: boolean;
  mait: number | null;
  mait_name: string | null;
  /** The holding Mait's vendor code, or empty when nobody covers it. */
  mait_code?: string | null;
  /** Annotated by the list endpoint. Members registered at this collection point. */
  member_count: number;
}

/**
 * A member's milk procurement and the insemination-code eligibility it decides.
 *
 * An AI charge is recovered from a member's milk payout, so she can only be sent an insemination
 * code once she has poured enough to cover it. The server decides this one way
 * (`masterdata.procurement`) and ships the same block to the portal and the app.
 *
 * `gated` is the switch: it is `false` until the dairy has uploaded any procurement, and while it
 * is `false` nothing about eligibility should be shown — every member is eligible by default.
 *
 * The app is sent the **verdict only** (`eligible` + `gated`). A member's milk — the bar, what she
 * poured, her latest period — is the dairy's private record and is never sent to a Mait's handset;
 * the server omits those fields entirely for a field login, so they are optional here and present
 * only in the portal's (admin) responses. Amounts, where present, are decimal strings (never
 * floats). `amount` is `null` for a gated member with no milk on record, and `period` is absent.
 */
export interface MemberProcurement {
  /** Does she clear the bar? Always `true` when the gate is off. */
  eligible: boolean;
  /** Is the gate live (any procurement uploaded)? Show the figures only when this is `true`. */
  gated: boolean;
  /** Office only (absent on a Mait's handset): the bar she must clear, as a decimal string. */
  threshold?: string;
  /** Office only (absent on a Mait's handset): what she poured, or `null` if none on record. */
  amount?: string | null;
  /** Office only (absent on a Mait's handset): her latest procurement period. */
  period?: {
    from_date: string;
    to_date: string;
    /** Litres, as a decimal string. */
    qty: string;
    avg_fat: string;
    avg_snf: string;
    amount: string;
    no_of_pouring_days: number;
    no_of_pouring_shift: number;
  };
}

export interface Member {
  id: number;
  member_code: string;
  member_name: string;
  father_husband_name: string;
  mobile_no: string;
  mpp_code: string;
  activation_status: string;
  /**
   * Whether she has poured enough milk this period to be sent for an insemination — the AI
   * charge is recovered from her milk payout, so a member below the bar is flagged in the
   * picker. The server computes it (`masterdata.procurement`) and ships it on the list and in
   * the offline pack. True when the gate is off (no procurement uploaded yet) or absent on an
   * older payload, so a member is never *wrongly* flagged — the pill only ever appears on a
   * genuine `false`.
   */
  procurement_eligible?: boolean;
  /** The same verdict against the sex-sorted member rate (₹500). Absent on older servers. */
  procurement_eligible_sexed?: boolean;
  /**
   * Her milk procurement and the eligibility it decides, in the same shape the portal's AI-events
   * row and Super OTP panel read — so the picker can draw the identical "poured vs bar" line.
   * Returned for every member when the server is recent enough; `undefined` on an older payload.
   * Read `gated` to decide whether to show anything (see {@link MemberProcurement}).
   */
  procurement?: MemberProcurement;
  /**
   * The Aadhaar masked to its last four — on an Admin's list only; the server leaves it off for
   * anybody else, which is how the screen knows whether to draw it.
   */
  aadhar_masked?: string;
  /** `office` once the office has set the number: no member-master upload replaces it. */
  mobile_source?: 'sap' | 'office' | string;
  mobile_updated_at?: string | null;
  mobile_updated_by_name?: string;
}

/**
 * An AI (artificial insemination) service request — a notification raised by the CRM desk
 * for the Mait who covers a member's MPP (SRS §6.3, phase 2). The Mait sees only their own.
 *
 * `note` carries the desk's remark, in Hindi and English, plus the recommended semen type —
 * exactly the message the field user reads before visiting the MPP.
 */
export type ServiceRequestStatus =
  'pending' | 'acknowledged' | 'in_progress' | 'completed' | 'cancelled' | 'expired';

export interface ServiceRequest {
  id: number;
  member_code: string;
  member_name: string;
  member_mobile: string;
  mpp_code: string;
  mpp_name: string;
  /** The Mait this request is mapped to (null only in a back-office listing). */
  mait: number | null;
  mait_name: string | null;
  mait_code: string | null;
  mait_mobile: string | null;
  reason: string;
  reason_display: string;
  priority: 'low' | 'normal' | 'high' | 'urgent' | string;
  status: ServiceRequestStatus | string;
  status_display: string;
  /** The desk's remark (Hindi + English) and the recommended semen type. */
  note: string;
  caller_name: string;
  caller_mobile: string;
  source: string;
  external_ref: string;
  created_by_name: string;
  created_at: string;
  updated_at: string;
}

/** Answer from registering this handset for push (POST /push/register/). */
export interface PushRegisterResult {
  ok: boolean;
  detail?: string;
}

/** One change the office made to a member's number (GET /members/{code}/mobile-history/). */
export interface MemberMobileChange {
  when: string;
  by: string;
  before: string;
  after: string;
  reason: string;
}

/** What saving a member's new number answered (POST /members/{code}/mobile/). */
export interface MemberMobileSaved {
  member: Member;
  /** Others already on this number — a warning, since a household often shares one phone. */
  shared_with: { member_code: string; member_name: string }[];
}

export interface MemberDetail extends Member {
  gender: string;
  age: number | null;
  cattle_holding: number | null;
  /** Aadhaar arrives masked (XXXXXXXX1234) and is never available in full here. */
  aadhar_no: string;
  bank_name: string;
  ifsc_code?: string;
  folio_no: string;
  category?: string;
  education?: string;
  activation_date?: string | null;
  mpp_name: string;
  /**
   * Whether a payment can be authorised for this member.
   *
   * 1.5% of the real SAP member records carry an unusable mobile number. Checking before
   * the flow starts avoids stranding a Mait at the payment step with the insemination
   * already performed and no way to close the event (docs/DATA_FINDINGS.md §2).
   */
  can_receive_otp: boolean;
  /** Step 3 picks from these, so the screen costs no second round trip (SRS §6.3). */
  animals: Animal[];
}

/** Whose name `father_husband_name` is. Blank on rows registered before it was asked. */
export type Relation = 'father' | 'husband';

export interface NonMember {
  id: number;
  /**
   * The key the handset minted when she was registered, where one was.
   *
   * Absent on every farmer the back office created, and on rows that predate the field. What
   * it is for is the village: a farmer registered with no signal is carried through the
   * capture on a provisional id, and this is how the queue knows which local registration the
   * capture is waiting on (ADR 0003).
   */
  client_uuid?: string;
  name: string;
  father_husband_name: string;
  relation: Relation | '';
  mobile_no: string;
  address: string;
  /** Read-only and masked (SRS §16). The raw number never comes back to the handset. */
  masked_aadhar: string;
  /**
   * Whether each face of her Aadhaar card is on file — never where it is.
   *
   * The images are identity documents. The app is told the step is done; a URL to one has no
   * business in a handset's response cache.
   */
  aadhar_front_captured: boolean;
  aadhar_back_captured: boolean;
  mpp: number;
  created_by_mait: number;
  created_at: string;
}

/** Exactly one of the two ways to name a farmer to the API. */
export type FarmerKey = { member_code: string } | { non_member_id: number };

export interface FarmerOtpSent {
  /** Masked — `••••• 20448`. Enough to read out, not enough to copy off the screen. */
  mobile_no: string;
  expires_in_seconds: number;
}

/**
 * Whether a farmer is already on file, asked while the Mait is still typing.
 *
 * `blocking` is the whole point of the shape. An Aadhaar match **is** the same person and the
 * form must not go on. A mobile match is a question — a mother and a daughter share a handset,
 * and one phone per household is ordinary — so it is put to the Mait rather than decided for
 * them. Two different facts, two different consequences, one response.
 */
export interface IdentityCheck {
  available: boolean;
  blocking: boolean;
  /** `member`, `non_member`, or empty when nobody was found. */
  kind: 'member' | 'non_member' | '';
  /** Named and placed, so the Mait can go and find her rather than guess. Empty when free. */
  detail: string;
}

export interface NonMemberDraft {
  /**
   * Minted on the handset when the Mait fills the form, before any network attempt.
   *
   * What makes a retry after a dropped response a no-op rather than a second farmer who can
   * be asked for cash again. Optional on the wire — the back office registers non-members too
   * — and always sent by the app.
   */
  client_uuid?: string;
  name: string;
  father_husband_name?: string;
  /** Which of the two that name is — a Mait standing in front of her knows. */
  relation?: Relation;
  mobile_no: string;
  address?: string;
  /** Twelve digits, or omitted. Write-only — the server stores it encrypted. */
  aadhar_no?: string;
  mpp: number;
  /**
   * She agreed to her details being held. Write-only; the server stamps the time.
   *
   * Sent rather than assumed: the tick on the handset gates the button, but a gate is not a
   * record, and the record is what SRS §7 asks for.
   */
  consent?: boolean;
}

/**
 * One farmer on the handset's copy of a collection point's books.
 *
 * A name, a number and which of the two she is. It is what lets the registration form warn
 * about a duplicate **with no signal**, which is when a farmer is most likely to be registered
 * a second time — and it deliberately carries no Aadhaar, because twelve digits on a handset
 * is a set anybody could brute-force whatever it was hashed with.
 */
export interface FarmerRosterRow {
  name: string;
  mobile_no: string;
  kind: 'member' | 'non_member';
}

/** Both faces of the card, or whichever of them still needs sending after a failed try. */
export interface AadhaarImages {
  front?: string | null;
  back?: string | null;
}

/**
 * One row in the picker the capture flow offers before registering anybody (C4b).
 *
 * A different shape from `NonMember`: that one is a form being filled in, this is a roster
 * being read in a yard. The question is "which of these is the woman in front of me", and a
 * name does not answer it — the same names repeat in a village. So the row carries the
 * household, her number, and how her animals have been served.
 *
 * No Aadhaar. It is what proves she is not already a member, checked at registration; a
 * picker does not need it, and a screenful of identity numbers held up in a public place is
 * not a thing to build.
 */
export interface NonMemberSummary {
  id: number;
  name: string;
  father_husband_name: string;
  relation: Relation | '';
  relation_display: string;
  mobile_no: string;
  animal_count: number;
  ai_event_count: number;
  /** When she was last served, or null if she never has been. */
  last_ai_at: string | null;
  created_at: string;
}

/** Non-member detail carries the animals already registered to them (SRS §6.3 step 3). */
export interface NonMemberDetail extends NonMember {
  animals: Animal[];
}

// ---- animals -------------------------------------------------------------------------
export type AnimalTypeCode = 'COW' | 'BUFF';

/**
 * A breed option.
 *
 * Config-driven rather than an enum in the app: the authoritative list is still open
 * (SRS §18.2) and has to be changeable without shipping a new build to every handset.
 */
export interface BreedConfig {
  code: string;
  name: string;
  name_hi: string;
  animal_type: AnimalTypeCode;
  /**
   * What one insemination of this breed costs, as decimal strings.
   *
   * Two rates for one service, because they are settled in different worlds: a member's comes
   * out of a milk payment the dairy already owes her, a non-member's is cash handed to a Mait
   * in a yard. Served here so the steps asked *before* a breed is chosen can still say what
   * she will pay — see `features/aiFlow/rates.ts`. Null where nobody has priced it, which is
   * not zero and must never reach a farmer as free.
   */
  rate: string | null;
  non_member_rate: string | null;
  display_order: number;
  /**
   * Whether this breed is sex-sorted (sexed) semen rather than conventional.
   *
   * Sexed is a kind of semen that can apply to any breed, so it is a flag on the breed rather
   * than a breed of its own — the picker tags these so a Mait sees at a glance which straws
   * are sexed. Absent on older payloads, so treat a missing value as conventional.
   */
  is_sex_sorted?: boolean;
}

export interface Animal {
  id: number;
  /**
   * The key the handset minted when this animal was registered, where one was.
   *
   * Absent on every animal registered from the portal, and on every row that predates the
   * field. What it is for is the yard: a cow registered with no signal is carried through the
   * capture on a provisional id, and this is how the queue knows which local registration the
   * capture is waiting on (ADR 0003).
   */
  client_uuid?: string;
  owner_type: 'member' | 'non_member';
  member: number | null;
  non_member: number | null;
  owner_name: string;
  animal_type: AnimalTypeCode;
  animal_type_display: string;
  breed: string;
  ear_tag_no: string | null;
  /** Her portrait, taken at registration. Empty when nobody has photographed her. */
  photo_url: string;
  ai_event_count: number;
  /** When this animal was last served. Null until she has been. */
  last_ai_at: string | null;
  /**
   * Whether she may be served today — one semen, then 21 days, never while pregnant
   * (`ai_events/rules.py`). '' when she may; `open` while an AI on her is unfinished;
   * `too_soon` inside 21 days of her last; `pregnant` until she calves. Absent from servers
   * and packs older than the rule.
   */
  next_ai_block?: '' | 'open' | 'too_soon' | 'pregnant';
  /** `YYYY-MM-DD`: the first day she may be served, where something holds her back till then. */
  next_ai_on?: string | null;
  created_at: string;
}

export interface AnimalDraft {
  /**
   * Minted on the handset when the Mait fills the form, before any network attempt.
   *
   * What makes a retry after a dropped response a no-op rather than a second identical cow on
   * the farmer's roster. Optional on the wire — the portal registers animals too and has no
   * handset to mint one — and always sent by the app.
   */
  client_uuid?: string;
  member_code?: string;
  non_member_id?: number;
  animal_type: AnimalTypeCode;
  /**
   * Her own breed, not the straw's — and optional, because the capture flow does not ask for
   * it. A Mait registering a cow in a yard often cannot say what she is, and a required field
   * there would collect guesses. The portal and `PATCH /animals/{id}/` can fill it in later.
   */
  breed?: string;
  ear_tag_no?: string;
}

// ---- inventory -----------------------------------------------------------------------
export interface SemenBatch {
  id: number;
  unique_straw_no: string;
  breed: string;
  bull_id: string;
  semen_station: string;
  received_date: string;
}

/**
 * The answer to a scan.
 *
 * `reason` is a stable code, never a message: "not in your stock" means raise an indent and
 * "already used" means report it, and those are different actions. Branching on translated
 * prose would break the moment the app runs in Hindi.
 */
export interface StrawValidation {
  valid: boolean;
  reason: 'not_in_stock' | 'already_used' | 'breed_required' | null;
  straw: SemenBatch | null;
  available_straws: number;
  /**
   * Breeds held as unnumbered stock, sent with `breed_required`.
   *
   * Straws issued as a quantity carry no numbers until used, so a number the server has
   * never seen is not a mistake — but with two bundles in the flask, only the Mait can say
   * which one the straw came out of.
   */
  breed_choices?: string[];
}

export interface StockLine {
  code: string;
  name: string;
  unit: string;
  qty: number;
}

/**
 * One line of stock, with what became of it.
 *
 * `qty` is what is left; `issued` and `used` come from the ledger, which has carried them all
 * along. The pair is the difference between "2 straws" and "2 straws, because 8 of the 10 you
 * were issued have been used" — the second is a day's work accounted for, the first is a
 * number to worry about.
 */
export interface StockLot {
  qty: number;
  issued: number;
  used: number;
}

export interface StrawLot extends StockLot {
  breed: string;
  /** Blank for a breed the administrator has retired — the straws are real either way. */
  animal_type: AnimalTypeCode | '';
}

export interface SuppliesLot extends StockLot {
  code: string;
  name: string;
  unit: string;
  /** When it reached this Mait. What describes a piece of equipment they still hold. */
  issued_at: string | null;
}

export interface InventorySummary {
  total_straws: number;
  is_low_stock: boolean;
  by_breed: Record<string, number>;
  /** The same straws, grouped by species and carrying their history. */
  straws: StrawLot[];
  /** Used up and reordered — sheaths, gloves, liquid nitrogen. */
  consumables: SuppliesLot[];
  /** Issued once and kept — AI gun, thawing tray. */
  assets: SuppliesLot[];
}

/** A product a Mait can ask for. Straws are absent: those are requested by breed. */
export interface Product {
  id: number;
  code: string;
  name: string;
  category: 'consumable' | 'asset';
  category_display: string;
  unit: string;
  display_order: number;
}

// ---- payment -------------------------------------------------------------------------
/** How one insemination was paid for. A member's is a deduction; a non-member's is collected. */
export interface Payment {
  id: number;
  ai_event: number;
  amount: string;
  mode: 'DEDUCT' | 'COD' | 'ONLINE';
  mode_display: string;
  status: 'pending' | 'verified' | 'failed';
  status_display: string;
  is_verified: boolean;
  member_otp_verified: boolean;
  cod_otp_verified: boolean;
  utr_number: string;
  payment_screenshot_url: string;
  failure_reason: string;
  created_at: string;
}

// ---- AI event ------------------------------------------------------------------------
export type AIEventStatus =
  'draft' | 'straw_verified' | 'photo_captured' | 'payment_pending' | 'completed' | 'cancelled';

export interface AIEvent {
  id: number;
  client_uuid: string;
  status: AIEventStatus;
  status_display: string;
  mpp: number;
  mpp_code: string;
  mpp_name: string;
  /**
   * The Mait who recorded it, for the admin roster — the field app never reads these, and a
   * provisional event built on the handset has no Mait name yet, so they are optional.
   */
  mait_name?: string;
  mait_code?: string;
  mait_mobile?: string;
  owner_type: 'member' | 'non_member';
  member: number | null;
  /**
   * Her SAP code, which is what the rest of the app names a member by.
   *
   * Empty for a non-member. Carried so a capture picked back up out of the Unfinished list can
   * re-fetch the farmer it belongs to — with only the row id it would hold a number no other
   * screen speaks.
   */
  member_code: string;
  non_member: number | null;
  owner_name: string;
  animal: number;
  animal_type: AnimalTypeCode;
  breed: string;
  ear_tag_no: string | null;
  /** The breed of straw held for this event. */
  semen_breed: string;
  /** How many straws of it the insemination used. One, unless the animal was difficult. */
  doses: number;
  /** What else came out of the Mait's bag for this visit. */
  consumables: { code: string; name: string; unit: string; qty: number }[];
  /**
   * What this insemination costs, in rupees, decided by the server.
   *
   * Null where the administrator has not priced the breed for this kind of farmer. The app
   * then says the service is chargeable without naming a figure — a number the system cannot
   * stand behind is heard by the farmer as final.
   */
  amount_due: string | null;
  /**
   * Just enough payment to read the row without opening it, or null before step 6.
   *
   * Null is normal rather than missing: an event in `straw_verified` has no payment yet. What
   * the app reads it for is the mode a resumed capture was already recorded under — a farmer
   * who chose UPI must not be picked back up into a cash record.
   */
  payment: {
    amount: string;
    mode: 'COD' | 'ONLINE' | 'DEDUCTION';
    mode_display: string;
    status: string;
    status_display: string;
    is_verified: boolean;
  } | null;
  straw_unique_no: string;
  /**
   * False on a record closed without a stock movement.
   *
   * The straw it holds had already left the Mait's holding, so no further one was spent on
   * it: the insemination happened and that straw is gone whatever the count says. The audit
   * trail carries the same fact in words.
   */
  stock_deducted: boolean;
  ai_photo_url: string;
  /**
   * Whether the proof photo was taken through the app's camera or chosen from the gallery.
   *
   * A live capture is evidence that this animal was served at this place and time; a chosen
   * one is a photograph. The record screen says which, because somebody settling a dispute
   * six months later cannot tell them apart by looking.
   */
  photo_source: 'camera' | 'gallery';
  gps_lat: string | null;
  gps_lng: string | null;
  /** Whose pin it is: the handset's own position, or what was written into the photograph. */
  gps_source: 'device' | 'photo';
  performed_at: string | null;
  completed_at: string | null;
  cancelled_reason: string;
  /**
   * Where the farmer was checked on the phone with no signal: `office_call` when the office's
   * record matched the code, `office_call_unmatched` when the office has no record of giving it.
   * Blank for a check the server did itself. Absent from servers older than the field.
   */
  farmer_check?: '' | 'office_call' | 'office_call_unmatched';
  created_at: string;
}

/**
 * One step of an event's audit trail, from `GET /ai-events/{id}/timeline/`.
 *
 * Written by the server at each transition and never edited afterwards — which is the whole
 * point of it. The app renders `note`, the sentence the server wrote at the time; the two
 * statuses are carried so a note that was never written still has something to show.
 */
export interface AIEventTimelineEntry {
  id: number;
  from_status: string;
  to_status: string;
  note: string;
  /** Blank where the step was the handset's own doing rather than a person's. */
  actor_name: string;
  created_at: string;
}

/**
 * `client_uuid` is generated on the device before the first send, so an event queued offline
 * keeps one identity across however many retries it takes to land (ADR 0003). A repeat
 * returns the event that already exists rather than recording the insemination twice.
 */
export interface AIEventDraft {
  client_uuid: string;
  /**
   * The farmer's local key, where she was registered offline and has no row id yet.
   *
   * `non_member_id` then carries a provisional number the server has never seen, and this is
   * what the queue reads the real one from once her registration lands. Handset bookkeeping:
   * `api/sync` swaps the two and drops this before sending.
   */
  non_member_client_uuid?: string;
  /**
   * The handset's own bookkeeping, and the one field here the server never sees.
   *
   * Set only where the animal was registered offline moments earlier and has no row id yet:
   * `animal_id` then carries a provisional number and this says which queued registration to
   * read the real one from. `api/sync` swaps the two and drops this before sending.
   */
  animal_client_uuid?: string;
  mpp_code: string;
  member_code?: string;
  non_member_id?: number;
  animal_id: number;
  straw_unique_no?: string;
  /**
   * Breed of the straw used.
   *
   * Only needed when the number is not on record yet and the Mait carries unnumbered stock
   * in more than one breed — the number alone cannot say which bundle it came from.
   */
  semen_breed?: string;
  /**
   * How many straws of that breed this insemination used.
   *
   * Two in one visit is ordinary practice on a difficult animal, and both come off the flask.
   * Omitted means one, which is what every build before this one meant.
   */
  doses?: number;
  /** What else the visit took, by catalogue code — sheaths, gloves. Never charged to her. */
  consumables?: { code: string; qty: number }[];
  /**
   * The office's code the farmer read out, where the phone checked her with no signal
   * (`api/fieldCode`), and the day of the key it was checked with. The server matches it
   * against what the office issued; the capture is recorded either way.
   */
  office_code?: string;
  office_code_day?: string;
}

/** RFC 7807 problem details — the shape of every API error (SRS §9.11). */
export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  errors?: Record<string, string[]>;
  request_id?: string;
}

// ---- indents -------------------------------------------------------------------------
export type IndentStatus = 'requested' | 'approved' | 'issued' | 'rejected';

export interface Indent {
  id: number;
  breed: string;
  item: string;
  /** `straw` by breed, or `consumable` for anything from the catalogue. */
  product_type?: 'straw' | 'consumable';
  qty_requested: number;
  qty_issued: number;
  status: IndentStatus;
  status_display: string;
  /** Who raised it — on the admin roster; a Mait reading their own never needs it. */
  mait_name?: string;
  mait_code?: string;
  requested_at: string;
  issued_at: string | null;
  /** Set when the Mait confirms they collected it. This is when the stock becomes theirs. */
  received_at: string | null;
  note: string;
  /**
   * The depot it is handed over at, and who approved it.
   *
   * Optional because the queue can replay an indent cached before stores existed; every one
   * the server sends now carries them.
   */
  store?: number | null;
  store_name?: string;
  approved_at?: string | null;
  approved_by_name?: string;
  approved_by_zone?: string;
  /** Approved and not yet handed over — what the next batch at the depot is for. */
  qty_open?: number;
  /** At a counter with the Mait's name on it right now: what *Confirm collection* is about. */
  qty_to_collect?: number;
  /** Collecting needs the four digits the store keeper reads out. Every store handover does. */
  needs_code?: boolean;
  handovers?: IndentHandoverSummary[];
}

/** One trip across a store's counter. Never carries the code — that is read aloud. */
export interface IndentHandoverSummary {
  id: number;
  qty: number;
  store_name: string;
  issued_at: string;
  collected_at: string | null;
  cancelled_at: string | null;
  state: 'waiting' | 'collected' | 'cancelled';
}

// ---- store keeper ------------------------------------------------------------------------

/** The keeper's first screen: their store and the four figures under its name. */
export interface StoreHome {
  store: { id: number; code: string; name: string; zone_name: string; plant_names: string[] };
  /** Every open indent in the queue. */
  waiting: number;
  ready: number;
  /** The shelf covers some of what is owed, not all of it. */
  short: number;
  /** The shelf covers none of it. */
  empty: number;
  issued_today: number;
  not_collected: number;
}

/**
 * An approved indent in the store's queue, with what the shelf can do about it.
 *
 * `in_store` is what can still be promised — on hand, less what is already set aside for other
 * Maits — and `readiness` is the word the row wears.
 */
export interface StoreIndent {
  id: number;
  mait_name: string;
  mait_code: string;
  product_type: 'straw' | 'consumable';
  breed: string;
  product_ref_id: number | null;
  item_name: string;
  item_name_hi: string;
  unit: string;
  qty_requested: number;
  qty_issued: number;
  qty_open: number;
  in_store: number;
  readiness: 'ready' | 'short' | 'waiting';
  short_by: number;
  waiting_days: number;
  requested_at: string;
  approved_at: string | null;
  approved_by_name: string;
  approved_by_zone: string;
  note: string;
  /**
   * Batches already handed over against this indent and still waiting on the Mait's code —
   * with the code, so the keeper can read it out again to a Mait who lost it.
   */
  waiting_handovers?: {
    id: number;
    qty: number;
    collection_code: string;
    issued_at: string;
    locked: boolean;
  }[];
}

/** A handover as the keeper sees it — with the code, which is theirs to read aloud. */
export interface StoreHandover {
  id: number;
  indent_id: number;
  mait_name: string;
  product_type: 'straw' | 'consumable';
  breed: string;
  item_name: string;
  item_name_hi: string;
  qty: number;
  qty_requested: number;
  /** Still owed on the indent after this handover. */
  qty_open: number;
  collection_code: string;
  flask_checked: boolean;
  issued_at: string;
  collected_at: string | null;
  cancelled_at: string | null;
  state: 'waiting' | 'collected' | 'cancelled';
  /** Too many wrong codes typed against it; the keeper has to read out a new one. */
  locked: boolean;
}

export interface StoreStockLine {
  product_type: 'straw' | 'consumable';
  breed: string;
  product_ref_id: number | null;
  item_name: string;
  item_name_hi: string;
  unit: string;
  /** Physically on the shelf, including what is set aside. */
  on_hand: number;
  /** Issued and waiting for a Mait to collect. */
  set_aside: number;
  /** What can still be promised. */
  available: number;
  /** Which kind of shelf it sits on. Absent from a server older than the grouped stock. */
  category?: 'straw' | 'consumable' | 'asset';
}

export interface StoreCatalogue {
  breeds: { code: string; name: string; name_hi: string; animal_type: string }[];
  products: { id: number; name: string; unit: string; category: 'consumable' | 'asset' }[];
}

export interface StoreReceipt {
  client_uuid: string;
  product_type: 'straw' | 'consumable';
  breed?: string;
  product_ref_id?: number;
  qty: number;
  note?: string;
}

export interface IndentDraft {
  /** Carried as the idempotency key: the app queues indents offline beside AI events. */
  client_uuid: string;
  product_type: 'straw' | 'consumable';
  breed?: string;
  /** Catalogue id for anything that is not a straw. Without it the request has no name. */
  product_ref_id?: number;
  qty_requested: number;
  note?: string;
}

/**
 * A pregnancy check — did the insemination take?
 *
 * Flattened by the server on purpose: a row on the list is a name, a village and a number of
 * days, and a handset in a village with one bar must not have to join three responses to draw
 * one. `days_until` is negative when the check is overdue.
 */
/**
 * What a visit produced. Three findings and a refusal.
 *
 * `declined` is not a finding — the owner would not have the animal examined, so nothing was
 * looked at. It closes the check, books nothing behind it and is never billed, and the server
 * keeps it out of the conception rate. Nothing on the handset should ever add it to
 * `not_pregnant`.
 */
export type PdOutcome = 'pregnant' | 'not_pregnant' | 'unsure' | 'declined';

export interface PregnancyCheck {
  id: number;
  ai_event_id: number;
  owner_name: string;
  owner_type: 'member' | 'non_member';
  /** Blank, not null, when there is none: a member's number is optional in the SAP master. */
  owner_mobile?: string;
  mpp_id: number;
  mpp_code: string;
  mpp_name: string;
  /** Enough to start the next insemination without re-asking what the record already holds. */
  member_code: string;
  non_member_id: number | null;
  animal_id: number;
  animal_type: string;
  ear_tag_no: string | null;
  breed: string;
  /** The event's own pin, as decimal strings; null where none was recorded. */
  gps_lat?: string | null;
  gps_lng?: string | null;
  gps_source?: 'device' | 'photo' | '';
  /** The day of the insemination, `YYYY-MM-DD`. */
  served_on: string | null;
  due_on: string;
  /** Negative when overdue, zero on the day. What the badge on the row counts. */
  days_until: number;
  /** How long she has been carrying, if she is. */
  days_since_ai: number | null;
  outcome: PdOutcome | '';
  /**
   * What this visit costs *this* owner, already resolved by the server — a member and a
   * non-member are quoted different figures for the same work. A string, because it is money
   * and a float is not; `null` where the dairy has not set a rate, which is emphatically not
   * the same as free and must never be rendered as a zero.
   */
  price: string | null;
  /** What was actually charged, stamped when the visit was recorded. Null on a refusal. */
  amount_charged: string | null;
  outcome_display: string;
  checked_at: string | null;
  calving_due_on: string | null;
  photo_url: string;
  note: string;
}

/** The list carries its own counts, so every screen showing a number shows the same one. */
export interface PregnancyCheckPage extends Paginated<PregnancyCheck> {
  due_this_week: number;
  overdue: number;
}

/**
 * A stop on a planned round.
 *
 * `leg_km` is the distance from the stop before it — a straight line scaled for the fact that
 * roads wind, because there is no routing service behind this. Good enough to order stops;
 * the screen says what it is rather than letting a Mait read it as a road distance.
 */
export interface RouteStop extends PregnancyCheck {
  leg_km: number;
  lat: number | null;
  lng: number | null;
}

export interface RouteOption {
  total_km: number;
  /** Riding plus the checks themselves. */
  minutes_total: number;
  minutes_on_road: number;
  stops: RouteStop[];
}

export interface PdRoute {
  /** False when the handset had no fix, so the round is ordered from the first stop instead. */
  from_here: boolean;
  stop_count: number;
  options: { shortest: RouteOption; late_first: RouteOption };
  /** Checks with no recorded position. They cannot be placed, so they go last. */
  without_location: number;
}

// --------------------------------------------------------------------------------------
// The zonal manager's app
// --------------------------------------------------------------------------------------
/**
 * Who this is, and what is waiting on them.
 *
 * The small answer every screen needs and the tab bar's badge reads. `waiting` is what is
 * waiting on *them*; `at_depot` is what is waiting on a store keeper, which is a different
 * phone call. The zone's actual figures are `ZonalDashboard`.
 */
export interface ZonalHome {
  manager: { name: string; mobile_no: string; zones: string[]; sections: string[] };
  waiting: number;
  oldest_waiting_days: number;
  at_depot: number;
  maits: number;
  stores: number;
  scope: { scoped: boolean; zones: string[]; plant_codes: string[] | null };
}

/** One collection point, named by its TR code and its name. */
export interface ZonalMppRef {
  mpp_code: string;
  mpp_name: string;
}

/** A Mait as the assign and search screens list them: who they are, and what they cover. */
export interface ZonalMait {
  id: number;
  name: string;
  sahayak_vendor_code: string;
  mobile_no: string;
  /** Each point they hold, TR code and name — what the search screen reads back. */
  mpps: ZonalMppRef[];
  mpp_codes: string[];
  mpp_count: number;
}

/** A collection point as the search screen draws it: its name, where it sits, and who holds it. */
export interface ZonalMppHit {
  mpp_code: string;
  mpp_name: string;
  plant_name: string;
  /** The Mait it is assigned to, or null where it is held by nobody. */
  mait: { name: string; sahayak_vendor_code: string; mobile_no: string } | null;
}

/** Both halves of a lookup off one query: the Maits that matched, and the points that matched. */
export interface ZonalLookup {
  maits: ZonalMait[];
  mpps: ZonalMppHit[];
  scope: { scoped: boolean; zones: string[]; plant_codes: string[] | null };
}

/** One holder of a collection point, named by the codes a manager reads off a screen. */
export interface AssignHolder {
  sahayak_vendor_code: string;
  name: string;
}

/**
 * What a hand-over answered.
 *
 * `moved_from` is whoever held the point before, so the screen can say whose round just
 * changed; it is `null` when the point was unassigned. `already_assigned` means the Mait
 * asked for already covered it — a tap that changed nothing, which the screen reports as the
 * state the manager wanted rather than as an error.
 */
export interface AssignResult {
  mait: ZonalMait;
  mpp: { mpp_code: string; mpp_name: string };
  moved_from: AssignHolder | null;
  already_assigned: boolean;
}

/** Who holds a point on the coverage map, and whether they can sign in to work it. */
export interface ZonalHolder {
  id: number;
  name: string;
  sahayak_vendor_code: string;
  mobile_no: string;
  /** A login exists. A point held by a Mait without one records nothing — "blocked". */
  activated: boolean;
}

/** One collection point on the zone's coverage map (GET /zonal/mpps/). */
export interface ZonalMapPoint {
  mpp_code: string;
  mpp_name: string;
  plant_name: string;
  mobile_no: string;
  sahayak_name: string;
  member_count: number | null;
  mait: ZonalHolder | null;
}

export type ZonalMapFilter = 'all' | 'unassigned' | 'blocked';

/** A page of the zone's coverage map; `summary` counts the whole zone, whatever the filter. */
export interface ZonalMapPage {
  count: number;
  offset: number;
  limit: number;
  summary: { total: number; unassigned: number; blocked: number };
  results: ZonalMapPoint[];
  scope: { scoped: boolean; zones: string[]; plant_codes: string[] | null };
}

/** A member under one point, with the number payment and verification OTPs go to. */
export interface ZonalMember {
  id: number;
  member_code: string;
  member_name: string;
  father_husband_name: string;
  mobile_no: string;
  mobile_source: string;
}

/** One point's sheet: the point, its Mait and its members (GET /zonal/mpps/{code}/). */
export interface ZonalPointDetail {
  mpp: ZonalMapPoint;
  members: ZonalMember[];
  members_shown_max: number;
}

/** One day of the trend, already bucketed by the server so the chart does no arithmetic. */
export interface ZonalTrendDay {
  date: string;
  label: string;
  short_label: string;
  completed: number;
}

/** A row in one of the two "busiest" panels. `share` is against the leader, not a target. */
export interface ZonalRanked {
  name: string;
  events: number;
  share: number;
  /** Maits carry their vendor code here; villages carry their chilling centre. */
  code?: string;
  mait_id?: number;
  mpp_code?: string;
  plant_name?: string;
}

/** One capture, as it lands — the feed that makes the zone feel live. */
export interface ZonalCapture {
  id: number;
  mait_name: string;
  mait_code: string;
  mpp_name: string;
  mpp_code: string;
  plant_name: string;
  breed: string;
  doses: number;
  when: string;
}

/** One row of `GET /zonal/events/` — every status, not only completed. */
export interface ZonalEventRow {
  id: number;
  status: string;
  status_display: string;
  owner_type: 'member' | 'non_member';
  owner_name: string;
  mpp_name: string;
  mpp_code: string;
  mait_name: string;
  mait_code: string;
  breed: string;
  doses: number;
  created_at: string;
  completed_at: string | null;
}

/** A page of the zone's events. `count` is the whole range, never the page. */
export interface ZonalEventPage {
  count: number;
  results: ZonalEventRow[];
  date_from: string | null;
  date_to: string | null;
  limit: number;
  offset: number;
  has_more: boolean;
}

/** The zone's work: what a manager opens the app to see. */
export interface ZonalDashboard {
  days: number;
  today: number;
  yesterday: number;
  on_yesterday: number;
  week: number;
  month: number;
  maits_working_today: number;
  in_progress: number;
  payment_pending: number;
  trend: ZonalTrendDay[];
  best_day: ZonalTrendDay | null;
  busiest_maits: ZonalRanked[];
  busiest_villages: ZonalRanked[];
  happening: ZonalCapture[];
  scope: { scoped: boolean; zones: string[]; plant_codes: string[] | null };
}

/**
 * One indent awaiting a decision, with the facts the decision turns on.
 *
 * `in_store` is what the depot serving this Mait can still promise — and `-1` means no depot
 * serves them at all, which is a different answer from a depot holding nothing. `coverage`
 * says the same thing in one word, which is what the row wears.
 */
export interface ZonalApproval {
  id: number;
  mait: number;
  mait_name: string;
  mait_code: string;
  mpp_names: string[];
  product_type: 'straw' | 'consumable';
  breed: string;
  item_name: string;
  item_name_hi: string;
  unit: string;
  qty_requested: number;
  note: string;
  requested_at: string;
  waiting_days: number;
  status: string;
  store: number | null;
  store_name: string;
  in_store: number;
  mait_holds: number;
  coverage: 'ready' | 'short' | 'empty' | 'no-store';
}

/** What a Mait is holding, and which chilling centre they are counted under. */
export interface ZoneStockMait {
  mait_id: number;
  name: string;
  code: string;
  mobile_no: string;
  plant_code: string;
  plant_name: string;
  /** The other centres they cover — named, so an empty Mait can be placed on a map. */
  also_covers: string[];
  mpps: number;
  total: number;
  by_breed: Record<string, number>;
  state: 'at_zero' | 'low' | 'ok';
}

/** A depot's shelf, as the zone sees it. */
export interface ZoneStockStore {
  id: number;
  code: string;
  name: string;
  plant_codes: string[];
  plant_names: string[];
  straws_on_hand: number;
  straws_set_aside: number;
  straws_available: number;
  by_breed: Record<string, number>;
  open_indents: number;
}

/**
 * One chilling centre, with everything held under it.
 *
 * Each Mait appears at exactly one location — the centre most of their collection points
 * report into — so these rows sum to the figure in the tile above them.
 */
export interface ZoneStockLocation {
  plant_code: string;
  name: string;
  maits: number;
  at_zero: number;
  low: number;
  straws: number;
  by_breed: Record<string, number>;
  stores: { id: number; name: string; straws_available: number; open_indents: number }[];
}

/**
 * One item in the zone — a breed of straw, a consumable, a piece of equipment — with where it
 * is and what is on its way. `requested` waits on the manager, `approved` waits at a depot,
 * `set_aside` is packed and waiting to be collected.
 */
export interface ZoneStockProduct {
  key: string;
  category: 'straw' | 'consumable' | 'asset';
  name: string;
  name_hi: string;
  unit: string;
  with_maits: number;
  maits_holding: number;
  at_depots: number;
  set_aside: number;
  free: number;
  requested: number;
  approved: number;
}

export interface ZoneStock {
  summary: {
    total_straws: number;
    maits: number;
    at_zero: number;
    low: number;
    low_stock_threshold: number;
    locations: number;
    stores: number;
    store_straws: number;
  };
  locations: ZoneStockLocation[];
  maits: ZoneStockMait[];
  stores: ZoneStockStore[];
  /** Absent from a server older than the product view. */
  products?: Record<'straw' | 'consumable' | 'asset', ZoneStockProduct[]>;
  scope: { scoped: boolean; zones: string[]; plant_codes: string[] | null };
}

/**
 * One decision, with the request behind it and where it got to since.
 *
 * `status_label` is that last part in words — *Waiting at the depot* against something
 * approved three weeks ago is the row somebody opens their own history to find.
 */
export interface ZonalDecision {
  id: number;
  when: string;
  outcome: 'approved' | 'rejected';
  indent_id: number | null;
  mait_name: string;
  mait_code: string;
  item_name: string;
  item_name_hi: string;
  qty: number;
  status: string;
  status_label: string;
  status_tone: 'good' | 'waiting' | 'bad' | 'plain';
  store_name: string;
  /** The words the Mait was given. Only on a rejection. */
  reason: string;
  /** What it was for — absent from a server older than the coloured history. */
  product_type?: 'straw' | 'consumable' | '';
  unit?: string;
  /** How much has been handed over since, of `qty`. */
  qty_issued?: number;
}

export interface ZonalHistory {
  summary: {
    days: number;
    approved: number;
    rejected: number;
    total: number;
    last_signed_in: string | null;
  };
  outcome: 'all' | 'approved' | 'rejected';
  count: number;
  results: ZonalDecision[];
}

/**
 * One insemination, whole — what `/zonal/events/{id}/` answers.
 *
 * The same record the portal's AI event detail screen draws, in one response rather than
 * three: a manager opening this in a yard on one bar of signal wants one spinner, and there
 * is no offline cache here for the halves to arrive into separately.
 *
 * Extends the event the Mait's own screens read, and adds the three things a manager needs
 * that a Mait does not: **whose** capture it was, whether it took, and the trail.
 */
export interface ZonalEvent extends AIEvent {
  /**
   * Whose capture it was.
   *
   * The server has always sent these three; the Mait's own screens have never needed them,
   * because every event they open is theirs. A manager's always does.
   */
  mait: number;
  mait_name: string;
  mait_code: string;
  /** Whether it took. An insemination is finished ninety days later, not at the straw. */
  pregnancy_checks: PregnancyCheck[];
  timeline: AIEventTimelineEntry[];
  /** The farmer in enough detail to settle a dispute — the admin detail carries it. */
  owner_detail?: EventOwnerDetail | null;
  /** The animal as she was registered, with the portrait taken in the yard. */
  animal_detail?: EventAnimalDetail | null;
}

/** Who the event was for (GET /ai-events/{id}/ `owner_detail`). The Aadhaar comes masked. */
export interface EventOwnerDetail {
  type: 'member' | 'non_member';
  name: string;
  code: string;
  mobile_no: string;
  father_husband_name: string;
  relation?: string;
  address?: string;
  aadhar_masked: string;
  has_aadhar: boolean;
  has_aadhar_image?: boolean;
}

/** The animal's registration record (GET /ai-events/{id}/ `animal_detail`). */
export interface EventAnimalDetail {
  id: number;
  animal_type: AnimalTypeCode;
  animal_type_display: string;
  breed: string;
  ear_tag_no: string | null;
  photo_url: string;
  registered_at: string;
}

/** The admin's AI event detail: the event, its checks, owner and animal — the trail apart. */
export type AdminAiEventDetail = Omit<ZonalEvent, 'timeline'>;

// ---- admin: Super OTP, SAP upload, Assignment (Round 7) --------------------------------

/**
 * What the gateway did with a field user's last SMS — the other half of the judgement on an
 * ask. A code the gateway says it delivered two minutes ago is a reason to tell them to look
 * at their messages before the office reads one out.
 */
export interface SuperOtpSms {
  delivered: boolean;
  sent_at: string | null;
  sent_last_hour: number;
  verified: boolean;
}

/**
 * One ask or live code on the Login codes screen (GET /admin/super-otp/).
 *
 * Never carries the code itself — that comes back **once**, on the issue response, as
 * {@link SuperOtpIssued}. `state` drives the row: `waiting` is somebody to call, `issued` is a
 * code given and not yet used, and the rest are history.
 */
export interface SuperOtpRow {
  id: number;
  state: 'waiting' | 'issued' | 'used' | 'expired' | 'locked' | 'declined' | 'revoked' | 'lapsed';
  purpose: string;
  /** The step the code is for, in words: Sign-in, Farmer check, Online/Cash payment. */
  step: string;
  /** The office phones the farmer, not the Mait who asked — the reveal says so. */
  for_farmer: boolean;
  farmer_name: string | null;
  context: string | null;
  ai_event_id: number | null;
  status: string;
  status_display: string;
  full_name: string;
  role: string;
  role_display: string;
  /** The line under the name: which Mait, which store, or which zone. */
  who: string;
  mobile_no: string;
  /** The number to call back — the one on the record, never whoever rang the office. */
  number_on_file: string;
  reason: string;
  requested_at: string | null;
  request_count: number;
  issued_by_name: string;
  issued_at: string | null;
  expires_at: string | null;
  attempt_count: number;
  used_at: string | null;
  decline_reason: string;
  sms: SuperOtpSms | null;
}

/** A tone the server picks: good, bad, warn, info, or none. */
export type ServerTone = 'good' | 'bad' | 'warn' | 'info' | null;

export type PipelineStage =
  | 'verified'
  | 'office'
  | 'sending'
  | 'not_sent'
  | 'awaiting'
  | 'wrong_code'
  | 'locked'
  | 'timed_out'
  | 'superseded'
  | 'likely_lost';

export type PipelineVerdict = 'justified' | 'early' | 'arrived' | 'not_needed' | 'not_tried';

/** One station a code passes: made, gateway accepted, typed in, used. */
export interface PipelineStep {
  key: 'made' | 'gateway' | 'typed' | 'used';
  label: string;
  state: 'done' | 'failed' | 'waiting' | 'skipped';
  at: string | null;
}

/** One code, read back through its pipeline (GET /admin/otp-pipeline/ `results`). */
export interface PipelineCode {
  id: number;
  purpose: string;
  step: string;
  mobile_no: string;
  who: { kind: string; name: string; detail: string };
  stage: PipelineStage;
  stage_display: string;
  tone: ServerTone;
  guidance: string;
  /** Proven by somebody typing into it — never by the gateway, which only says accepted. */
  arrived: 'yes' | 'no' | 'unknown';
  steps: PipelineStep[];
  attempt_count: number;
  max_attempts: number;
  sent_at: string;
  expires_at: string;
  verified_at: string | null;
  sent_via: string;
  gateway_message_id: string;
  blocking: { ai_event_id: number; amount: string; mode: string; payment_status: string } | null;
}

/** A Super OTP ask, judged on the SMS before it — for information only. */
export interface PipelineAsk {
  id: number;
  purpose: string;
  step: string;
  for_farmer: boolean;
  full_name: string;
  farmer_name: string;
  context: string;
  mobile_no: string;
  state: SuperOtpRow['state'];
  status_display: string;
  asked_at: string;
  phoned: boolean;
  request_count: number;
  reason: string;
  verdict: { key: PipelineVerdict; label: string; tone: ServerTone; detail: string; note: string };
  through_by_sms_after: boolean;
  sms: {
    id: number;
    sent_at: string;
    accepted: boolean;
    attempt_count: number;
    verified: boolean;
    by_office: boolean;
    minutes_before: number;
  } | null;
}

export interface PipelineFunnel {
  made: number;
  accepted: number;
  arrived: number;
  verified: number;
}

export interface OtpPipeline {
  window_days: number;
  windows: number[];
  truncated: boolean;
  summary: {
    funnel: PipelineFunnel;
    arrival_rate: number | null;
    likely_lost: number;
    never_left: number;
    office: number;
    asks: number;
    asks_justified: number;
    asks_waiting: number;
    people: number;
  };
  gateway: {
    provider: string;
    checked: number;
    accepted: number;
    tone: ServerTone;
    last_accepted_at: string | null;
  };
  by_purpose: (PipelineFunnel & { key: string; label: string; arrival_rate: number | null })[];
  stages: { key: PipelineStage; label: string; tone: ServerTone; count: number }[];
  verdicts: { key: PipelineVerdict; label: string; tone: ServerTone; count: number }[];
  steps: { key: string; label: string }[];
  count: number;
  offset: number;
  limit: number;
  results: PipelineCode[];
  asks: PipelineAsk[];
  asks_count: number;
}

export interface OtpPipelineQuery {
  days?: number;
  purpose?: string;
  stage?: string;
  verdict?: string;
  search?: string;
  offset?: number;
}

/** The issue response — the one time the plaintext code travels (POST .../issue/). */
export interface SuperOtpIssued extends SuperOtpRow {
  code: string;
}

/**
 * One SAP import job (GET /admin/uploads/) — the status an office account checks from the
 * field to know last night's master landed. Read-only on the handset; the file itself is
 * uploaded at a desk.
 */
export interface UploadJob {
  id: number;
  upload_type: string;
  upload_type_display: string;
  file_name: string;
  status: 'queued' | 'processing' | 'completed' | 'completed_with_errors' | 'failed';
  status_display: string;
  uploaded_by: number | null;
  uploaded_by_name: string;
  total_rows: number;
  processed_rows: number;
  success_rows: number;
  skipped_rows: number;
  kept_rows: number;
  failed_rows: number;
  progress_percent: number;
  error_count: number;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

/** What an import refused (GET /admin/uploads/{id}/errors/). */
export interface UploadErrorReport {
  failed_rows: number;
  results: { row: number | null; error: string }[];
  /** Only the first few thousand are kept. */
  truncated: boolean;
}

/** One master's last landed upload, offered back as a download (GET /admin/uploads/snapshots/). */
export interface MasterSnapshot {
  upload_type: 'member' | 'mait' | 'mpp';
  label: string;
  available: boolean;
  file_name: string;
  uploaded_at: string | null;
  uploaded_by: string;
  /** Already built, so the download is a file read rather than minutes of rebuilding. */
  ready: boolean;
  total_rows: number;
  success_rows: number;
  failed_rows: number;
}

/** One collection point on the Assignment/coverage view (GET /dashboard/mpp-coverage/). */
export interface MppCoverageRow {
  mpp_code: string;
  mpp_name: string;
  district_code: string;
  total_members: number;
  members_served: number;
  coverage_percent: number;
  /** The Mait holding this point, or empty — nobody is assigned. */
  mait_code: string;
  mait_name: string;
  /** Assigned but cannot sign in yet, if false while a Mait is named. */
  mait_activated: boolean;
}

export interface MppCoverage {
  days: number;
  summary: {
    mpps: number;
    members: number;
    members_served: number;
    coverage_percent: number;
    mpps_above_40: number;
    mpps_at_zero: number;
  };
  rows_shown: number;
  scope: string;
  results: MppCoverageRow[];
}

// ---- the admin app's SUGAM / SAP / CRM / verification sections -------------------------
export interface SapMemberMaster {
  available?: boolean;
  file_name?: string;
  uploaded_at?: string;
  rows?: number;
  [key: string]: unknown;
}

export interface SapMapping {
  id: number;
  indent_product_name: string;
  indent_product_code: string;
  category: 'CATTLE_FEED' | 'GHEE' | 'AI' | string;
  sap_material_code: string;
  sap_material_desc: string;
  notes: string;
  is_active: boolean;
}

export interface SapCategory {
  id: number;
  category: string;
  category_display?: string;
  order_type: string;
  vkorg: string;
  vtweg: string;
  spart: string;
  sheet_name: string;
  filename: string;
  material_columns: string;
  columns?: string[];
}

export interface AdminServiceRequest {
  id: number;
  member_name: string;
  member_code: string;
  member_mobile?: string;
  mpp_name: string;
  mpp_code: string;
  mait_name?: string | null;
  mait_code?: string | null;
  mait_mobile?: string | null;
  priority: string;
  status: string;
  status_display?: string;
  reason?: string;
  reason_display?: string;
  message?: string;
  caller_name?: string;
  caller_mobile?: string;
  created_by_name?: string;
  source?: string;
  external_ref?: string;
  created_at: string;
  acknowledged_at?: string | null;
  completed_at?: string | null;
}

export interface VerificationSummary {
  total: number;
  by_risk: Record<'low' | 'medium' | 'high' | 'critical', number>;
  by_status: Record<'pending' | 'processed' | 'error', number>;
  flagged: number;
  pending_review: number;
  duplicate_events: number;
  exact_duplicate_events: number;
  gallery_photos: number;
  exposure: Record<string, string | number>;
}

export interface VerificationRow {
  event_id: number;
  risk_level: string;
  risk_score?: number | null;
  thumbnail_url?: string;
  performed_at?: string | null;
  created_at?: string;
  mait_name?: string;
  mpp_name?: string;
  mpp_code?: string;
  owner_name?: string;
  duplicate_count?: number;
  reasons?: string[];
  reviewed?: boolean;
  review_decision?: string;
}

export interface VerificationDetail {
  event_id: number;
  status: string;
  risk_level: string;
  risk_score: number | null;
  reasons: string[];
  checks: Record<string, unknown>;
  computed_at: string | null;
  review: { decision: string; note: string; reviewed_by?: string; reviewed_at?: string | null };
  event: {
    straw_unique_no: string;
    performed_at: string | null;
    created_at: string;
    photo_source: string;
    gps_source: string;
    gps_lat: string | null;
    gps_lng: string | null;
    mait_name: string;
    mpp_code: string;
    mpp_name: string;
    owner_name: string;
    owner_type: string;
    proof_photo_url: string;
    proof_thumbnail_url: string;
    animal_photo_url: string;
  };
  duplicates: {
    matched_event_id: number;
    kind: string;
    distance: number | null;
    mait_name: string;
    performed_at: string | null;
    thumbnail_url: string;
    photo_url: string;
  }[];
  reviews: { decision: string; note: string; actor: string; created_at: string }[];
}
