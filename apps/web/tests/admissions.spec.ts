import {expect,test,BrowserContext} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("guardian and registrar complete a real PostgreSQL enrollment",async({browser,baseURL})=>{
 test.setTimeout(90000);
 const api=path.resolve("../api");
 const python=process.env.YEP_TEST_PYTHON??path.join(api,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python");
 const fixture=spawn(python,["tests/admissions/browser_fixture.py"],{cwd:api,env:{...process.env,PYTHONPATH:api},stdio:["pipe","pipe","pipe"]});
 const contexts:BrowserContext[]=[];
 try{
   const config=await new Promise<{staff:string;guardian:string;port:number;offering:string}>((resolve,reject)=>{
     let errors="";fixture.stderr.on("data",chunk=>errors+=String(chunk));
     fixture.once("error",reject);
     fixture.once("exit",code=>reject(new Error("Fixture exited "+code+": "+errors)));
     createInterface({input:fixture.stdout}).once("line",s=>{try{resolve(JSON.parse(s))}catch(e){reject(e)}});
   });
   async function session(token:string){
     const ctx=await browser.newContext({baseURL,viewport:{width:390,height:844}});contexts.push(ctx);
     await ctx.addCookies([{name:"yep_session",value:token,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
     // Keep the portal on its normal origin; forward its API requests to the
     // rollback-only test server. Responses are not mocked.
     await ctx.route("**/api/v1/**",async route=>{
       const req=route.request(),url=new URL(req.url());
       const response=await route.fetch({url:"http://127.0.0.1:"+config.port+url.pathname+url.search});
       await route.fulfill({response,headers:{...response.headers(),"access-control-allow-origin":baseURL!,"access-control-allow-credentials":"true"}});
     });
     return ctx.newPage();
   }
   const family=await session(config.guardian),staff=await session(config.staff);
   await family.goto("/en/family");
   await family.getByLabel("Household name").fill("Example household");
   await family.getByRole("button",{name:"Create household",exact:true}).click();
   for(const name of ["First","Second"]){
     await family.getByLabel("First name").fill(name);await family.getByLabel("Last name").fill("Example");
     await family.getByLabel("Date of birth").fill("2017-04-02");
     await family.getByRole("button",{name:"Add child",exact:true}).click();
     await expect(family.getByRole("listitem").filter({hasText:name+" Example"})).toBeVisible();
   }
   await family.getByRole("combobox",{name:"Offering",exact:true}).selectOption(config.offering,{timeout:6000});
   await family.getByRole("button",{name:"Create draft"}).click();await family.getByRole("button",{name:"Submit application"}).click();
   await expect(family.getByText("submitted",{exact:true})).toBeVisible();
   await staff.goto("/en/admin/admissions");
   const card=staff.getByRole("article").filter({has:staff.getByRole("heading",{name:"First Example · Engineering club"})}).first();
   await card.getByRole("button",{name:"Start review"}).click();
   await card.getByLabel("Offer expires").fill("2099-05-01T12:00");await card.getByRole("button",{name:"Make offer"}).click();
   await expect(card.getByText("offered",{exact:true})).toBeVisible();
   await family.reload();await family.getByRole("button",{name:"Accept offer"}).click();
   await expect(family.getByText("pending requirements",{exact:true})).toBeVisible();
   const first=family.locator("article").filter({has:family.getByRole("heading",{name:"First Example",exact:true})});
   for(const key of ["participation terms","data processing"]){
     const block=first.locator("div").filter({has:family.getByRole("heading",{name:new RegExp(key)})}).last();
     await block.getByRole("button",{name:"Give consent"}).click();await expect(block.getByRole("button",{name:"Withdraw consent"})).toBeVisible();
   }
   await expect(family.getByText("confirmed",{exact:true})).toBeVisible();
   await family.reload();await expect(family.getByText("confirmed",{exact:true})).toBeVisible();
 }finally{fixture.stdin.end("\n");await Promise.all(contexts.map(c=>c.close()));}
});
