/**
 * Which mobile-app sections are switched on for the signed-in account.
 *
 * Set per person on the portal's Users page ("App: 3 of 5"), the handset counterpart of portal
 * pages. A session from before the setting existed carries nothing, and then every section is
 * on — the app never hides something on a guess.
 */

import { useAppSelector } from '@/store';

export function sectionOn(sections: string[] | undefined | null, key: string): boolean {
  return !sections || sections.includes(key);
}

export function useAppSections(): (key: string) => boolean {
  const sections = useAppSelector(state => state.auth.user?.appSections);
  return (key: string) => sectionOn(sections, key);
}
