import {test,expect} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("owner queues an announcement and the guardian reads it and replies privately",async({browser,baseURL})=>{
 test.setTimeout(120000);
 const cwd=path.resolve("../api"),fixture=spawn(process.env.YEP_TEST_PYTHON??path.join(cwd,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python"),["tests/admissions/browser_fixture.py","--comms"],{cwd,env:{...process.env,PYTHONPATH:cwd},stdio:["pipe","pipe","pipe"]});
 const ctx=await browser.newContext({baseURL});
 try{
 const cfg=await new Promise<{port:number;staff:string;guardian:string}>((res,rej)=>{fixture.once("error",rej);fixture.once("exit",c=>rej(Error(String(c))));createInterface({input:fixture.stdout}).once("line",s=>res(JSON.parse(s)))});
 const login=async(token:string)=>ctx.addCookies([{name:"yep_session",value:token,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
 await ctx.route("**/api/v1/**",r=>{const u=new URL(r.request().url());u.port=String(cfg.port);u.hostname="127.0.0.1";return r.continue({url:u.toString()})});
 await login(cfg.staff);const p=await ctx.newPage();await p.goto("/en/communications");
 await p.locator("summary",{hasText:"Announcements"}).click();
 await p.getByRole("button",{name:"Preview recipient count"}).click();await expect(p.locator("output")).toHaveText("1 recipients");
 await p.locator("[name=title_en]").fill("Demo announcement");await p.locator("[name=title_sq]").fill("Njoftim");await p.locator("textarea:visible[name=body_en]").fill("Demo body");await p.locator("textarea:visible[name=body_sq]").fill("Shembull");await p.getByRole("button",{name:"Save announcement"}).click();await p.getByRole("button",{name:"Send now"}).click();await expect(p.locator("article",{hasText:"Demo announcement"})).toContainText("sent");
 await login(cfg.guardian);await p.reload();await expect(p.getByText("Demo body",{exact:true})).toBeVisible();await p.locator("summary",{hasText:"Start a conversation"}).click();
 await expect(p.locator("[name=recipient_id] option")).toHaveCount(1);await p.getByLabel("Subject",{exact:true}).fill("Demo thread");await p.getByRole("button",{name:"Create conversation"}).click();await p.locator("textarea[name=body]").fill("Private demo");await p.getByRole("button",{name:"Send message"}).click();await expect(p.getByText("Private demo",{exact:true})).toBeVisible();
 }finally{await ctx.unrouteAll({behavior:"wait"});await ctx.close();fixture.stdin.end("\n")}
});
