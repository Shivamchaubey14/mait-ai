/**
 * The font a text box should type in.
 *
 * A `TextInput` never goes through `AppText`, so it never switched to Tiro Devanagari: in Hindi
 * the placeholder and whatever was typed came out in the Latin font. Spread this into an input's
 * style — Tiro when the app is in Hindi, or the text in the box is Devanagari; nothing otherwise.
 */

import i18n, { hasDevanagari } from '@/i18n';
import { fonts } from '@theme/tokens';

export function inputFont(text?: string | null): { fontFamily: string } | null {
  const hindi = i18n.language?.startsWith('hi') || (!!text && hasDevanagari(String(text)));
  return hindi ? { fontFamily: fonts.hindi } : null;
}
