// Cloudflare Pages : compositions probables lues en direct sur Daily Faceoff.
// GET /api/compos?eq=CGY,SJS
const SLUGS = {
  ANA: "anaheim-ducks", BOS: "boston-bruins", BUF: "buffalo-sabres", CGY: "calgary-flames",
  CAR: "carolina-hurricanes", CHI: "chicago-blackhawks", COL: "colorado-avalanche",
  CBJ: "columbus-blue-jackets", DAL: "dallas-stars", DET: "detroit-red-wings", EDM: "edmonton-oilers",
  FLA: "florida-panthers", LAK: "los-angeles-kings", MIN: "minnesota-wild", MTL: "montreal-canadiens",
  NSH: "nashville-predators", NJD: "new-jersey-devils", NYI: "new-york-islanders",
  NYR: "new-york-rangers", OTT: "ottawa-senators", PHI: "philadelphia-flyers",
  PIT: "pittsburgh-penguins", SJS: "san-jose-sharks", SEA: "seattle-kraken", STL: "st-louis-blues",
  TBL: "tampa-bay-lightning", TOR: "toronto-maple-leafs", UTA: "utah-mammoth",
  VAN: "vancouver-canucks", VGK: "vegas-golden-knights", WSH: "washington-capitals",
  WPG: "winnipeg-jets",
};

export function lire(html) {
  const m = html.match(/<script id="__NEXT_DATA__" type="application\/json"[^>]*>([\s\S]*?)<\/script>/);
  if (!m) throw new Error("page illisible");
  const c = JSON.parse(m[1])?.props?.pageProps?.combinations;
  if (!c || !Array.isArray(c.players)) throw new Error("composition absente");
  const joueurs = {};
  for (const p of c.players) {
    if (!p.name) continue;
    const j = joueurs[p.name] = joueurs[p.name] || { n: p.name };
    const g = String(p.groupIdentifier || "");
    if (p.categoryIdentifier === "ev" && /^[fd]\d$/.test(g)) j.l = (g[0] === "f" ? "L" : "D") + g[1];
    if (p.categoryIdentifier === "pp" && /^pp\d$/.test(g)) j.pp = Number(g[2]);
    if (g === "ir" || p.injuryStatus === "ir" || p.injuryStatus === "out") j.blesse = true;
    if (p.gameTimeDecision || p.injuryStatus === "dtd") j.doute = true;
  }
  const liste = Object.values(joueurs).map(({ blesse, ...j }) =>
    blesse && !j.l ? { ...j, out: true } : blesse ? { ...j, doute: true } : j);
  return { maj: c.updatedAt || null, joueurs: liste };
}

const repondre = (corps, statut, cache) => new Response(JSON.stringify(corps), {
  status: statut,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": cache },
});

export async function onRequestGet({ request }) {
  const demande = (new URL(request.url).searchParams.get("eq") || "").toUpperCase().split(",");
  const abbrs = [...new Set(demande)].filter(a => Object.hasOwn(SLUGS, a));
  if (!abbrs.length) return repondre({ erreur: "aucune équipe" }, 400, "no-store");
  const equipes = {};
  await Promise.all(abbrs.map(async a => {
    try {
      const r = await fetch(`https://www.dailyfaceoff.com/teams/${SLUGS[a]}/line-combinations`, {
        headers: {
          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
          Accept: "text/html",
        },
        cf: { cacheTtl: 300, cacheEverything: true },
      });
      if (r.ok) equipes[a] = lire(await r.text());
    } catch (e) { /* une équipe illisible ne bloque pas les autres */ }
  }));
  if (!Object.keys(equipes).length) return repondre({ erreur: "source indisponible" }, 502, "no-store");
  return repondre({ lu: new Date().toISOString(), equipes }, 200, "public, max-age=300");
}
