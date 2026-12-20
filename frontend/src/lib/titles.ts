/** Per-route document titles: the i18n key naming the page at a path (null = the app's home title). */
const KEYS: [RegExp, string][] = [
  [/^\/$/, ""],
  [/^\/here\/?$/, "nav.here"],
  [/^\/(report|r\/[^/]+)\/?$/, "nav.report"],
  [/^\/record\/?$/, "nav.record"],
  [/^\/routes\/?$/, "nav.routes"],
  [/^\/complain\/?$/, "nav.complain"],
  [/^\/signin\/?$/, "auth.signinTitle"],
  [/^\/register\/?$/, "auth.registerTitle"],
  [/^\/verify\/?$/, "auth.verifyTitle"],
  [/^\/forgot\/?$/, "auth.forgotTitle"],
  [/^\/reset\/?$/, "auth.resetTitle"],
  [/^\/account\/?$/, "nav.account"],
  [/^\/dashboard\/?$/, "nav.dashboard"],
  [/^\/admin\/?$/, "nav.admin"],
  [/^\/sources\/?$/, "nav.sources"],
  [/^\/design-system\/?$/, ""],
];

/** "" for the home title; "app.notFoundTitle" for paths no route serves. */
export function titleKey(pathname: string): string {
  return KEYS.find(([re]) => re.test(pathname))?.[1] ?? "app.notFoundTitle";
}

export function documentTitle(page: string, home: string, name: string): string {
  return page ? `${page.replace(/…$/, "")} · ${name}` : home;
}
