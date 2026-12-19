import i18n from "i18next";
import { initReactI18next } from "react-i18next";

const en = {
  nav: { map: "Map", report: "Address report", record: "Record", routes: "Quiet routes", complain: "Complain", dashboard: "Dashboard", admin: "Admin", sources: "Data", account: "Account", signin: "Sign in" },
  common: {
    day: "Day", night: "Night", byHour: "By hour", limit: "Limit", over: "over", under: "under the limit",
    loading: "Loading…", retry: "Try again", close: "Close", undo: "Undo", save: "Save", cancel: "Cancel",
    official: "Official", crowd: "Crowd-sourced", simulated: "Simulated", confidence: "Confidence",
    high: "High", medium: "Medium", low: "Low", insufficient: "Not enough data", theme: "Switch light/dark", language: "தமிழ்",
  },
  zone: { residential: "Residential", commercial: "Commercial", industrial: "Industrial", silence: "Silence zone" },
  map: {
    title: "How loud is it here, at {{when}}?",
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
    offset: "Calibration offset (dB)", offsetHint: "If you compared your phone with a sound level meter, enter the difference. Otherwise leave 0.",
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

type Dict = typeof en;

const ta: Dict = {
  nav: { map: "வரைபடம்", report: "முகவரி அறிக்கை", record: "பதிவு", routes: "அமைதியான வழிகள்", complain: "புகார்", dashboard: "டாஷ்போர்டு", admin: "நிர்வாகம்", sources: "தரவு", account: "கணக்கு", signin: "உள்நுழை" },
  common: {
    day: "பகல்", night: "இரவு", byHour: "மணிவாரியாக", limit: "வரம்பு", over: "அதிகம்", under: "வரம்புக்குள்",
    loading: "ஏற்றுகிறது…", retry: "மீண்டும் முயல்க", close: "மூடு", undo: "செயல்தவிர்", save: "சேமி", cancel: "ரத்து",
    official: "அதிகாரப்பூர்வம்", crowd: "பொதுமக்கள் பதிவு", simulated: "உருவகப்படுத்தியது", confidence: "நம்பகத்தன்மை",
    high: "உயர்", medium: "நடுத்தரம்", low: "குறைவு", insufficient: "போதிய தரவு இல்லை", theme: "ஒளி/இருள் மாற்று", language: "English",
  },
  zone: { residential: "குடியிருப்பு", commercial: "வணிகம்", industrial: "தொழிற்சாலை", silence: "அமைதி மண்டலம்" },
  map: {
    title: "{{when}} நேரத்தில் இங்கு சத்தம் எவ்வளவு?",
    time: "நாளின் நேரம்", city: "நகரம்", layers: "அடுக்குகள்",
    hotspots: "சத்த மையங்கள்", stations: "அதிகாரப்பூர்வ நிலையங்கள்", sensitive: "விதிமீறலில் பள்ளிகள், மருத்துவமனைகள்", cases: "புகார் வழக்குகள்",
    noBand: "இந்த நேரத்தில் கோடுகள் வரைய போதிய அளவீடுகள் இல்லை. தெரியாத இடங்களில் கோடுகள் மங்கும்.",
    legend: "சராசரி அளவு, dB(A)",
    hotspotLine: "{{zone}} இரவு வரம்பு: {{limit}} dB. இப்பகுதியின் சராசரி {{level}}.",
    openReport: "முகவரி அறிக்கையைத் திற",
    tracks: "{{n}} தனித்தனி கைபேசி பதிவுகள்",
    stationNote: "CPCB நிலையம், 2020 ஆண்டு சராசரி. இருப்பிடம் தோராயமானது.",
    uncertainFade: "வெற்று பகுதிகள்: மாதிரியின் நிச்சயமின்மை 4.5 dB-க்கு மேல்.",
  },
  report: {
    searchLabel: "{{city}} இல் முகவரி அல்லது அடையாளம்", searchPlaceholder: "எ.கா. ரங்கநாதன் தெரு, தி. நகர்",
    tapHint: "அல்லது வரைபடத்தில் எங்கும் தட்டவும்.",
    nightScore: "இரவில்", dayScore: "பகலில்",
    verdictOver: "{{period}} வரம்பு: {{limit}} dB. இந்த இடத்தின் சராசரி {{level}} — {{by}} dB அதிகம்.",
    verdictUnder: "{{period}} வரம்பு: {{limit}} dB. இந்த இடத்தின் சராசரி {{level}}, வரம்புக்குள்.",
    noData: "300 மீட்டருக்குள் போதிய அளவீடுகள் இல்லை. இங்கே ஒரு பதிவு செய்து உதவுங்கள்.",
    zoneBasis: "மண்டலம்",
    sources: "அருகிலுள்ள சத்த மூலங்கள்", roads: "250 மீ-க்குள் சாலைகள்", sensitive: "அருகிலுள்ள பள்ளிகள், மருத்துவமனைகள்",
    station: "அருகிலுள்ள அதிகாரப்பூர்வ நிலையம்", evidence: "இது எதன் அடிப்படையில்",
    share: "பகிர்வு இணைப்பை நகலெடு", shared: "இணைப்பு நகலெடுக்கப்பட்டது", outside: "அந்த இடம் நாங்கள் மாதிரியாக்கும் சென்னை, பெங்களூருக்கு வெளியே உள்ளது.",
  },
  record: {
    title: "நீங்கள் இருக்கும் இடத்தின் சத்தத்தை அளவிடுங்கள்",
    warning: "கைபேசி ஒலிவாங்கிகள் அளவுதிருத்தம் செய்யப்படாதவை. உங்கள் பதிவு குறைந்த நம்பகத்தன்மையுடன் பொதுமக்கள் பதிவாக சேமிக்கப்படும்; இருப்பிடம் 100 மீ சதுரத்துக்கு வட்டமிடப்படும்.",
    start: "30 வினாடி அளவீடு தொடங்கு", stop: "நிறுத்து", submit: "பதிவைச் சமர்ப்பி", again: "மீண்டும் அளவிடு",
    offset: "அளவுதிருத்த மாற்றம் (dB)", offsetHint: "ஒலி அளவுமானியுடன் ஒப்பிட்டிருந்தால் வேறுபாட்டை உள்ளிடவும். இல்லையெனில் 0.",
    permission: "ஒலிவாங்கி அனுமதி மறுக்கப்பட்டது. அளவிட உலாவி அமைப்புகளில் அனுமதிக்கவும்.",
    clipped: "ஒலிவாங்கி வரம்பை மீறியது — மிக உரத்த ஒலிகள் குறைவாகக் காட்டப்படும்.",
    needContributor: "பங்களிப்பாளர்கள் மட்டுமே பதிவுகளைச் சமர்ப்பிக்க முடியும். ஒரு சொடுக்கு, இரண்டு உறுதிப்படுத்தல்கள்.",
    becomeContributor: "பங்களிப்பாளராகுங்கள்",
    thanks: "சேமிக்கப்பட்டது. {{lat}}, {{lon}} (வட்டமிட்டது), நம்பகத்தன்மை {{c}}.",
  },
  routes: {
    title: "அமைதியான வழியில் நடங்கள்", from: "இருந்து", to: "வரை", find: "வழிகளைக் கண்டறி", pick: "{{which}} அமைக்க வரைபடத்தைத் தட்டவும்.",
    fastest: "வேகமானது", quietest: "அமைதியானது", exposure: "சராசரி வெளிப்பாடு", extra: "{{n}} நிமிடம் அதிகம்", quieterBy: "{{n}} dB அமைதி",
    coverage: "வழியின் {{p}}% பகுதிக்கு தரவு உள்ளது", none: "இந்த இடங்களுக்கிடையே நடை வழிகள் இல்லை.",
  },
  complain: {
    title: "சத்தப் பிரச்சினையைப் புகாரளிக்கவும்",
    lead: "உங்கள் புகார் அருகிலுள்ள மற்றவற்றுடன் சேர்ந்து அதிகாரிகள் நடவடிக்கை எடுக்கக்கூடிய ஒரு வழக்காகிறது. உங்கள் பெயர் காட்டப்படாது.",
    category: "எந்த வகை சத்தம்?", when: "எப்போது நடந்தது?", where: "எங்கே?", useLocation: "என் இருப்பிடத்தைப் பயன்படுத்து",
    description: "என்ன நடந்தது (விருப்பம்)", photo: "புகைப்படம் (விருப்பம்)", photoHint: "6 MB-க்குக் குறைவான JPEG, PNG அல்லது WebP. புகைப்படங்களிலிருந்து இருப்பிடத் தரவை நீக்குகிறோம்.",
    submit: "புகாரை அனுப்பு", joined: "வழக்கு {{ref}}-இல் சேர்க்கப்பட்டது — மேலும் {{n}} பேர் இதைப் புகாரளித்துள்ளனர்.", opened: "வழக்கு {{ref}} திறக்கப்பட்டது. அதன் நிலையை உங்கள் கணக்கில் காட்டுவோம்.",
    duplicate: "இன்று ஏற்கனவே புகாரளித்துள்ளீர்கள்; பதிவில் வைத்துள்ளோம், ஒருமுறை மட்டுமே கணக்கிடப்படும்.",
    verify: "புகாரளிக்க உங்கள் மின்னஞ்சலை உறுதிப்படுத்தவும்.",
  },
  cat: { traffic: "போக்குவரத்து, ஹாரன்", construction: "கட்டுமானம்", loudspeaker: "ஒலிபெருக்கி", industrial: "தொழிற்சாலை / ஜெனரேட்டர்", event: "நிகழ்வு / ஊர்வலம்", commercial: "கடை / உணவகம்", other: "வேறு ஏதாவது" },
  status: { new: "புதியது", triaged: "வகைப்படுத்தப்பட்டது", investigating: "விசாரணையில்", action_taken: "நடவடிக்கை எடுக்கப்பட்டது", resolved: "தீர்க்கப்பட்டது", rejected: "நிராகரிக்கப்பட்டது" },
  auth: {
    signinTitle: "உள்நுழைக", registerTitle: "கணக்கை உருவாக்கு", email: "மின்னஞ்சல்", password: "கடவுச்சொல்", name: "உங்கள் பெயர்",
    signin: "உள்நுழை", register: "கணக்கை உருவாக்கு", google: "Google மூலம் தொடர்க", forgot: "கடவுச்சொல் மறந்ததா?",
    noAccount: "புதியவரா? கணக்கை உருவாக்குங்கள்", haveAccount: "ஏற்கனவே கணக்கு உள்ளதா? உள்நுழைக",
    needEmail: "உங்கள் மின்னஞ்சல் முகவரியை உள்ளிடவும்.", needPassword: "உங்கள் கடவுச்சொல்லை உள்ளிடவும்.", pwRule: "குறைந்தது 10 எழுத்துகள். ஒரு சிறு வாக்கியம் நன்று.",
    verifyTitle: "மின்னஞ்சலை உறுதிப்படுத்துகிறது…", verified: "மின்னஞ்சல் உறுதிப்படுத்தப்பட்டது. இனி புகாரளிக்கலாம்.", resetTitle: "புதிய கடவுச்சொல்லைத் தேர்ந்தெடுக்கவும்",
    forgotTitle: "கடவுச்சொல்லை மீட்டமை", sendLink: "இணைப்பை அனுப்பு", sent: "அந்த முகவரிக்கு கணக்கு இருந்தால், இணைப்பு அனுப்பப்படும்.",
    unverified: "உங்கள் மின்னஞ்சலை உறுதிப்படுத்த அஞ்சல்பெட்டியைப் பாருங்கள்.", resend: "மீண்டும் அனுப்பு", signout: "வெளியேறு",
  },
  onboard: {
    s1t: "ஒவ்வொரு இந்திய நகரத்துக்கும் சட்டப்பூர்வ சத்த வரம்புகள் உண்டு", s1b: "வீடுகளில் இரவில் 45 dB, மருத்துவமனை, பள்ளி அருகே 40. பெரும்பாலான தெருக்கள் இவற்றை மீறுகின்றன; யாருக்கும் தெரிவதில்லை. மௌனம் காட்டுகிறது.",
    s2t: "வானிலை வரைபடம் போல் படியுங்கள்", s2b: "கோடுகள் சம-ஒலி கோடுகள். கடிகாரத்தை இழுத்து நகரம் உரக்கவும் அமைதியாகவும் மாறுவதைப் பாருங்கள். செம்மஞ்சள் நிறம் வரம்பு மீறலை மட்டுமே குறிக்கும்.",
    s3t: "உங்கள் தெருவைச் சரிபார்த்து, குரல் கொடுங்கள்", s3b: "எந்த முகவரிக்கும் அறிக்கை பெறுங்கள், அமைதியான வழியில் நடங்கள், அல்லது அதிகாரிகள் செயல்படக்கூடிய புகார் அளியுங்கள்.",
    next: "அடுத்து", start: "வரைபடத்தைக் காட்டு", skip: "தவிர்",
  },
};

const saved = typeof localStorage !== "undefined" ? localStorage.getItem("maunam.lang") : null;

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, ta: { translation: ta } },
  lng: saved ?? (navigator.language.startsWith("ta") ? "ta" : "en"),
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});

i18n.on("languageChanged", (lng) => {
  document.documentElement.lang = lng;
  localStorage.setItem("maunam.lang", lng);
});
document.documentElement.lang = i18n.language;

export default i18n;
