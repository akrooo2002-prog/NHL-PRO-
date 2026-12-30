const fs=require("fs"),vm=require("vm");
const html=fs.readFileSync("app.html","utf8");
const start=html.indexOf("function cotesWinamaxPour(");
if(start<0) throw new Error("Winamax UI lookup function missing");
let depth=0,end=-1,opened=false;
for(let i=html.indexOf("{",start);i<html.length;i++){
 if(html[i]==="{"){depth++;opened=true;}
 else if(html[i]==="}"){depth--;if(opened&&depth===0){end=i+1;break;}}
}
if(end<0) throw new Error("Cannot isolate Winamax UI function");
const context={S:{winamax:{outcomes:[
 {match_id:"72910124",player:"Matthew Schaefer",target:"1 point ou plus",odds:1.42,available:true},
 {match_id:"72910124",player:"Matthew Schaefer",target:"1 passe ou plus",odds:1.85,available:true},
 {match_id:"72910125",player:"Matthew Schaefer",target:"1 point ou plus",odds:1.5,available:true}
]}}};
vm.createContext(context);
vm.runInContext(html.slice(start,end)+";globalThis.lookup=cotesWinamaxPour;",context);
const exact=context.lookup("Matthew Schaefer","72910124",["Matthew Schaefer"]);
if(exact.length!==2 || !exact.some(x=>x.target==="1 point ou plus"&&x.odds===1.42)) throw new Error("Exact match odds not resolved");
const saved=context.S.winamax.outcomes;
context.S.winamax.outcomes=[{match_id:"72910124",player:"Schaefer",target:"1 point ou plus",odds:1.42,available:true}];
const surname=context.lookup("Matthew Schaefer","72910124",["Matthew Schaefer"]);
if(surname.length!==1) throw new Error("Unique surname lookup failed");
context.S.winamax.outcomes=saved;
const wrongMatch=context.lookup("Matthew Schaefer","72910126",["Matthew Schaefer"]);
if(wrongMatch.length!==0) throw new Error("Cross-match odds leak");
if(!html.includes('wx.collection_status==="stale"') || !html.includes("cotes Winamax en cache")) throw new Error("stale Winamax snapshot is not visibly flagged");
console.log("Winamax UI player/points odds lookup + stale-state warning PASS");
