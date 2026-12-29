// La lecture des compositions, puis le remplacement d'un joueur absent dans un ticket.
import assert from "node:assert";
import { readFileSync } from "node:fs";
import { lire } from "./functions/api/compos.js";

const page = c => `<script id="__NEXT_DATA__" type="application/json">${JSON.stringify({ props: { pageProps: { combinations: c } } })}</script>`;
const j = (name, cat, grp, plus = {}) => ({ name, categoryIdentifier: cat, groupIdentifier: grp, ...plus });
const c = lire(page({ updatedAt: "2026-12-28T19:00:00Z", players: [
  j("A Un", "ev", "f1"), j("A Un", "pp", "pp1"), j("B Deux", "oi", "ir", { injuryStatus: "ir" }),
  j("C Trois", "ev", "d2", { gameTimeDecision: true })] }));
assert.deepStrictEqual(c.joueurs.find(x => x.n === "A Un"), { n: "A Un", l: "L1", pp: 1 });
assert.strictEqual(c.joueurs.find(x => x.n === "B Deux").out, true);
assert.strictEqual(c.joueurs.find(x => x.n === "C Trois").doute, true);
assert.throws(() => lire("<html></html>"));

// les fonctions du site, extraites d'app.html
const app = readFileSync("app.html", "utf8");
const bloc = app.slice(app.indexOf("const nomColle"), app.indexOf("if(typeof window", app.indexOf("function corriger")));
const debut = new Date(Date.now() + 3600000).toISOString();
const joueur = (id, name, prob) => ({ id, name, abbr: "CGY", flags: [], pointeur: { rank: id, prob } });
const players = [joueur(1, "Jean Absent", 0.6), joueur(2, "Paul Present", 0.5), joueur(3, "Max Libre", 0.4)];
const game = { id: 9, home: "CGY", away: "SJS", startUtc: debut, players };
const ligne = ["Paul Present", "Max Libre", ...Array.from({ length: 16 }, (_, i) => "X " + i)].map(n => ({ n, l: "L1" }));
const S = { d: { games: [game] }, complets: {}, compos: { equipes: { CGY: { maj: new Date().toISOString(), joueurs: ligne } } } };
const f = new Function("S", "isAbsent", "nomSimple", "esc", "render",
  bloc + "return {compoDe,corriger,indispo};")(S, () => false,
  s => String(s).normalize("NFD").replace(/[^a-zA-Z ]/g, "").toLowerCase().trim(), s => s, () => {});
assert.strictEqual(f.compoDe(game, players[0]).out, true);
assert.strictEqual(f.indispo(9, 2), false);
const t = f.corriger({ prob: 0.3, note: "", legs: [
  { mk: "pointeur", pids: [1], gid: 9, nom: "Jean Absent marque un point" },
  { mk: "pointeur", pids: [2], gid: 9, nom: "Paul Present marque un point" }] });
assert.strictEqual(t.legs[0].nom, "Max Libre marque un point");
assert.ok(Math.abs(t.prob - 0.3 * 0.4 / 0.6) < 1e-9);
S.compos.equipes.CGY.maj = "2020-01-01T00:00:00Z";
assert.strictEqual(f.compoDe(game, players[0]), null, "une vieille compo ne retire personne");
console.log("test_compos : tout est OK");
