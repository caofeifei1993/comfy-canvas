import { useSyncExternalStore } from 'react';
import chinese from './zh-CN.json';

// English source messages are also the fallback for unrecognized strings.
type Locale = 'zh-CN' | 'en';
const preference = 'frame-opencut-locale';
const listeners = new Set<() => void>();
function savedLocale(): Locale {
  try {
    return localStorage.getItem(preference) === 'en' ? 'en' : 'zh-CN';
  } catch {
    return 'zh-CN';
  }
}

let locale = savedLocale();
document.documentElement.lang = locale;
function apply(next: Locale) {
  if (locale === next) return;
  locale = next;
  document.documentElement.lang = next;
  listeners.forEach((listener) => listener());
}
export function chooseLocale(next: string) {
  if (next !== 'zh-CN' && next !== 'en') return;
  try {
    localStorage.setItem(preference, next);
  } catch {
    // Private sessions may only keep the choice in memory.
  }
  apply(next);
}
window.addEventListener('storage', (event) => {
  if (event.key === preference || event.key === null) apply(savedLocale());
});

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
export function useLocale() {
  return useSyncExternalStore(subscribe, () => locale);
}

export function t(key: string, ...values: unknown[]): string {
  const text =
    locale === 'zh-CN' && Object.hasOwn(chinese, key) ? chinese[key as keyof typeof chinese] : key;
  if (!values.length) return text;
  return text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)]));
}

// Localize built-in choices at display time. Never translate a user's data.
const names = new Map<string, Intl.DisplayNames>();
export function displayName(type: 'language' | 'region', code: string, fallback: string) {
  if (locale !== 'zh-CN' || !code) return fallback;
  try {
    if (!names.has(type)) names.set(type, new Intl.DisplayNames(locale, { type, fallback: 'none' }));
    return names.get(type)?.of(code) ?? fallback;
  } catch {
    return fallback;
  }
}
