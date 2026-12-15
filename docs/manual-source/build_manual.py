"""Build the local feature test guide from its editable test cases."""
import json
from pathlib import Path
from xml.sax.saxutils import escape
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

here=Path(__file__).resolve().parent
data=json.loads((here/"m01-m10.json").read_text(encoding="utf-8"))
dest=here.parent/"YEP-Portal-M01-M10-Test-Manual.pdf"
c=canvas.Canvas(str(dest),pagesize=A4)
W,H=A4
c.setTitle("YEP Portal | M01-M10 Feature Test Manual")
def text(x,y,s,size=10,b=False,color="#273947"):
    c.setFillColor(HexColor(color));c.setFont("Helvetica-Bold" if b else "Helvetica",size);c.drawString(x,y,s)
def para(x,y,s,width,size=10,lead=13):
    p=Paragraph(s,ParagraphStyle("body",fontName="Helvetica",fontSize=size,leading=lead,textColor=HexColor("#243847")))
    _,h=p.wrap(width,1000);p.drawOn(c,x,y-h);return y-h
def head(code,title,pg):
    c.setFillColor(HexColor("#10776E"));c.rect(0,H-8,W,8,fill=1,stroke=0)
    text(40,H-35,"YOUNG ENGINEERS   /   PRISHTINA",9,True,"#10776E");text(W-155,H-35,"PORTAL   /   TEST GUIDE",8)
    text(40,H-75,code,11,True,"#10776E");text(40,H-108,title,24,True)
    c.setStrokeColor(HexColor("#B4C8C6"));c.line(40,40,W-40,40);text(40,26,"QUALITY ASSURANCE    /    M01 - M10",8);text(W-88,26,f"{pg:02d}   /   12",8)
def block(y,t,s):
    text(40,y,t,13,True,"#116F67");return para(40,y-9,s,W-80,10.5,14)-23
head("FIELD MANUAL    /    ACCEPTANCE TESTING","Test the YEP Portal",1)
y=block(H-145,"Start with an isolated test group",'<link href="http://localhost:3000/en/login" color="#10776E"><u>Open the local portal</u></link> in two browser profiles: one staff account and one guardian account. Replace localhost with your staging host if needed. Switch /en/ to /sq/ to check Albanian. This guide defines expected results; it is not a production test report.')
y=block(y,"Local mock dataset","Select MOCK - Prishtina learning center where an organization picker is available. It has six fictional families, three teachers, three classrooms and four scheduled sessions per class. Young Coder is for ages 8-10, Junior Coder 10-12 and Future Coder 12-15. The six EUR 60 invoices have EUR 170 in recorded payments and EUR 190 outstanding. These are test amounts, not published fees.")
y=block(y,"Roles and safe testing","Use dedicated test logins. Mock people are records, not login credentials. For privacy checks use two unrelated households, two instructors and a coordinator scoped to one school. Never use real children, real email recipients or a live bank account. Use separate test records for cancellation, refund and disposal.")
y=block(y,"How to mark a case","Work down each page. Mark P for pass, F for fail or B for blocked. Compare the result with the Pass line; keep the record ID and a redacted screenshot for exceptions. Run M01-M04 in order for a new learner, then use the school agreement from M05 in M06.")
text(40,y,"Contents   /   select a module",13,True,"#116F67")
for n,(title,*_) in enumerate(data,1):
    x=40+(n>5)*257; yy=y-26-(n-1)%5*24
    text(x,yy,f"M{n:02}   {title}",9,True);c.linkRect("",f"M{n:02}",(x,yy-3,x+250,yy+10),thickness=0)
text(40,72,"Page 12: API and worker checks, program sources and sign-off.",10)
c.showPage()
for n,(title,route,roles,setup,rows) in enumerate(data,1):
    code=f"M{n:02}";c.bookmarkPage(code);c.addOutlineEntry(code+"  "+title,code);head(code+"   /   MODULE TEST SHEET",title,n+1)
    y=para(40,H-125,f'<b>Start:</b> <link href="http://localhost:3000{route}" color="#10776E"><u>{route}</u></link>    |    <b>Roles:</b> '+escape(roles),W-80)
    y=para(40,y-5,"<b>Prepare:</b> "+escape(setup),W-80)-18
    for j,(label,action,expected) in enumerate(rows,1):
        c.rect(41,y-7,9,9);text(59,y-6,f"{code}.{j:02}   {label}",11,True,"#116F67")
        y=para(59,y-11,escape(action),W-99,9.9,12)
        y=para(59,y-2,"<b>Pass:</b> "+escape(expected),W-99,9.9,12)-13
    assert y>44,(code,y)
    c.showPage()
head("REFERENCE   /   TESTER HANDOFF","Checks outside the browser",12)
y=block(H-145,"API and permission checks",'For a feature without a visible button, find its operation in the <link href="http://127.0.0.1:8001/docs" color="#10776E"><u>local API reference</u></link>. Use the intended test role and a real test record ID. Writes require the portal CSRF header; protected payments also require an Idempotency-Key. Never include cookies, tokens or passwords in evidence.')
y=block(y,"Jobs, storage and delivery","Run the API, web app, PostgreSQL, Redis, Celery worker and Beat for timed checks. Review Admin > Jobs and the communications delivery log. Attachments require private test storage. Keep email in capture mode: dev_captured does not mean sent. Mark missing dependencies as blocked.")
y=block(y,"Repeat difficult cases automatically","From the repository root on Windows, use a migrated disposable postgres-test database:<br/><font name='Courier' size='9'>cd apps\\api<br/>.\\.venv\\Scripts\\pytest.exe -q --no-cov</font><br/>For browser journeys with the local web server available:<br/><font name='Courier' size='9'>cd ..\\web<br/>.\\node_modules\\.bin\\playwright.cmd test --workers=1</font><br/>Use the API suite for concurrent seat claims, duplicate payments and simulated email failures.")
y=block(y,"Where the program examples come from",'The <link href="https://prishtina.youngengineers.org/" color="#10776E"><u>Prishtina program page</u></link> describes practical STEM education and lists classes for ages 4-6 (60 minutes), 6-10 and 7-10 (75 minutes). Its program labels are images; these bands are not assigned to individual courses here. The three coding track names and ages are owner-supplied. Classroom names, prices, people and schedules are fictional.')
y=block(y,"Record a result","One row per failed or blocked case: include role, record ID, expected vs actual, evidence and retest outcome.")
for label in ["Environment / build:","Tester / date:","Case / record ID:","Expected / actual:","Evidence / retest:","Sign-off:"]:
    text(40,y,label,10,True);c.line(150,y-1,W-40,y-1);y-=24
assert y>40
c.showPage();c.save()
print(dest)
