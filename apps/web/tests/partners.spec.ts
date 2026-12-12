import {expect, test} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("staff creates a school and compares a promotional quote", async ({browser,baseURL})=>{
  test.setTimeout(120000);
  const api=path.resolve("../api");
  const python=process.env.YEP_TEST_PYTHON??path.join(api,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python");
  const fixture=spawn(python,["tests/admissions/browser_fixture.py"],{cwd:api,env:{...process.env,PYTHONPATH:api},stdio:["pipe","pipe","pipe"]});
  const context=await browser.newContext({baseURL});
  try{
    const cfg=await new Promise<{port:number;staff:string}>((resolve,reject)=>{
      fixture.once("error",reject);
      fixture.once("exit",code=>reject(Error("Fixture exited: "+code)));
      createInterface({input:fixture.stdout}).once("line",line=>resolve(JSON.parse(line)));
    });
    await context.addCookies([{name:"yep_session",value:cfg.staff,url:baseURL!,httpOnly:true},{name:"yep_csrf",value:"test-csrf",url:baseURL!}]);
    await context.route("**/api/v1/**",route=>{
      const u=new URL(route.request().url());u.hostname="127.0.0.1";u.port=String(cfg.port);
      return route.continue({url:u.toString()});
    });
    const page=await context.newPage();
    await page.goto("/en/partners");
    await page.getByText("New partner",{exact:true}).click();
    await page.getByLabel("Name",{exact:true}).fill("Browser school");
    await page.getByRole("button",{name:"Create partner"}).click();
    await expect(page.getByRole("heading",{name:"Browser school"})).toBeVisible();
    await page.getByText("New proposal",{exact:true}).click();
    const editor=page.locator("form").filter({has:page.getByRole("button",{name:"Save proposal"})});
    await editor.getByLabel("Proposal title").fill("School offer");
    await editor.getByLabel("Valid until",{exact:true}).fill("2032-06-01");
    await editor.getByLabel("label",{exact:true}).fill("90 minutes");
    await editor.getByLabel("groups",{exact:true}).fill(Array.from({length:13},(_,i)=>"I|Class "+(i+1)+"|10").join("\n"));
    await editor.getByLabel("regular price").fill("60");
    await editor.getByLabel("promo price").fill("40");
    await editor.getByLabel("promo sessions limit").fill("13");
    await expect(editor.locator("output")).toContainText(/520(?:\.00)? \/ 780(?:\.00)? \/ 260/);
    await editor.getByRole("button",{name:"Save proposal"}).click();
    await expect(page.getByRole("link",{name:"PDF (SQ)"})).toBeVisible();
    await page.getByRole("button",{name:"Mark as sent"}).click();
    await page.getByRole("button",{name:"Accept this option"}).click();
    await expect(page.getByRole("button",{name:"Record signature"})).toBeVisible();
  }finally{
    try{await context.unrouteAll({behavior:"wait"});await context.close()}finally{fixture.stdin.end("\n")}
  }
});
