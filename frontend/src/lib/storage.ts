/**
 * localStorage under the app's own `decibreath.*` names. Earlier builds used `maunam.*` and `anila.*`:
 * a value stored under an old name is read once, copied to the new name and the old one removed,
 * so returning visitors keep their language, theme and choices.
 */
export function readStored(key: string, ...legacy: string[]): string | null {
  try {
    const v = localStorage.getItem(key);
    if (v !== null) return v;
    for (const old of legacy) {
      const o = localStorage.getItem(old);
      if (o === null) continue;
      localStorage.setItem(key, o);
      localStorage.removeItem(old);
      return o;
    }
  } catch { /* private mode or storage blocked */ }
  return null;
}

export function writeStored(key: string, value: string): void {
  try { localStorage.setItem(key, value); } catch { /* private mode: not remembered */ }
}

export const KEYS = {
  onboarded: ["decibreath.onboarded", "maunam.onboarded"],
  theme: ["decibreath.theme", "maunam.theme"],
  lang: ["decibreath.lang", "anila.lang"],
  lowData: ["decibreath.lowData", "anila.lowData"],
  mapLayer: ["decibreath.mapLayer", "anila.mapLayer"],
} as const;

/** Read a known setting, falling back to its old name. */
export const readKey = (k: keyof typeof KEYS) => { const [key, ...old] = KEYS[k]; return readStored(key, ...old); };
export const writeKey = (k: keyof typeof KEYS, value: string) => writeStored(KEYS[k][0], value);
