/**
 * Design tokens for the Mait mobile app.
 *
 * Source of truth: docs/SCREEN_INVENTORY.md. Mirrored for the admin portal in
 * `admin-web/assets/css/tokens.css` — a completed AI event must be the same green in the
 * app, the admin table and the dashboard chart, because field users learn colour faster than
 * they learn labels.
 *
 * This palette supersedes the one in SRS §10.2.
 *
 * Import the semantic role (`colors.success`), never a raw hex or a scale step. A role can be
 * re-pointed in one place; `#3BB77E` scattered across forty screens cannot.
 */

// --------------------------------------------------------------------------------------
// Scales — reach for these only when a role does not already exist
// --------------------------------------------------------------------------------------
export const green = {
  50: '#EAF7F1',
  100: '#CDECDE',
  200: '#9FDCC0',
  300: '#71CCA1',
  400: '#52C08D',
  500: '#3BB77E',
  600: '#329C6B',
  700: '#287D56',
  800: '#1E5E41',
  900: '#143E2B',
} as const;

export const yolk = {
  50: '#FFF8E9',
  100: '#FEEDC4',
  200: '#FEE19E',
  300: '#FED578',
  400: '#FDCB5C',
  500: '#FDC040',
  600: '#E0A52F',
  700: '#B98421',
  800: '#8C6315',
  900: '#5E420C',
} as const;

export const ink = {
  50: '#EEF1F3',
  100: '#D4DBE0',
  200: '#AEB9C1',
  300: '#8897A3',
  400: '#5E7180',
  500: '#3D566A',
  600: '#253D4E',
  700: '#1D303D',
  800: '#15232D',
  900: '#0C151B',
} as const;

// --------------------------------------------------------------------------------------
// Roles
// --------------------------------------------------------------------------------------
export const colors = {
  /** Nest Green. One green screen-owning action per screen — never two competing. */
  primary: green[500],
  primaryPressed: green[600],
  primaryDark: green[700],
  primaryWash: green[50],

  /** Cream Yolk. An accent only: notices, badges, pending state. Never a primary button. */
  secondary: yolk[500],
  secondaryPressed: yolk[600],
  secondaryWash: yolk[50],

  /** Ink carries all text and every dark surface — splash, hero headers, nav. */
  ink: ink[600],

  // Status — identical meanings everywhere in the product.
  success: green[500],
  successWash: green[50],
  warning: yolk[500],
  warningWash: yolk[50],
  error: '#E54D42',
  errorPressed: '#C73A30',
  // Washes for notice blocks. Pale enough to carry Ink text at full contrast — the status
  // colour itself is the dot and the border, never the text.
  errorWash: '#FDECEA',
  info: '#3E92E5',
  infoWash: '#D8E7FA',

  text: ink[600],
  textMuted: '#7A8893',
  textDisabled: ink[300],

  border: '#E3E7E9',
  surface: '#FFFFFF',
  background: '#F4F5F3',
  disabledFill: ink[100],
} as const;

/**
 * Cream Yolk fails contrast against white. It is a fill, a border or a badge with
 * `colors.text` on top — never light text on yellow, never yellow text on a pale surface.
 */
export const unsafeForTextOnLight = [colors.warning, colors.secondary];

// --------------------------------------------------------------------------------------
// Typography
// --------------------------------------------------------------------------------------
/**
 * Loaded via @expo-google-fonts in App.tsx. These are the variant names the loader
 * registers — a bare "Quicksand" resolves to nothing and silently falls back to the system
 * font, which looks almost right and is therefore easy to miss.
 *
 * Two families for Latin, plus one for Hindi: neither Quicksand nor Nunito Sans has
 * Devanagari, so Hindi text would otherwise fall back to whatever the handset ships.
 */
