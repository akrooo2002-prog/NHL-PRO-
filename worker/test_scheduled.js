const fs=require("fs");
const worker=fs.readFileSync("worker/telegram.js","utf8");
const config=fs.readFileSync("worker/wrangler.toml","utf8");
const checks=[
 ["Cloudflare scheduled handler exists",/async scheduled\(event, env\)/.test(worker)],
 ["Paris timezone is explicit",/timeZone: "Europe\/Paris"/.test(worker)],
 ["daily window is 09:00 Paris",/part\.hour === "09"/.test(worker)],
 ["daily delivery has a KV idempotency key",/telegram:daily-brief:/.test(worker)],
 ["daily recap is sent before picks",/BILAN DE LA VEILLE[\s\S]*await envoie\(chat, picks\)/.test(worker)],
 ["daily goalie status is sent with the picks",/const gardiens = await fluxGardien\("", d\)[\s\S]*await envoie\(chat, gardiens\)/.test(worker)],
 ["recap uses the previous completed NHL slate date",/const recapDate = dates\(d\)\.filter\(x => x < utcToday\)\.pop\(\) \|\| decJour\(targetDate, -1\)[\s\S]*bilanJour\(recapDate\)/.test(worker)],
 ["validated site publication is dispatched",/inputs: \{ deploy: true \}/.test(worker)],
 ["refresh dispatch is throttled to one hour",/Date\\.now\\(\\) - last >= 3600000/.test(worker)],
 ["Worker cron runs every 15 minutes",/crons = \["\*\/15 \* \* \* \*"\]/.test(config)],
 ["GitHub token fallback is supported",/ENV\.GITHUB_PAT \|\| ENV\.GITHUB_TOKEN/.test(worker)]
];
let failures=0;
for(const [label,pass] of checks){console.log((pass?"PASS ":"FAIL ")+label);if(!pass)failures++;}
if(failures)process.exit(1);
console.log("Telegram scheduled automation: "+checks.length+"/"+checks.length+" checks passed");
