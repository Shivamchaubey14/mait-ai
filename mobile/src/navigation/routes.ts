/**
 * What each destination is called, and what it holds.
 *
 * One table, read by the route transition card and by nothing else that hardcodes a name. The
 * requirement this exists to meet is that the card's title is routing data rather than a
 * string typed at the call site: a card that announces "Inventory" and lands on AI events is
 * worse than no card, because a Mait who mistapped now has two things to disbelieve.
 *
 * The shell in `navigation/index.tsx` is a state machine of `if`s rather than a stack of named
 * routes, so there is no router to ask. This is the closest thing the app has to one, and the
 * `RouteKey` union is deliberately the same vocabulary that machine already uses — `stock` is
 * the tab key, not the word "Inventory" a Mait reads, which comes out of `nav.*` like every
 * other label in the app.
 */

import type Ionicons from '@expo/vector-icons/Ionicons';

/** Every place the shell can put a Mait that is a *page* rather than a step or a sheet. */
export type RouteKey =
  // Signing in: the number, then the code. Announced like any arrival, because the code is
  // what the Mait is waiting on and the card says where it is coming from.
  | 'otp'
  // Where an office account lands — the dashboard. The admin app has no tabs, so it is not one
  // of the keys below.
  | 'adminHome'
  | 'home'
  | 'stock'
  | 'history'
  | 'settings'
  | 'indents'
  | 'indentDetail'
  | 'aiEventDetail'
  | 'capture'
  | 'requestStock'
  | 'queue'
  | 'unfinished'
  | 'pd'
  | 'pdRecord'
  | 'pdRoute'
  | 'pdReorder'
  // The store keeper's shell. Its own names rather than the Mait's, because the card under a
  // tab change reads the context line from here — and "Your figures, MPPs and indents" under a
  // keeper's Profile would be describing somebody else's account.
  | 'toIssue'
  | 'storeStock'
  | 'storeProfile'
  | 'storeHistory'
  | 'storeIssue'
  | 'storeIssued'
  // The zonal manager's shell. Its own names again, for the reason above: "Your figures, MPPs
  // and indents" under a manager's Profile would be describing one of their Maits — and their
  // Indents tab is the other side of the Mait's, so it cannot borrow that key either.
  | 'zonalHome'
  | 'zonalIndents'
  | 'approval'
  | 'zoneStock'
  | 'zonalHistory'
  | 'zonalEvent'
  | 'zonalEvents'
  | 'zonalAssign'
  | 'zonalSearch'
  | 'zonalCoverage'
  | 'zonalProfile';

export interface RouteMeta {
  /** Ionicons, because that is the set this app draws. The spec's Lucide is not installed. */
  icon: React.ComponentProps<typeof Ionicons>['name'];
  /** i18n key for the destination's name. */
  title: string;
  /** i18n key for the one line under it — what a Mait will find when they arrive. */
  context: string;
}

