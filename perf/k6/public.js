// Public read traffic against a seeded stack (see .github/workflows/perf.yml and docs/operations.md).
//
//   docker run --rm --network decibreath_default -v "$PWD/perf:/perf" -e BASE_URL=http://api:8000 \
//     grafana/k6 run /perf/k6/public.js
//
// Open model: requests arrive at a set rate whether or not earlier ones finished (ramping-arrival-
// rate), 10 -> 200 requests/s over ~3 minutes, so a slow server shows up as latency and errors
// instead of silently lowering the load. Each iteration is one request, picked by weight.
import http from "k6/http";
import { check } from "k6";

const BASE = __ENV.BASE_URL || "http://localhost:8000";
const CITY = "chennai";
const OUT = __ENV.OUT_DIR || "/perf/out";

// Weights roughly follow what the web app asks for when people open the map and look up places.
const ENDPOINTS = [
  { name: "health", weight: 3, path: () => "/api/health" },
  { name: "cities", weight: 10, path: () => "/api/v1/cities" },
  { name: "summary", weight: 15, path: () => `/api/v1/cities/${CITY}/summary` },
  { name: "hotspots", weight: 15, path: () => `/api/v1/cities/${CITY}/hotspots` },
  { name: "cells", weight: 8, path: () => `/api/v1/cities/${CITY}/cells` },
  { name: "surface", weight: 8, path: () => `/api/v1/cities/${CITY}/surface/night` },
  { name: "geocode", weight: 10, path: () => `/api/v1/geocode?q=T.%20Nagar&city=${CITY}` },
  { name: "report", weight: 21, path: () => reportPath() },
  { name: "public_api", weight: 10, path: () => `/api/public/v1/cities/${CITY}/summary`, key: true },
  // India-wide places registry (served from data/india files, no database).
  { name: "places", weight: 5, path: () => "/api/v1/places?q=chen" },
  { name: "places_at", weight: 5, path: () => "/api/v1/places/at?lat=13.0418&lon=80.2337" },
  // Air quality needs a live Open-Meteo snapshot; the CI stack is offline (refresher off, 503
  // "warming_up"), so it is left out. Enable against a stack with air data:
  // { name: "air_at", weight: 5, path: () => "/api/v1/air/at?lat=13.0418&lon=80.2337" },
];
const NAMES = ENDPOINTS.map((e) => e.name);
const TOTAL = ENDPOINTS.reduce((s, e) => s + e.weight, 0);

// Addresses near the stub geocoder's places (T. Nagar, Adyar), jittered by up to ~1 km.
const PLACES = [
  [13.0418, 80.2337],
  [13.0012, 80.2565],
];
function reportPath() {
  const [lat, lon] = PLACES[Math.floor(Math.random() * PLACES.length)];
  const j = () => (Math.random() - 0.5) * 0.02;
  return `/api/v1/report?lat=${(lat + j()).toFixed(5)}&lon=${(lon + j()).toFixed(5)}`;
}

// Per-endpoint sub-metrics only appear in the summary if a threshold names them. The p95 limits
// below come from the first real CI run (docs/operations.md); they are regression guards for a
// GitHub runner, not promises about the free Render instance.
const P95_MS = JSON.parse(__ENV.P95_MS || "{}");
const thresholds = {
  http_req_failed: ["rate<0.01"],
  dropped_iterations: ["count<1000"],
};
for (const n of NAMES) {
  thresholds[`http_req_duration{name:${n}}`] = [P95_MS[n] ? `p(95)<${P95_MS[n]}` : "p(95)>=0"];
  thresholds[`http_req_failed{name:${n}}`] = ["rate<0.01"];
  thresholds[`http_reqs{name:${n}}`] = ["count>=0"];
}

export const options = {
  scenarios: {
    public_read: {
      executor: "ramping-arrival-rate",
      startRate: 10,
      timeUnit: "1s",
      preAllocatedVUs: 50,
      maxVUs: 400,
      stages: [
        { duration: "30s", target: 50 },
        { duration: "75s", target: 200 },
        { duration: "60s", target: 200 },
        { duration: "15s", target: 10 },
      ],
    },
  },
  thresholds,
  summaryTrendStats: ["med", "p(95)", "p(99)", "max", "count"],
  discardResponseBodies: true,
};

export function setup() {
  // One API key for the public API, created with a seeded account (decibreath seed-e2e).
  const jar = http.cookieJar();
  const login = http.post(
    `${BASE}/api/v1/auth/login`,
    JSON.stringify({ email: "citizen@decibreath.test", password: "Quiet-Streets-2026" }),
    { headers: { "Content-Type": "application/json" }, responseType: "text" },
  );
  if (login.status !== 200) throw new Error(`login failed: ${login.status} ${login.body}`);
  const csrf = jar.cookiesForURL(BASE).decibreath_csrf[0];
  const key = http.post(`${BASE}/api/v1/me/api-keys`, JSON.stringify({ name: `k6-${Date.now()}` }), {
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    responseType: "text",
  });
  if (key.status !== 201 && key.status !== 200) throw new Error(`api key: ${key.status} ${key.body}`);
  return { apiKey: key.json("key") };
}

function pick() {
  let r = Math.random() * TOTAL;
  for (const e of ENDPOINTS) {
    r -= e.weight;
    if (r < 0) return e;
  }
  return ENDPOINTS[0];
}

export default function (data) {
  const e = pick();
  const headers = { "Accept-Encoding": "gzip" };
  if (e.key) headers["X-API-Key"] = data.apiKey;
  const res = http.get(`${BASE}${e.path()}`, { headers, tags: { name: e.name } });
  check(res, { "status 200": (r) => r.status === 200 });
}

function fmt(v) {
  return v === undefined || v === null ? "-" : v.toFixed(1);
}

export function handleSummary(data) {
  const m = data.metrics;
  const seconds = data.state.testRunDurationMs / 1000;
  const rows = [];
  for (const n of ["all", ...NAMES]) {
    const dur = n === "all" ? m.http_req_duration : m[`http_req_duration{name:${n}}`];
    const reqs = n === "all" ? m.http_reqs : m[`http_reqs{name:${n}}`];
    const failed = n === "all" ? m.http_req_failed : m[`http_req_failed{name:${n}}`];
    if (!dur || !reqs || !reqs.values.count) continue;
    const v = dur.values;
    rows.push(
      `| ${n} | ${reqs.values.count} | ${(reqs.values.count / seconds).toFixed(1)} | ${fmt(v.med)} | ${fmt(v["p(95)"])} | ${fmt(v["p(99)"])} | ${fmt(v.max)} | ${(100 * (failed ? failed.values.rate : 0)).toFixed(2)}% |`,
    );
  }
  const dropped = m.dropped_iterations ? m.dropped_iterations.values.count : 0;
  const md = [
    "### k6 public read load (10 → 200 req/s ramp)",
    "",
    `Duration ${seconds.toFixed(0)} s, dropped iterations: ${dropped}, peak VUs: ${m.vus_max ? m.vus_max.values.max : "-"}.`,
    "",
    "| endpoint | requests | avg req/s | p50 ms | p95 ms | p99 ms | max ms | errors |",
    "|---|---:|---:|---:|---:|---:|---:|---:|",
    ...rows,
    "",
  ].join("\n");
  return {
    stdout: `${md}\n`,
    [`${OUT}/summary.md`]: md,
    [`${OUT}/summary.json`]: JSON.stringify(data, null, 2),
  };
}
