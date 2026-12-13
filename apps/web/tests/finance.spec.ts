import {expect, test} from "@playwright/test";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import path from "node:path";

test("finance issues an invoice and records its payment", async ({browser,baseURL})=>{
  test.setTimeout(120000);
  const api=path.resolve("../api");
  const python=process.env.YEP_TEST_PYTHON??path.join(api,".venv",process.platform==="win32"?"Scripts/python.exe":"bin/python");
  const fixture=spawn(python,["tests/admissions/browser_fixture.py","--staff"],{cwd:api,env:{...process.env,PYTHONPATH:api},stdio:["pipe","pipe","pipe"]});
  const context=await browser.newContext({baseURL});
  try{
    const cfg=await new Promise<{port:number;staff:string;teacherId:string}>((resolve,reject)=>{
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

    await page.goto("/en/finance");
    await page.getByText("Accounts and parties",{exact:true}).click();
    const account=page.locator("form").filter({has:page.getByRole("button",{name:"Create account"})});
    await expect(account.getByLabel("Organization")).toHaveValue(/.+/);
    await account.getByLabel("Account name").fill("Demo cash");
    const savedAccount=page.waitForResponse(r=>r.url().endsWith("/finance/accounts")&&r.request().method()==="POST");
    await account.getByRole("button",{name:"Create account"}).click();
    expect((await savedAccount).ok()).toBeTruthy();
    const party=page.locator("form").filter({has:page.getByRole("button",{name:"Create party"})});
    await party.getByLabel("Party name").fill("Demo customer");
    await party.getByLabel("Party type").selectOption("lender");
    await party.getByRole("button",{name:"Create party"}).click();
    await page.getByText("New invoice",{exact:true}).click();
    const draft=page.locator("form").filter({has:page.getByRole("button",{name:"Save draft"})});
    await expect(draft.locator("select option",{hasText:"Demo customer"})).toHaveCount(1);
    await draft.getByLabel("Description").fill("Synthetic workshop");
    await draft.getByLabel("Unit price").fill("40.00");
    await draft.getByRole("button",{name:"Save draft"}).click();
    await page.getByRole("button",{name:"Issue invoice",exact:true}).click();
    await expect(page.getByText(/INV-\d{4}-\d+/).first()).toBeVisible();
    await page.getByText("Record payment",{exact:true}).click();
    const payment=page.locator("form").filter({has:page.getByRole("button",{name:"Save payment"})});
    await payment.getByLabel("Amount",{exact:true}).fill("40.00");
    await payment.getByLabel("Allocate to invoice").selectOption({index:1});
    await payment.getByLabel("Allocation amount").fill("40.00");
    await payment.getByRole("button",{name:"Save payment"}).click();
    await expect(page.getByRole("link",{name:"Receipt",exact:true})).toBeVisible();
    await expect(page.locator("article").filter({hasText:"customer_invoice"}).first()).toContainText("paid");
    await page.goto("/en/staff");
    await page.getByText("Register staff member",{exact:true}).click();
    await page.getByLabel("Existing user ID").fill(cfg.teacherId);
    await expect(page.locator('select[name="organization_id"] option').first()).toHaveText("Test organization");
    await page.getByRole("button",{name:"Create profile"}).click();
    await page.getByText("Pay rates",{exact:true}).click();
    await page.getByLabel("Basis").selectOption("monthly_fixed");
    await page.getByLabel("Amount",{exact:true}).fill("150");
    await page.getByRole("button",{name:"Add rate"}).click();
    await expect(page.getByText(/monthly_fixed · 150/)).toBeVisible();
    await page.getByRole("button",{name:"Preview statement"}).click();
    await page.getByRole("button",{name:"Save statement"}).click();
    await page.getByRole("button",{name:"Submit",exact:true}).click();
    await page.getByRole("button",{name:"Approve",exact:true}).click();
    const payout=page.locator("form").filter({has:page.getByRole("button",{name:"Record payment"})});
    await payout.getByLabel("Reference").fill("Payroll test");
    await payout.getByRole("button").click();
    await expect(page.locator("article").filter({hasText:"monthly_fixed"})).toContainText("paid");
  }finally{
    try{await context.unrouteAll({behavior:"wait"});await context.close()}finally{fixture.stdin.end("\n")}
  }
});
