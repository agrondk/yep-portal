import {test,expect} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("operator previews and confirms a historical location",async({browser,baseURL})=>{
 test.setTimeout(100000);
 const cwd=path.resolve("../api");
 const fixture=spawn(process.env.YEP_TEST_PYTHON??path.join(cwd,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python"),["tests/admissions/browser_fixture.py"],{cwd,env:{...process.env,PYTHONPATH:cwd},stdio:["pipe","pipe","pipe"]});
 const ctx=await browser.newContext({baseURL});
 try {
 const cfg=await new Promise<{port:number;staff:string}>((res,rej)=>{fixture.once("error",rej);fixture.once("exit",c=>rej(Error(String(c))));createInterface({input:fixture.stdout}).once("line",s=>res(JSON.parse(s)))});
 await ctx.addCookies([{name:"yep_session",value:cfg.staff,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
 await ctx.route("**/api/v1/**",r=>{const u=new URL(r.request().url());u.port=String(cfg.port);u.hostname="127.0.0.1";return r.continue({url:u.toString()})});
 const p=await ctx.newPage();await p.goto("/en/imports");
 await p.getByLabel("Import files").setInputFiles({name:"synthetic.csv",mimeType:"text/csv",buffer:Buffer.from("source_key,name,type\nsynthetic-playwright,Synthetic venue,center\n")});
 await p.getByRole("button",{name:"Upload for review"}).click();
 await p.getByRole("button",{name:"Save mapping and preview"}).click();
 await expect(p.getByRole("cell",{name:"valid",exact:true})).toBeVisible();
 await p.getByLabel("I reviewed this batch.").check();
 await p.getByRole("button",{name:"Confirm import"}).click();
 await expect(p.getByRole("cell",{name:"committed",exact:true})).toBeVisible();
 } finally {await ctx.unrouteAll({behavior:"wait"});await ctx.close();fixture.stdin.end("\n")}
});
