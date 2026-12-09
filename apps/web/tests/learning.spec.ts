import {test,expect,type BrowserContext} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("instructor marks attendance and publishes only selected feedback",async({browser,baseURL})=>{
 test.setTimeout(120000);
 const api=path.resolve("../api"), python=process.env.YEP_TEST_PYTHON??path.join(api,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python");
 const fixture=spawn(python,["tests/admissions/browser_fixture.py","--learning"],{cwd:api,env:{...process.env,PYTHONPATH:api},stdio:["pipe","pipe","pipe"]});
 const contexts:BrowserContext[]=[];
 try{
 const cfg=await new Promise<{port:number;instructor:string;guardian:string;staff:string}>((resolve,reject)=>{let errors="";fixture.stderr.on("data",s=>errors+=s);fixture.once("error",reject);fixture.once("exit",code=>reject(new Error("Fixture exited "+code+" "+errors)));createInterface({input:fixture.stdout}).once("line",s=>resolve(JSON.parse(s)))});
 async function page(token:string){
   const ctx=await browser.newContext({baseURL,viewport:{width:390,height:844}});contexts.push(ctx);
   await ctx.addCookies([{name:"yep_session",value:token,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
   await ctx.route("**/api/v1/**",route=>{
     const url=new URL(route.request().url());url.hostname="127.0.0.1";url.port=String(cfg.port);
     return route.continue({url:url.toString()});
   });
   const page=await ctx.newPage();await page.goto("/en/learning");return page;
 }
 const teacher=await page(cfg.instructor);
 await teacher.getByRole("button",{name:"present",exact:true}).click();
 await expect(teacher.getByRole("button",{name:"present",exact:true})).toHaveAttribute("aria-pressed","true");
 await teacher.getByLabel("Topic",{exact:true}).fill("Bridges");await teacher.getByLabel("Activities taught").fill("Built a model bridge");await teacher.getByRole("button",{name:"Finalize delivery"}).click();
 await expect(teacher.getByText("Delivery recorded.")).toBeVisible();
 await teacher.getByLabel("Staff only").fill("Private observation");await teacher.getByRole("button",{name:"Save private note"}).click();
 await teacher.getByLabel("Shqip",{exact:true}).fill("Urime");await teacher.getByLabel("English",{exact:true}).fill("Strong bridge design");
 await teacher.getByRole("button",{name:"Save draft"}).click();await expect(teacher.getByRole("button",{name:"Publish",exact:true})).toBeVisible();
 const family=await page(cfg.guardian);await expect(family.getByText("100%",{exact:true})).toBeVisible();await expect(family.getByText("No published feedback yet.")).toBeVisible();
 await teacher.getByRole("button",{name:"Publish",exact:true}).click();await expect(teacher.getByRole("button",{name:"Withdraw",exact:true})).toBeVisible();
 await family.reload();await expect(family.getByText("Strong bridge design")).toBeVisible();await expect(family.getByText("Private observation")).toHaveCount(0);
 const staff=await page(cfg.staff);await expect(staff.getByRole("heading",{name:"Lesson plan library"})).toBeVisible();await expect(staff.getByRole("link",{name:"Download Albanian report (PDF)"})).toBeVisible();
 }finally{try{await Promise.all(contexts.map(c=>c.unrouteAll({behavior:"wait"})));await Promise.all(contexts.map(c=>c.close()))}finally{fixture.stdin.end("\n")}}
});
