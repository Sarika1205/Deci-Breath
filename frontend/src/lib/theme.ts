import { useEffect, useState } from "react";

export function useTheme(): [boolean, () => void] {
  const [dark, setDark] = useState(() => {
    // "maunam.theme" is the pre-rename key, read once so nobody loses their choice.
    const s = localStorage.getItem("decibreath.theme") ?? localStorage.getItem("maunam.theme");
    return s ? s === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  });
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("decibreath.theme", dark ? "dark" : "light");
  }, [dark]);
  return [dark, () => setDark((d) => !d)];
}
