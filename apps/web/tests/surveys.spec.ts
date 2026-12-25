import {test,expect} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("operator saves and activates a bilingual survey version",async({browser,baseURL})=>{
 test.setTimeout(100000);
 const cwd=path.resolve("../api");
 const fixture=spawn(process.env.YEP_TEST_PYTHON??path.join(cwd,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python"),["tests/admissions/browser_fixture.py"],{cwd,env:{...process.env,PYTHONPATH:cwd},stdio:["pipe","pipe","pipe"]});
 const ctx=await browser.newContext({baseURL});
 try {
 const cfg=await new Promise<{port:number;staff:string}>((res,rej)=>{fixture.once("error",rej);fixture.once("exit",c=>rej(Error(String(c))));createInterface({input:fixture.stdout}).once("line",s=>res(JSON.parse(s)))});
 await ctx.addCookies([{name:"yep_session",value:cfg.staff,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
 await ctx.route("**/api/v1/**",r=>{const u=new URL(r.request().url());u.port=String(cfg.port);u.hostname="127.0.0.1";return r.continue({url:u.toString()})});
 const p=await ctx.newPage();await p.goto("/en/surveys");
 await p.getByRole("button",{name:"End of term",exact:true}).click();
 await p.getByRole("button",{name:"Save new draft version"}).click();
 await p.locator("summary").filter({hasText:"End of term · v1 · draft"}).click();
 await p.getByRole("button",{name:"Activate version"}).click();
 await expect(p.locator("summary").filter({hasText:"End of term · v1 · active"})).toBeVisible();
 } finally {await ctx.unrouteAll({behavior:"wait"});await ctx.close();fixture.stdin.end("\n")}
});