export const ROUTES: Record<RouteKey, RouteMeta> = {
  otp: { icon: 'chatbubble-ellipses', title: 'route.otp', context: 'route.otpContext' },
  adminHome: { icon: 'speedometer', title: 'route.adminHome', context: 'route.adminHomeContext' },
  home: { icon: 'home', title: 'nav.home', context: 'route.homeContext' },
  stock: { icon: 'cube', title: 'nav.stock', context: 'route.stockContext' },
  history: { icon: 'document-text', title: 'nav.history', context: 'route.historyContext' },
  settings: { icon: 'person', title: 'nav.settings', context: 'route.settingsContext' },
  indents: { icon: 'file-tray-full', title: 'indents.title', context: 'route.indentsContext' },
  indentDetail: { icon: 'file-tray-full', title: 'route.indent', context: 'route.indentContext' },
  aiEventDetail: { icon: 'document-text', title: 'route.aiEvent', context: 'route.aiEventContext' },
  capture: { icon: 'add', title: 'nav.newAi', context: 'route.captureContext' },
  // These three carry `route.*` names of their own rather than borrowing a screen's heading.
  // `unfinished.title` reads "Nothing here is lost", which is a reassurance to somebody
  // already on that screen and not the name of a place to be sent to.
  requestStock: { icon: 'cube', title: 'route.requestStock', context: 'route.requestStockContext' },
  queue: { icon: 'time', title: 'route.queue', context: 'route.queueContext' },
  unfinished: { icon: 'create', title: 'route.unfinished', context: 'route.unfinishedContext' },
  pd: { icon: 'heart-circle', title: 'pd.eyebrow', context: 'route.pdContext' },
  pdRecord: { icon: 'heart-circle', title: 'route.pdRecord', context: 'route.pdRecordContext' },
  pdRoute: { icon: 'navigate', title: 'route2.title', context: 'route.pdRouteContext' },
  pdReorder: {
    icon: 'swap-vertical',
    title: 'route2.reorderEyebrow',
    context: 'route.pdReorderContext',
  },
  toIssue: { icon: 'cube', title: 'nav.toIssue', context: 'route.toIssueContext' },
  storeStock: { icon: 'storefront', title: 'nav.storeStock', context: 'route.storeStockContext' },
  storeProfile: { icon: 'person', title: 'nav.settings', context: 'route.storeProfileContext' },
  storeHistory: { icon: 'time', title: 'nav.storeHistory', context: 'route.storeHistoryContext' },
  storeIssue: { icon: 'cube', title: 'route.storeIssue', context: 'route.storeIssueContext' },
  storeIssued: {
    icon: 'checkmark-circle',
    title: 'route.storeIssued',
    context: 'route.storeIssuedContext',
  },
  zonalHome: { icon: 'stats-chart', title: 'nav.zonalHome', context: 'route.zonalHomeContext' },
  zonalIndents: {
    icon: 'file-tray-full',
    title: 'nav.zonalIndents',
    context: 'route.zonalIndentsContext',
  },
  approval: { icon: 'checkmark-circle', title: 'route.approval', context: 'route.approvalContext' },
  zoneStock: { icon: 'cube', title: 'nav.zoneStock', context: 'route.zoneStockContext' },
  zonalHistory: {
    icon: 'time',
    title: 'nav.zonalHistory',
    context: 'route.zonalHistoryContext',
  },
  zonalEvent: {
    icon: 'document-text',
    title: 'route.zonalEvent',
    context: 'route.zonalEventContext',
  },
  zonalEvents: {
    icon: 'list',
    title: 'route.zonalEvents',
    context: 'route.zonalEventsContext',
  },
  zonalAssign: {
    icon: 'git-branch',
    title: 'route.zonalAssign',
    context: 'route.zonalAssignContext',
  },
  zonalSearch: {
    icon: 'search',
    title: 'route.zonalSearch',
    context: 'route.zonalSearchContext',
  },
  zonalCoverage: {
    icon: 'map',
    title: 'route.zonalCoverage',
    context: 'route.zonalCoverageContext',
  },
  zonalProfile: { icon: 'person', title: 'nav.settings', context: 'route.zonalProfileContext' },
};

/**
 * The destinations that announce themselves with a card.
 *
 * Exactly the three the brief names — a tab change, entering the capture flow, and opening a
 * record from a list row. Everything else the shell can show reaches its screen instantly,
 * which is the point: the card is there because a slow handset leaves a Mait staring at the
 * screen they just left, and it is noise anywhere that is already immediate.
 *
 * `indents` is deliberately not here. It is a list opened from a row on Profile, not a record
 * opened from a list, and the brief does not name it. Say the word and it is one line.
 */
const ANNOUNCED: readonly RouteKey[] = [
  'otp',
  'adminHome',
  'home',
  'stock',
  'history',
  'settings',
  'capture',
  'aiEventDetail',
  'indentDetail',
  // Both announce. Reaching a check is arriving at a piece of work in a yard, and the record
  // screen is opened from a list row like any other record.
  'pd',
  'pdRecord',
  'pdRoute',
  'pdReorder',
  // A tab change, and a record opened from a list row — the same two the Mait's shell
  // announces. The handover that follows an issue does not: it is the answer to the button the
  // keeper just pressed, like *Recorded* at the end of a capture.
  'toIssue',
  'storeStock',
  'storeProfile',
  'storeHistory',
  'storeIssue',
  // A tab change, and a record opened from a list row — the same two again. The decision
  // screen announces because it is opened from a queue row; nothing after it does, because
  // what follows an Approve is the answer to the button that was just pressed.
  'zonalHome',
  'zonalIndents',
  'zoneStock',
  'zonalHistory',
  'zonalProfile',
  'approval',
  // A record opened from a list row, like the Mait's own AI event detail.
  'zonalEvent',
  // The list of every event, opened from Profile.
  'zonalEvents',
  // The assign screen, opened from Profile like the events list.
  'zonalAssign',
  // The coverage map, opened from Profile the same way.
  'zonalCoverage',
];

export function announces(key: RouteKey): boolean {
  return ANNOUNCED.includes(key);
}
