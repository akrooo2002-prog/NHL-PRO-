// Regression tests for the SportsGameOdds route in the NHL PRO API Worker.
const fs = require("fs");
const path = require("path");
const os = require("os");
const { pathToFileURL } = require("url");

const cache = new Map();
global.caches = { default: {
  async match(k) { return cache.get(k.url)?.clone() || undefined; },
  async put(k, v) { cache.set(k.url, v.clone()); },
}};
let calls = 0, lastHeaders = null, mode = "ok";
global.fetch = async (url, opts = {}) => {
  calls++; lastHeaders = opts.headers || {};
  if (mode === "unauthorized") return new Response(JSON.stringify({ success:false, error:"bad key" }), {status:401});
  if (mode === "network") throw new Error("offline");
  return new Response(JSON.stringify({ success:true, data:[{eventID:"NHL_TEST",odds:{}}], nextCursor:null }), {status:200});
};

(async () => {
  const src = fs.readFileSync(path.join(__dirname, "api.js"), "utf8");
  const tmp = path.join(os.tmpdir(), "nhl-worker-odds-test.mjs");
  fs.writeFileSync(tmp, src);
  const worker = (await import(pathToFileURL(tmp).href + "?test=" + Date.now())).default;
  const call = (env = {}, route = "/odds") => worker.fetch(new Request("https://worker.test" + route, {headers:{Origin:"https://nhl-pronos-pro.netlify.app"}}), env);
  let r = await call({});
  let d = await r.json();
  if (r.status !== 503 || d.configured !== false) throw new Error("Missing secret must fail closed");

  r = await call({SGO_API_KEY:"TEST_SECRET"});
  d = await r.json();
  if (r.status !== 200 || !d.success || d.events.length !== 1) throw new Error("Successful API response not passed through");
  if (lastHeaders["X-Api-Key"] !== "TEST_SECRET") throw new Error("API key header missing");
  if (JSON.stringify(d).includes("TEST_SECRET")) throw new Error("Secret leaked in response");

  const n = calls;
  r = await call({SGO_API_KEY:"TEST_SECRET"});
  d = await r.json();
  if (!d.cached || calls !== n) throw new Error("Cloudflare cache not used");

  cache.clear(); mode = "unauthorized";
  r = await call({SGO_API_KEY:"TEST_SECRET"});
  d = await r.json();
  if (r.status !== 401 || d.success !== false || !/refusée/.test(d.error)) throw new Error("401 not handled");

  cache.clear(); mode = "network";
  r = await call({SGO_API_KEY:"TEST_SECRET"});
  d = await r.json();
  if (r.status !== 502 || d.success !== false) throw new Error("Network failure not handled");

  r = await call({}, "/healthz");
  d = await r.json();
  if (r.status !== 200 || d.ok !== true) throw new Error("Existing health route regressed");
  console.log("SportsGameOdds Worker: 6/6 tests passed");
})().catch(e => { console.error(e); process.exit(1); });
