const fs=require("fs");
const source=fs.readFileSync("worker/api.js","utf8");
const match=source.match(/const DATA = "([^"]+)";/);
if(!match) throw new Error("NHL PRO API data URL not found");
if(match[1]!=="https://refonte-apple-sports-pages.nhl-pro-site.pages.dev")
  throw new Error("API Worker reads a different data host: "+match[1]);
if(match[1].includes("github.io")) throw new Error("API Worker still points at legacy GitHub Pages");
if(source.includes("api.telegram.org") || source.includes("scheduled("))
  throw new Error("Retired Telegram bot or cron code remains in the API Worker");
console.log("NHL PRO API data source and Telegram-free entrypoint PASS");
