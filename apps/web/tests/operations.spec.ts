import {test,expect} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("operator registers stock and finance creates a supplier bill",async({browser,baseURL})=>{
 test.setTimeout(100000);
 const cwd=path.resolve("../api"),fixture=spawn(process.env.YEP_TEST_PYTHON??path.join(cwd,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python"),["tests/admissions/browser_fixture.py"],{cwd,env:{...process.env,PYTHONPATH:cwd},stdio:["pipe","pipe","pipe"]});
 const ctx=await browser.newContext({baseURL});
 try{
 const cfg=await new Promise<{port:number;staff:string}>((res,rej)=>{fixture.once("error",rej);fixture.once("exit",c=>rej(Error(String(c))));createInterface({input:fixture.stdout}).once("line",s=>res(JSON.parse(s)))});
 await ctx.addCookies([{name:"yep_session",value:cfg.staff,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
 await ctx.route("**/api/v1/**",r=>{const u=new URL(r.request().url());u.port=String(cfg.port);u.hostname="127.0.0.1";return r.continue({url:u.toString()})});
 const p=await ctx.newPage();await p.goto("/en/inventory");
 async function section(name:string){await p.locator("summary").filter({hasText:name}).first().click();return p.locator("details").filter({has:p.locator("summary",{hasText:name})}).first().locator("form").first()}
 let f=await section("Create category");await f.locator("[name=name]").fill("Parts");const saved=p.waitForResponse(r=>r.url().includes("/inventory/categories?")&&r.request().method()==="POST");await f.getByRole("button").click();const response=await saved;expect(response.ok(),await response.text()).toBeTruthy();
 f=await section("Create item");await expect(f.locator("option",{hasText:"Parts"})).toHaveCount(1);await f.locator("[name=name]").fill("Batteries");await f.locator("[name=sku]").fill("CELL");await f.getByRole("button").click();
 f=await section("Post movement");await expect(f.locator("option",{hasText:"Batteries"})).toHaveCount(1);await f.locator("[name=qty]").fill("6");await f.locator("[name=reason]").fill("Demo opening");await f.getByRole("button").click();await expect(p.locator("article").filter({hasText:"CELL · Batteries"}).first()).toContainText(": 6");
 await p.goto("/en/expenses");f=await section("New supplier");await f.locator("[name=display_name]").fill("Test Electric");await f.getByRole("button").click();
 f=await section("New bill or claim");await expect(f.locator("option",{hasText:"Test Electric"})).toHaveCount(1);await f.locator("[name=cat0]").selectOption({label:"Electricity"});await f.locator("[name=desc0]").fill("Test power");await f.locator("[name=amt0]").fill("19");await f.getByRole("button",{name:"Save draft"}).click();
 await expect(p.locator("article").filter({hasText:"Test power"}).first()).toContainText("draft / unpaid");
 }finally{await ctx.unrouteAll({behavior:"wait"});await ctx.close();fixture.stdin.end("\n")}
});