export const fonts = {
  // Outfit headings and Nunito body — the Distributor Management System's pairing, so the
  // dairy's apps share one look.
  headingBold: 'Outfit_700Bold',
  heading: 'Outfit_600SemiBold',
  body: 'Nunito_400Regular',
  bodyStrong: 'Nunito_600SemiBold',
  /** Hindi (Devanagari). `AppText` switches to it on its own. One weight only. */
  hindi: 'TiroDevanagariHindi_400Regular',
} as const;

/**
 * What a style becomes when the text in it is Hindi — the same treatment as the Indent app
 * (shwetDhara_project/mobile), so the two read alike on one handset.
 *
 * Tiro has one weight, so the weight is dropped rather than faked. The same size as the Latin
 * text (as in the Distributor Management System) — the old extra point pushed Hindi labels past
 * their box and into "…". The line height rises to 1.45x so the matras above and below the line
 * are not clipped. No letter-spacing, which breaks the headline joining
 * the letters, and no uppercase, which Devanagari does not have.
 */
export function hindiTextStyle(style: { fontSize?: number; lineHeight?: number }) {
  const size = style.fontSize ?? 14;
  return {
    fontFamily: fonts.hindi,
    fontWeight: 'normal',
    fontSize: size,
    lineHeight: Math.max(style.lineHeight ?? 0, Math.round(size * 1.45)),
    letterSpacing: 0,
    textTransform: 'none',
  } as const;
}

/**
 * Numbers, the +91 prefix and OTP digits use the heading face so they read as display
 * rather than copy.
 */
// A step smaller than before, close to the Distributor Management System's scale: Outfit runs
// wider than Quicksand did, and at the old sizes labels on a 360dp phone ended in "…".
export const typography = {
  display: { fontSize: 28, lineHeight: 36, fontFamily: fonts.headingBold },
  h1: { fontSize: 22, lineHeight: 30, fontFamily: fonts.headingBold },
  h2: { fontSize: 18, lineHeight: 26, fontFamily: fonts.headingBold },
  h3: { fontSize: 16, lineHeight: 22, fontFamily: fonts.heading },
  body: { fontSize: 14, lineHeight: 21, fontFamily: fonts.body },
  bodyStrong: { fontSize: 14, lineHeight: 21, fontFamily: fonts.bodyStrong },
  label: { fontSize: 12, lineHeight: 17, fontFamily: fonts.bodyStrong },
  caption: { fontSize: 11, lineHeight: 15, fontFamily: fonts.body },
} as const;

// --------------------------------------------------------------------------------------
// Spacing, radius, elevation
// --------------------------------------------------------------------------------------
export const spacing = {
  1: 4,
  2: 8,
  3: 12,
  4: 16,
  5: 24,
  6: 32,
  7: 40,
  8: 48,
} as const;

export const radius = {
  sm: 10,
  md: 12,
  lg: 18,
  xl: 30,
  pill: 999,
} as const;

export const shadows = {
  card: {
    shadowColor: '#253D4E',
    shadowOpacity: 0.1,
    shadowOffset: { width: 0, height: 1 },
    shadowRadius: 3,
    elevation: 2,
  },
  raised: {
    shadowColor: '#253D4E',
    shadowOpacity: 0.12,
    shadowOffset: { width: 0, height: 18 },
    shadowRadius: 40,
    elevation: 8,
  },
} as const;

/**
 * Minimum touch target. Field users tap with cold, wet or gloved hands, often in sunlight —
 * anything smaller than this gets mis-tapped.
 */
export const MIN_TOUCH_TARGET = 48;

/** Status colour for an AI event, keyed by the server-side state machine (SRS §11). */
export const aiEventStatusColor: Record<string, string> = {
  draft: colors.textMuted,
  straw_verified: colors.info,
  photo_captured: colors.info,
  payment_pending: colors.warning,
  completed: colors.success,
  cancelled: colors.error,
};

export const theme = {
  colors,
  fonts,
  typography,
  spacing,
  radius,
  shadows,
} as const;

export type Theme = typeof theme;
