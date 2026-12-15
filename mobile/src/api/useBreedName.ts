/**
 * Resolve a straw/semen breed CODE to its display name, in the active language.
 *
 * Straws, indents, AI events, pregnancy checks and the flask summary all store a breed by its
 * CODE. The code is an identity key, not a label: a sexed breed can be coded
 * "GAUSORT SEMEN SAHIWAL" while its name is "SAHIWAL SEX SORTED SEMEN", so a screen that prints
 * the code shows the wrong thing. Anything shown to a person resolves the code to the breed's
 * name here, falling back to the code — which is never wrong, only ugly.
 *
 * The breed list is the same one the AI flow already loads, cached by RTK Query, so this adds
 * no fetch where a screen is already up. Several screens kept their own copy of this resolver;
 * new call sites use this shared hook rather than growing a sixth.
 */
import { useTranslation } from 'react-i18next';

import { useListBreedsQuery } from './endpoints';

export function useBreedName(): (code?: string | null) => string {
  const { i18n } = useTranslation();
  const { data } = useListBreedsQuery();
  const hindi = i18n.language.startsWith('hi');
  // The endpoint returns a plain array; coerce defensively so a screen never crashes on an
  // unexpected shape (an empty/paginated body from a slow or mocked backend).
  const breeds = Array.isArray(data) ? data : [];

  return (code?: string | null): string => {
    if (!code) {
      return '';
    }
    const config = breeds.find(item => item.code === code);
    return (hindi && config?.name_hi) || config?.name || code;
  };
}
