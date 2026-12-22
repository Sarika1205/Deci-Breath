import { useEffect, useState } from "react";
import { readKey, writeKey } from "./storage";

export function useTheme(): [boolean, () => void] {
  const [dark, setDark] = useState(() => {
    // "decibreath.theme", falling back once to the pre-rename "maunam.theme" so nobody loses their choice.
    const s = readKey("theme");
    return s ? s === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  });
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    writeKey("theme", dark ? "dark" : "light");
  }, [dark]);
  return [dark, () => setDark((d) => !d)];
}
