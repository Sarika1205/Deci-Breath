/** Server timestamps are UTC ISO strings; people read them in their own time zone and language. */
export function localStamp(iso: string, lang: string, time = true): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const opts: Intl.DateTimeFormatOptions = time ? { dateStyle: "medium", timeStyle: "short" } : { dateStyle: "medium" };
  try { return new Intl.DateTimeFormat(`${lang}-IN`, opts).format(d); }
  catch { return new Intl.DateTimeFormat("en-IN", opts).format(d); }
}
