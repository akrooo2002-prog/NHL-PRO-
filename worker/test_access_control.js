const fs=require("fs"),vm=require("vm"),assert=require("assert");
const src=fs.readFileSync("worker/telegram.js","utf8");
const start=src.indexOf("const OWNER =");
const end=src.indexOf("// Cloudflare attend",start);
if(start<0||end<0) throw new Error("Telegram owner allowlist block not found");
const context={ENV:{}};
vm.createContext(context);
vm.runInContext(src.slice(start,end)+";globalThis.allowed=autorise;",context);
assert.strictEqual(context.allowed("123"),false,"missing owner allowlist must deny everyone");
context.ENV.TELEGRAM_OWNER_ID="123, 456";
assert.strictEqual(context.allowed("123"),true,"configured owner must be allowed");
assert.strictEqual(context.allowed("456"),true,"second configured owner must be allowed");
assert.strictEqual(context.allowed("789"),false,"unlisted user must be denied");
console.log("Telegram owner allowlist fail-closed PASS");

if(!src.includes('if (origin !== DATA)'))
  throw new Error("refresh endpoint must reject requests outside the production site origin");
if(!src.includes('get("cron:refresh")') || !src.includes("2 * 3600000"))
  throw new Error("refresh endpoint must share a two-hour KV cooldown with the cron");
if(!src.includes("ownerAllowlistConfigured") || !src.includes("githubDispatchConfigured") || !src.includes("refreshRateLimitConfigured"))
  throw new Error("health endpoint must expose non-secret configuration status");

if(!src.includes('if (!SECRET() || sec !== SECRET())'))
  throw new Error("Telegram webhook must reject requests without a configured secret");
if(!src.includes("webhookSecretConfigured"))
  throw new Error("health endpoint must report webhook secret configuration");
if(!src.includes('ENV.GARDIENS.put("maj:site"'))
  throw new Error("manual refresh must persist its one-hour cooldown");
if(!src.includes("sgoApiKeyConfigured"))
  throw new Error("health endpoint must report SGO API key configuration without exposing it");
