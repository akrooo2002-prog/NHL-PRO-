/* SportsGameOdds server-side proxy.
   Set SGO_API_KEY in Netlify environment variables. Never expose the key to the browser. */
let cache = { at: 0, payload: null };
const headers = { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };
const reply = (statusCode, body) => ({ statusCode, headers, body: JSON.stringify(body) });
exports.handler = async () => {
  const key = process.env.SGO_API_KEY;
  if (!key) return reply(200, { configured: false, success: false, error: "SGO_API_KEY absent" });
  if (cache.payload && Date.now() - cache.at < 10 * 60 * 1000)
    return reply(200, { ...cache.payload, cached: true });
  try {
    const url = "https://api.sportsgameodds.com/v2/events?leagueID=NHL&oddsAvailable=true&includeAltLines=false&limit=50";
    const response = await fetch(url, {
      headers: { "X-Api-Key": key, "Accept": "application/json" },
      signal: AbortSignal.timeout(15000),
    });
    const raw = await response.text();
    let data;
    try { data = JSON.parse(raw); } catch (_) {
      return reply(502, { configured: true, success: false, error: "Réponse SportsGameOdds illisible" });
    }
    if (!response.ok || data.success === false) {
      return reply(response.status || 502, {
        configured: true, success: false,
        error: response.status === 401 || response.status === 403
          ? "Clé SportsGameOdds refusée. Vérifie SGO_API_KEY."
          : response.status === 429
            ? "Quota SportsGameOdds atteint. Réessaie après la remise à zéro."
            : "SportsGameOdds a refusé la requête.",
      });
    }
    cache = { at: Date.now(), payload: {
      configured: true, success: true, events: Array.isArray(data.data) ? data.data : [],
      fetchedAt: new Date().toISOString(), nextCursor: data.nextCursor || null,
    }};
    return reply(200, cache.payload);
  } catch (_) {
    return reply(502, { configured: true, success: false, error: "Service de cotes temporairement injoignable." });
  }
};
