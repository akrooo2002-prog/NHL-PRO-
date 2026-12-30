const fs=require("fs");
const source=fs.readFileSync("worker/telegram.js","utf8");
const match=source.match(/const DATA = "([^"]+)";/);
if(!match) throw new Error("Worker DATA URL not found");
if(match[1]!=="https://refonte-apple-sports-pages.nhl-pro-site.pages.dev")
  throw new Error("Worker reads a different data host: "+match[1]);
if(match[1].includes("github.io")) throw new Error("Worker still points at legacy GitHub Pages");
console.log("Worker data source matches production Cloudflare Pages");
