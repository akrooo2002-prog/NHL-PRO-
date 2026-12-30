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

if(!src.includes('if (!ENV.REFRESH_TOKEN || caller !== ENV.REFRESH_TOKEN)'))
  throw new Error("refresh endpoint must fail closed when REFRESH_TOKEN is missing");
if(!src.includes("ownerAllowlistConfigured") || !src.includes("refreshTokenConfigured"))
  throw new Error("health endpoint must expose non-secret configuration status");
