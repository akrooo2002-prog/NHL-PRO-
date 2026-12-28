// La lecture en direct des gardiens : mêmes règles que la collecte Python.
import assert from "node:assert";
import { lire } from "./functions/api/gardiens.js";

const page = data => `<script id="__NEXT_DATA__" type="application/json">${JSON.stringify({ props: { pageProps: { data } } })}</script>`;
const [m] = lire(page([{ date: "2026-12-27", homeTeamName: "Montréal Canadiens",
  awayTeamName: "St. Louis Blues", homeGoalieName: "A B", homeNewsStrengthName: "Confirmed",
  awayGoalieName: "C D", awayNewsStrengthName: "Likely" }]));
assert.deepStrictEqual([m.home, m.away], ["MTL", "STL"]);
assert.strictEqual(m.gk.home.confirme, true);
assert.strictEqual(m.gk.away.confirme, false, "« Likely » n'est pas une confirmation");
assert.throws(() => lire("<html></html>"));
console.log("test_gardiens : tout est OK");
