import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./locales/en";

/** Hindi, Tamil and Kannada are machine-assisted and await native review; they load on demand. */
export const LANGUAGES = [
  { code: "en", label: "English", machine: false },
  { code: "hi", label: "हिन्दी (Hindi)", machine: true },
  { code: "ta", label: "தமிழ் (Tamil)", machine: true },
  { code: "kn", label: "ಕನ್ನಡ (Kannada)", machine: true },
] as const;
export type Lang = (typeof LANGUAGES)[number]["code"];
const KEY = "anila.lang";

const loaders: Record<Exclude<Lang, "en">, () => Promise<{ default: unknown }>> = {
  hi: () => import("./locales/hi"),
  ta: () => import("./locales/ta"),
  kn: () => import("./locales/kn"),
};

export async function setLanguage(lang: Lang): Promise<void> {
  if (lang !== "en" && !i18n.hasResourceBundle(lang, "translation")) {
    const mod = await loaders[lang]();
    i18n.addResourceBundle(lang, "translation", mod.default as object);
  }
  try { localStorage.setItem(KEY, lang); } catch { /* private mode */ }
  await i18n.changeLanguage(lang);
}

function stored(): Lang {
  try {
    const v = localStorage.getItem(KEY);
    if (v && LANGUAGES.some((l) => l.code === v)) return v as Lang;
  } catch { /* ignore */ }
  return "en";
}

i18n.on("languageChanged", (lng) => { document.documentElement.lang = lng; });

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en } },
  lng: "en",
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});

const initial = stored();
if (initial !== "en") void setLanguage(initial);

export default i18n;
