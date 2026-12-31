// NHL PRO public API Worker — no Telegram bot or scheduled messaging.
const DATA = "https://refonte-apple-sports-pages.nhl-pro-site.pages.dev";
const CORS = {
  "Access-Control-Allow-Origin": DATA,
  "Access-Control-Allow-Methods": "GET, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
  "Access-Control-Max-Age": "86400",
  "Vary": "Origin",
};
const json = (body, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json; charset=utf-8", ...CORS },
});
const validDate = (d) => /^\\d{4}-\\d{2}-\\d{2}$/.test(d)
  && !isNaN(Date.parse(d + "T00:00:00Z"))
  && new Date(d + "T00:00:00Z").toISOString().slice(0, 10) === d;

async function live(date) {
  if (!validDate(date)) return json({ error: "date invalide (AAAA-MM-JJ)" }, 400);
  const target = "https://api-web.nhle.com/v1/score/" + date;
  const key = new Request(target, { method: "GET" });
  const hit = await caches.default.match(key);
  if (hit) return new Response(await hit.text(), {
    status: 200, headers: { "Content-Type": "application/json; charset=utf-8", "X-Cache": "HIT", ...CORS },
  });
  let upstream;
  try {
    upstream = await fetch(target, { headers: { "Accept": "application/json", "User-Agent": "NHL-PRO/1.0" } });
  } catch (_) { return json({ error: "API NHL injoignable" }, 502); }
  const body = await upstream.text();
  if (!upstream.ok) return json({ error: "API NHL a refusé la requête", code: upstream.status }, upstream.status);
  await caches.default.put(key, new Response(body, {
    headers: { "Content-Type": "application/json", "Cache-Control": "max-age=20" },
  }));
  return new Response(body, { status: 200, headers: { "Content-Type": "application/json; charset=utf-8", "X-Cache": "MISS", ...CORS } });
}

async function odds(env) {
  if (!env.SGO_API_KEY) return json({ configured: false, success: false, error: "SGO_API_KEY absent sur le Worker" }, 503);
  const cacheKey = new Request("https://nhl-odds-cache.internal/v1/events", { method: "GET" });
  const cached = await caches.default.match(cacheKey);
  if (cached) return json({ ...(await cached.json()), cached: true });
  const target = "https://api.sportsgameodds.com/v2/events?leagueID=NHL&oddsAvailable=true&includeAltLines=false&limit=50";
  let upstream;
  try {
    upstream = await fetch(target, { headers: { "X-Api-Key": env.SGO_API_KEY, "Accept": "application/json" }, signal: AbortSignal.timeout(15000) });
  } catch (_) { return json({ configured: true, success: false, error: "SportsGameOdds injoignable" }, 502); }
  let data;
  try { data = await upstream.json(); }
  catch (_) { return json({ configured: true, success: false, error: "Réponse SportsGameOdds illisible" }, 502); }
  if (!upstream.ok || data.success === false) {
    const status = upstream.status || 502;
    const error = status === 401 || status === 403 ? "Clé SportsGameOdds refusée ou inactive"
      : status === 429 ? "Quota SportsGameOdds atteint" : "SportsGameOdds a refusé la requête";
    return json({ configured: true, success: false, error, upstreamStatus: status }, status);
  }
  const payload = { configured: true, success: true, events: Array.isArray(data.data) ? data.data : [], fetchedAt: new Date().toISOString(), nextCursor: data.nextCursor || null };
  await caches.default.put(cacheKey, new Response(JSON.stringify(payload), {
    headers: { "Content-Type": "application/json", "Cache-Control": "max-age=300" },
  }));
  return json(payload);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const route = url.pathname.replace(/\\/+$/, "") || "/";
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    if (route === "/healthz" && request.method === "GET") return json({
      ok: true, service: "nhl-pro-api", githubDispatchConfigured: !!(env.GITHUB_PAT || env.GITHUB_TOKEN),
      refreshRateLimitConfigured: !!env.GARDIENS, sgoApiKeyConfigured: !!env.SGO_API_KEY,
      dataSource: DATA, ts: new Date().toISOString(),
    });
    if (route === "/live" && request.method === "GET") {
      const date = url.searchParams.get("date") || new Date().toISOString().slice(0, 10);
      return live(date);
    }
    if (route === "/odds" && request.method === "GET") return odds(env);
    if (route === "/refresh" && request.method === "GET") {
      if ((request.headers.get("Origin") || "") !== DATA) return json({ error: "origine non autorisée" }, 403);
      if (!env.GARDIENS) return json({ error: "limiteur KV indisponible" }, 503);
      const last = await env.GARDIENS.get("maj:site");
      if (last && Date.now() - Number(last) < 3600000)
        return json({ error: "Une actualisation a déjà été lancée dans la dernière heure. Le site se met à jour automatiquement." }, 429);
      const token = env.GITHUB_PAT || env.GITHUB_TOKEN;
      if (!token) return json({ error: "GITHUB_PAT/GITHUB_TOKEN absent sur le Worker" }, 501);
      let gh;
      try {
        gh = await fetch("https://api.github.com/repos/akrooo2002-prog/NHL-PRO-/actions/workflows/refresh.yml/dispatches", {
          method: "POST", headers: { Authorization: "Bearer " + token, Accept: "application/vnd.github+json",
            "User-Agent": "nhl-pro-api", "X-GitHub-Api-Version": "2022-11-28" },
          body: JSON.stringify({ ref: "main", inputs: { deploy: true } }),
        });
      } catch (_) { return json({ error: "GitHub injoignable" }, 502); }
      if (gh.status === 204) {
        await env.GARDIENS.put("maj:site", String(Date.now()), { expirationTtl: 10800 });
        return json({ etat: "lance", detail: "Régénération GitHub Actions lancée." }, 202);
      }
      return json({ error: "GitHub a refusé", code: gh.status, detail: (await gh.text()).slice(0, 300) }, gh.status);
    }
    return json({ ok: true, service: "nhl-pro-api" });
  },
};
