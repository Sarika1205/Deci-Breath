import i18n from "i18next";
import { initReactI18next } from "react-i18next";

const en = {
  nav: { map: "Map", report: "Address report", record: "Record", routes: "Quiet routes", complain: "Complain", dashboard: "Dashboard", admin: "Admin", sources: "Data", account: "Account", signin: "Sign in", more: "More in Maunam" },
  common: {
    day: "Day", night: "Night", byHour: "By hour", limit: "Limit", over: "over", under: "under the limit",
    loading: "Loading…", retry: "Try again", close: "Close", undo: "Undo", save: "Save", cancel: "Cancel",
    official: "Official", crowd: "Crowd-sourced", simulated: "Simulated", confidence: "Confidence",
    high: "High", medium: "Medium", low: "Low", insufficient: "Not enough data", theme: "Switch light/dark",
  },
  zone: { residential: "Residential", commercial: "Commercial", industrial: "Industrial", silence: "Silence zone" },
  map: {
    title: "How loud is it here, at {{when}}?",
    region: "Noise map",
    time: "Time of day",
    city: "City",
    layers: "Layers",
    hotspots: "Hotspots", stations: "Official stations", sensitive: "Schools & hospitals in violation", cases: "Complaint cases",
    noBand: "Too few measurements at this hour to draw contours. Lines fade where we don't know.",
    legend: "Average level, dB(A)",
    hotspotLine: "{{zone}} night limit: {{limit}} dB. This area averages {{level}}.",
    openReport: "Open address report",
    tracks: "{{n}} independent phone recordings",
    stationNote: "CPCB station, 2020 annual average. Location approximate.",
    uncertainFade: "Hatched / blank areas: model uncertainty above 4.5 dB.",
  },
  report: {
    searchLabel: "Address or landmark in {{city}}",
    searchPlaceholder: "e.g. Ranganathan Street, T. Nagar",
    tapHint: "Or tap anywhere on the map.",
    nightScore: "At night", dayScore: "By day",
    verdictOver: "{{period}} limit: {{limit}} dB. This spot averages {{level}} — {{by}} dB over.",
    verdictUnder: "{{period}} limit: {{limit}} dB. This spot averages {{level}}, within the limit.",
    noData: "We don't have enough measurements within 300 m to say. Record a reading here to help.",
    zoneBasis: "Zone",
    sources: "Likely sources nearby", roads: "Roads within 250 m", sensitive: "Schools and hospitals nearby",
    station: "Nearest official station", evidence: "What this is based on",
    share: "Copy share link", shared: "Link copied", outside: "That place is outside Chennai and Bengaluru, the cities we model.",
  },
  record: {
    title: "Measure the noise where you are",
    warning: "Phone microphones are not calibrated. Your reading is stored as crowd-sourced, with low confidence, and your location is rounded to a 100 m square before it leaves the server.",
    start: "Start 30-second reading", stop: "Stop", submit: "Submit reading", again: "Measure again",
    offset: "Calibration offset (dB)", offsetHint: "If you compared your phone with a sound level meter, enter the meter reading minus the phone reading. It is added to every reading you take. Otherwise leave 0.",
    permission: "Microphone access was blocked. Allow it in your browser settings to measure.",
    clipped: "The microphone clipped — the result understates very loud sounds.",
    needContributor: "Contributors can submit readings. It takes one click and two confirmations.",
    becomeContributor: "Become a contributor",
    thanks: "Saved. Stored at {{lat}}, {{lon}} (rounded) with confidence {{c}}.",
  },
  routes: {
    title: "Walk the quieter way",
    from: "From", to: "To", find: "Find routes", pick: "Tap the map to set {{which}}.",
    fastest: "Fastest", quietest: "Quietest", exposure: "Average exposure", extra: "{{n}} min longer", quieterBy: "{{n}} dB quieter",
    coverage: "{{p}}% of the route has data", none: "No walking routes found between these points.",
  },
  complain: {
    title: "Report a noise problem",
    lead: "Your report joins others nearby into one case that officials can act on. We never show your name.",
    category: "What kind of noise?", when: "When did it happen?", where: "Where?", useLocation: "Use my location",
    description: "What happened (optional)", photo: "Photo (optional)", photoHint: "JPEG, PNG or WebP under 6 MB. We remove location data from photos.",
    submit: "Send report", joined: "Added to case {{ref}} — {{n}} other people reported this too.", opened: "Opened case {{ref}}. We'll show its status in your account.",
    duplicate: "You already reported this today; we kept it on file but counted it once.",
    verify: "Confirm your email to file complaints.",
    needAccount: "Sign in to report a noise problem.", filed: "Report sent", location: "Location",
  },
  cat: { traffic: "Traffic & horns", construction: "Construction", loudspeaker: "Loudspeaker", industrial: "Factory / generator", event: "Event / procession", commercial: "Shop / bar / restaurant", other: "Something else" },
  status: { new: "New", triaged: "Triaged", investigating: "Investigating", action_taken: "Action taken", resolved: "Resolved", rejected: "Rejected" },
  auth: {
    signinTitle: "Sign in", registerTitle: "Create an account", email: "Email", password: "Password", name: "Your name",
    signin: "Sign in", register: "Create account", google: "Continue with Google", forgot: "Forgot password?",
    noAccount: "New here? Create an account", haveAccount: "Already have an account? Sign in",
    needEmail: "Enter your email address.", needPassword: "Enter your password.", pwRule: "At least 10 characters. A short sentence works well.",
    verifyTitle: "Confirming your email…", verified: "Email confirmed. You can now file complaints.", resetTitle: "Choose a new password",
    forgotTitle: "Reset your password", sendLink: "Email me a link", sent: "If that address has an account, a reset link is on its way.",
    unverified: "Check your inbox to confirm your email.", resend: "Resend link", signout: "Sign out",
  },
  onboard: {
    s1t: "Every Indian city has legal noise limits", s1b: "45 dB at night in homes, 40 near hospitals and schools. Most streets break them; nobody can see it. Maunam shows you.",
    s2t: "Read the map like a weather chart", s2b: "Contour lines are isophones: equal loudness. Drag the clock to watch the city get louder and quieter. Vermilion only ever means over the limit.",
    s3t: "Check your street, then add your voice", s3b: "Get a report for any address, walk a quieter route, or file a complaint officials can act on.",
    next: "Next", start: "Show me the map", skip: "Skip",
  },
};

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en } },
  lng: "en",
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});


export default i18n;
