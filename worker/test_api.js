const fs = require("fs");
const path = require("path");
const os = require("os");
const assert = require("assert");

const cache = new Map();
global.caches = { default: {
  async match(key) { const v = cache.get(String(key.url || key)); return v ? v.clone() : undefined; },
  async put(key, value) { cache.set(String(key.url || key), value.clone()); },
} };
let calls = [];
global.fetch = async (url, opts = {}) => {
  const target = String(url);
  calls.push({ target, opts });
  if (target.includes("sportsgameodds.com")) return new Response(JSON.stringify({ success: true, data: [{ id: "event-1" }] }), { status: 200 });
  if (target.includes("api-web.nhle.com")) return new Response(JSON.stringify({ games: [{ id: 1 }] }), { status: 200 });
  if (target.includes("api.github.com")) return new Response(null, { status: 204 });
  throw new Error("Unexpected fetch " + target);
};

const kv = new Map();
const GARDIENS = {
  async get(k) { return kv.get(k) || null; },
  async put(k, v) { kv.set(k, String(v)); },
};
const env = { SGO_API_KEY: "TEST-SGO", GITHUB_PAT: "TEST-GH", GARDIENS };
const tmp = path.join(os.tmpdir(), "nhl-pro-api-test.mjs");
fs.copyFileSync(path.join(__dirname, "worker/api.js"), tmp);

(async () => {
  const worker = (await import("file://" + tmp)).default;
  const health = await worker.fetch(new Request("https://api.example/healthz"), env);
  const h = await health.json();
  assert.equal(health.status, 200);
  assert.equal(h.service, "nhl-pro-api");
  assert.equal(h.sgoApiKeyConfigured, true);
  assert.equal(h.githubDispatchConfigured, true);
  assert.equal(h.refreshRateLimitConfigured, true);
  console.log("PASS API health");

  const badDate = await worker.fetch(new Request("https://api.example/live?date=not-a-date"), env);
  assert.equal(badDate.status, 400);
  const live = await worker.fetch(new Request("https://api.example/live?date=2026-12-31"), env);
  assert.equal(live.status, 200);
  assert.equal((await live.json()).games.length, 1);
  console.log("PASS NHL live proxy and date validation");

  const odds = await worker.fetch(new Request("https://api.example/odds"), env);
  const o = await odds.json();
  assert.equal(odds.status, 200);
  assert.equal(o.success, true);
  assert.equal(o.events.length, 1);
  console.log("PASS SportsGameOdds proxy");

  const denied = await worker.fetch(new Request("https://api.example/refresh", { headers: { Origin: "https://evil.example" } }), env);
  assert.equal(denied.status, 403);
  const refresh = await worker.fetch(new Request("https://api.example/refresh", { headers: { Origin: "https://refonte-apple-sports-pages.nhl-pro-site.pages.dev" } }), env);
  assert.equal(refresh.status, 202);
  assert.ok(calls.some(x => x.target.includes("api.github.com")));
  const limited = await worker.fetch(new Request("https://api.example/refresh", { headers: { Origin: "https://refonte-apple-sports-pages.nhl-pro-site.pages.dev" } }), env);
  assert.equal(limited.status, 429);
  console.log("PASS refresh origin, GitHub dispatch and one-hour rate limit");

  console.log("NHL PRO API: 4/4 test groups passed");
})().catch(e => { console.error(e); process.exit(1); });
