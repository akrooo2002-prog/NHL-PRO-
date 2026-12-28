// Cloudflare Pages : gardiens du jour lus en direct sur Daily Faceoff.
// Seul le statut « Confirmed » vaut confirmation (même règle que fetch_pronos.py).
const SOURCE = "https://www.dailyfaceoff.com/starting-goalies";
const EQUIPES = {
  anaheimducks: "ANA", bostonbruins: "BOS", buffalosabres: "BUF", calgaryflames: "CGY",
  carolinahurricanes: "CAR", chicagoblackhawks: "CHI", coloradoavalanche: "COL",
  columbusbluejackets: "CBJ", dallasstars: "DAL", detroitredwings: "DET", edmontonoilers: "EDM",
  floridapanthers: "FLA", losangeleskings: "LAK", minnesotawild: "MIN", montrealcanadiens: "MTL",
  nashvillepredators: "NSH", newjerseydevils: "NJD", newyorkislanders: "NYI", newyorkrangers: "NYR",
  ottawasenators: "OTT", philadelphiaflyers: "PHI", pittsburghpenguins: "PIT", sanjosesharks: "SJS",
  seattlekraken: "SEA", stlouisblues: "STL", tampabaylightning: "TBL", torontomapleleafs: "TOR",
  utahmammoth: "UTA", vancouvercanucks: "VAN", vegasgoldenknights: "VGK",
  washingtoncapitals: "WSH", winnipegjets: "WPG",
};
const simple = s => String(s || "").normalize("NFD").replace(/[^a-zA-Z]/g, "").toLowerCase();

export function lire(html) {
  const m = html.match(/<script id="__NEXT_DATA__" type="application\/json"[^>]*>([\s\S]*?)<\/script>/);
  if (!m) throw new Error("page illisible");
  const lignes = JSON.parse(m[1])?.props?.pageProps?.data || [];
  const cote = (l, c) => l[c + "GoalieName"]
    ? { nom: l[c + "GoalieName"], confirme: simple(l[c + "NewsStrengthName"]) === "confirmed" }
    : null;
  return lignes.map(l => ({
    date: l.date,
    home: EQUIPES[simple(l.homeTeamName)],
    away: EQUIPES[simple(l.awayTeamName)],
    gk: { home: cote(l, "home"), away: cote(l, "away") },
  })).filter(x => x.date && x.home && x.away);
}

const repondre = (corps, statut, cache) => new Response(JSON.stringify(corps), {
  status: statut,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": cache },
});

export async function onRequestGet() {
  try {
    const r = await fetch(SOURCE, {
      headers: {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        Accept: "text/html",
      },
      cf: { cacheTtl: 300, cacheEverything: true },
    });
    if (!r.ok) throw new Error("source HTTP " + r.status);
    return repondre({ lu: new Date().toISOString(), matchs: lire(await r.text()) }, 200,
      "public, max-age=300");
  } catch (e) {
    return repondre({ erreur: String(e.message || e) }, 502, "no-store");
  }
}
