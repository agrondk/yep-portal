"use client";
import {useEffect,useState,type ReactNode,type FormEvent} from "react";
import {useLocale} from "next-intl";
import {API_URL} from "@/lib/api/client";
import type {components} from "@/lib/api/schema";
import "./learning.css";

type S=components["schemas"];
type Group=S["GroupOption"];type Cert=S["CertView"]; type Rule=S["app__modules__learning__completion_router__RuleInput"];
type Roster=S["RosterItem"];type Obj=S["ObjectiveView"];type Plan=S["PlanView"];
type Mark=NonNullable<Roster["status"]>;type F=Record<string,string>;
type T=(en:string,sq:string)=>string;
async function api<V>(path:string,method="GET",data?:unknown):Promise<V>{
 const token=decodeURIComponent(document.cookie.split("; ").find(s=>s.startsWith("yep_csrf="))?.slice(9)??"");
 const res=await fetch(API_URL+path,{method,credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":token},body:data===undefined?undefined:JSON.stringify(data)});
 const value=await res.json().catch(()=>null);if(!res.ok)throw Error(value?.message??value?.detail?.[0]?.msg??res.statusText);return value;
}
function useData<V>(path:string,version:number){
 const [state,set]=useState<{path:string,data?:V,error?:string}>({path:""});
 useEffect(()=>{let current=true;if(path)api<V>(path).then(data=>{if(current)set({path,data})}).catch(e=>{if(current)set({path,error:e.message})});return()=>{current=false}},[path,version]);
 return state.path===path?state:{path};
}
function Errors({items}:{items:{error?:string}[]}){return <>{Array.from(new Set(items.map(i=>i.error).filter(Boolean))).map(e=><p role="alert" key={e}>{e}</p>)}</>}
function Field({label,name,type="text",value="",optional=false}:{label:string;name:string;type?:string;value?:string;optional?:boolean}){return <label>{label}<input name={name} type={type} defaultValue={value} required={!optional}/></label>}
function Form({title,children,save}:{title:string;children:ReactNode;save:(f:F)=>Promise<void>}){
 const [busy,set]=useState(false);async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();set(true);const form=e.currentTarget;try{await save(Object.fromEntries(new FormData(form)) as F)}finally{set(false)}}
 return <form onSubmit={submit}>{children}<button disabled={busy}>{title}</button></form>
}
function Pick({label,options,value,change}:{label:string;options:{id:string;name:string}[];value:string;change:(s:string)=>void}){
 return <label>{label}<select value={value} onChange={e=>change(e.target.value)}>{!options.length&&<option value="">—</option>}{options.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
}
type Action=(path:string,method:string,data?:unknown)=>Promise<void>;
type Props={t:T;sq:boolean;v:number;act:Action};
function pick<T extends {id:string}>(rows:T[]|undefined,id:string){return rows?.find(r=>r.id===id)??rows?.[0]}
function Panel({title,children}:{title:string;children:ReactNode}){return <section className="card"><h2>{title}</h2>{children}</section>}
const statuses=["present","absent","late","excused"] as const;
function status(s:string,t:T){const v:Record<string,string>={present:"I pranishëm",absent:"Mungon",late:"Me vonesë",excused:"Me arsye",developing:"Në zhvillim",achieved:"Arritur",not_started:"Pa filluar",exceeded:"Tejkaluar",draft:"Draft",published:"Publikuar",withdrawn:"Tërhequr",open:"Hapur",resolved:"Zgjidhur"};return t(s,v[s]??s)}

export function Learning(){
 const sq=useLocale()==="sq",t:T=(a,b)=>sq?b:a;
 const [v,refresh]=useState(0),[msg,setMsg]=useState(""),[err,setErr]=useState(""),[choice,select]=useState("");
 const me=useData<{roles:string[]}>("/me",0);
 const tabs=[...(me.data?.roles.some(r=>["owner_admin","operations_coordinator"].includes(r))?["staff"]:[]),...(me.data?.roles.includes("instructor")?["instructor"]:[]),...(me.data?.roles.includes("guardian")?["family"]:[])];
 const tab=tabs.includes(choice)?choice:tabs[0];
 const act:Action=async(path,method,data)=>{setErr("");setMsg("");try{await api(path,method,data);refresh(x=>x+1);setMsg(t("Saved.","U ruajt."))}catch(e){setErr((e as Error).message)}};
 const p={t,sq,v,act};
 return <div className="learn"><div className="page-head"><div><h1>{t("Learning workspace","Hapësira mësimore")}</h1><p>{t("Lessons, learning records and certificates","Mësimet, përparimi dhe certifikatat")}</p></div></div><Errors items={[me]}/>{me.data&&!tab&&<p>{t("No learning role assigned.","Nuk keni rol mësimor.")}</p>}
 {tabs.length>1&&<nav>{tabs.map(x=><button key={x} aria-pressed={tab===x} onClick={()=>select(x)}>{x==="staff"?t("Staff","Stafi"):x==="family"?t("Family","Familja"):t("Instructor","Instruktori")}</button>)}</nav>}
 <div role="status">{msg}</div>{err&&<p role="alert">{err}</p>}{tab==="family"?<Family {...p}/>:tab==="instructor"?<Teaching {...p}/>:tab==="staff"?<Staff {...p}/>:null}</div>
}

function Teaching(p:Props){
 const {v,t}=p,[sid,set]=useState("");
 const today=useData<{id:string;cohort_id:string;start_at:string;status:string}[]>("/my/sessions/today",v),groups=useData<Group[]>("/learning/classes",v);
 const session=pick(today.data,sid),group=groups.data?.find(g=>g.id===session?.cohort_id);
 return <><Panel title={t("Today's classes","Klasat e sotme")}><Errors items={[today,groups]}/>{today.data?.length===0?<p>{t("No classes scheduled today.","Nuk ka klasa sot.")}</p>:<Pick label={t("Class session","Seanca")} value={session?.id??""} change={set} options={(today.data??[]).map(s=>({id:s.id,name:(groups.data?.find(g=>g.id===s.cohort_id)?.code??"…")+" · "+new Date(s.start_at).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"})}))}/>}</Panel>{session&&group&&<Lesson key={session.id} {...p} group={group} sid={session.id} delivered={session.status==="delivered"}/>}</>
}
function Lesson({group,sid,delivered,...p}:Props&{group:Group;sid:string;delivered:boolean}){
 const {t,sq,v,act}=p,[selected,set]=useState("");
 const roster=useData<Roster[]>("/sessions/"+sid+"/roster",v),plans=useData<Plan[]>("/lesson-plans?program_id="+group.program_id,v);
 const child=roster.data?.find(r=>r.child_id===selected)??roster.data?.[0];
 return <><Panel title={t("Class roster","Lista e nxënësve")}><Errors items={[roster,plans]}/>{roster.data?.length===0&&<p>{t("No enrolled learners for this session.","Nuk ka nxënës për këtë seancë.")}</p>}{roster.data?.map(r=><article key={r.child_id}><strong>{r.first_name} {r.last_name}</strong><div className="mark-row">{statuses.map(s=><button aria-pressed={r.status===s} key={s} onClick={()=>act("/sessions/"+sid+"/attendance","PUT",{marks:[{child_id:r.child_id,status:s}]})}>{status(s,t)}</button>)}</div></article>)}</Panel>
 <Panel title={t("Lesson delivery","Zhvillimi i mësimit")}>{delivered?<p>{t("Delivery recorded.","Mësimi është regjistruar.")}</p>:<Form title={t("Finalize delivery","Përfundo mësimin")} save={f=>act("/sessions/"+sid+"/delivery","PUT",{...f,lesson_plan_id:f.lesson_plan_id||null})}><label>{t("Lesson plan","Plani mësimor")}<select name="lesson_plan_id"><option value="">—</option>{plans.data?.map(o=><option key={o.id} value={o.id}>{sq?o.title_sq:o.title_en}</option>)}</select></label><Field name="topic" label={t("Topic","Tema")}/><Field name="activities" label={t("Activities taught","Aktivitetet e zhvilluara")}/></Form>}</Panel>
 {child&&<><Pick label={t("Learner","Nxënësi")} options={roster.data!.map(r=>({id:r.child_id,name:r.first_name+" "+r.last_name}))} value={child.child_id} change={set}/><LearnerWork key={child.child_id} {...p} group={group} sid={sid} child={child.child_id}/></>}</>
}
function LearnerWork({group,sid,child,...p}:Props&{group:Group;sid:string;child:string}){
 const {t,sq,v,act}=p,who={cohort_id:group.id,child_id:child},q="?cohort_id="+group.id+"&child_id="+child;
 const objs=useData<Obj[]>("/objectives?program_id="+group.program_id,v),feedback=useData<S["FeedbackView"][]>("/feedback"+q,v),flags=useData<S["FollowView"][]>("/follow-ups"+q,v);
 return <><Errors items={[objs,feedback,flags]}/><Panel title={t("Progress and private notes","Përparimi dhe shënimet private")}>
 {objs.data?.length?<Form title={t("Record progress","Regjistro përparimin")} save={f=>act("/progress","POST",{...who,...f,session_id:sid,note:f.note||null})}><label>{t("Objective","Objektivi")}<select name="objective_id">{objs.data.map(o=><option key={o.id} value={o.id}>{sq?o.text_sq:o.text_en}</option>)}</select></label><label>{t("Level","Niveli")}<select name="level">{["not_started","developing","achieved","exceeded"].map(s=><option key={s} value={s}>{status(s,t)}</option>)}</select></label><Field name="note" optional label={t("Assessment note","Shënim vlerësimi")}/></Form>:<p>{t("Add program objectives in the staff workspace to record progress.","Shtoni objektivat e programit nga hapësira e stafit.")}</p>}
 <Form title={t("Save private note","Ruaj shënimin privat")} save={f=>act("/staff-notes","POST",{...who,...f})}><Field name="text" label={t("Staff only","Vetëm për stafin")}/></Form></Panel>
 <Panel title={t("Feedback","Komente")}><Form title={t("Save draft","Ruaj draftin")} save={f=>act("/feedback","POST",{...who,...f})}><Field name="text_sq" label="Shqip"/><Field name="text_en" label="English"/></Form>{feedback.data?.map(x=><article key={x.id}>{sq?x.text_sq:x.text_en} · {status(x.status,t)} {x.status!=="withdrawn"&&<button onClick={()=>act("/feedback/"+x.id+"/"+(x.status==="draft"?"publish":"withdraw"),"POST")}>{x.status==="draft"?t("Publish","Publiko"):t("Withdraw","Tërhiq")}</button>}</article>)}</Panel>
 <Panel title={t("Follow-ups","Ndjekje")}><Form title={t("Raise follow-up","Hap ndjekje")} save={f=>act("/follow-ups","POST",{...who,...f})}><Field name="reason" label={t("Reason","Arsyeja")}/></Form>{flags.data?.map(f=><article key={f.id}>{f.reason} · {status(f.status,t)} {f.status==="open"&&<button onClick={()=>act("/follow-ups/"+f.id+"/resolve","POST")}>{t("Resolve","Mbyll")}</button>}</article>)}</Panel></>
}
function CertificateList({rows,p,family}:{rows:Cert[];p:Props;family:boolean}){
 const {t,sq,act}=p;return <>{!rows.length&&<p>{t("No certificates issued.","Nuk ka certifikata.")}</p>}{rows.map(c=><article key={c.id}><strong>{c.learner_name}</strong> · {sq?c.program_sq:c.program_en} · {c.certificate_no} <small>{c.issued_at.slice(0,10)}</small>{c.revoked_at?<p>{t("Revoked","Revokuar")}</p>:<><p><a href={API_URL+(family?"/me":"")+"/certificates/"+c.id+"/pdf?locale="+(sq?"sq":"en")}>{t("Download certificate","Shkarko certifikatën")} (PDF)</a></p>{!family&&<details><summary>{t("Revoke certificate","Revoko certifikatën")}</summary><Form title={t("Confirm revocation","Konfirmo revokimin")} save={f=>act("/certificates/"+c.id+"/revoke","POST",f)}><Field name="reason" label={t("Reason","Arsyeja")}/></Form></details>}</>}<a href={API_URL+"/public/certificates/verify/"+c.verification_code+"?locale="+(sq?"sq":"en")}>{t("Verify","Verifiko")}</a></article>)}</>
}
function Family(p:Props){
 const {t,sq,v}=p,[selected,set]=useState(""),[failure,fail]=useState("");
 const kids=useData<{id:string;first_name:string;last_name:string}[]>("/me/children",v),child=pick(kids.data,selected),base=child?"/me/children/"+child.id:"";
 const stats=useData<S["AttendanceSummary"]>(base&&base+"/attendance",v),feedback=useData<S["FamilyFeedback"][]>(base&&base+"/feedback",v),projects=useData<S["ProjectView"][]>(base&&base+"/projects",v),certs=useData<Cert[]>("/me/certificates",v);
 async function download(pid:string,id:string){try{const x=await api<{url:string}>(base+"/projects/"+pid+"/files/"+id+"/url");window.location.assign(x.url)}catch(e){fail((e as Error).message)}}
 return <><Panel title={t("My children's learning","Mësimet e fëmijëve të mi")}><Pick label={t("Child","Fëmija")} options={(kids.data??[]).map(k=>({id:k.id,name:k.first_name+" "+k.last_name}))} value={child?.id??""} change={set}/><Errors items={[kids,stats,feedback,projects,certs]}/></Panel>{child&&<><Panel title={t("Attendance","Vijueshmëria")}><strong>{stats.data?.percentage!=null?stats.data.percentage+"%":"—"}</strong><p>{t("Present + late, divided by delivered classes during enrollment.","Prani + vonesa, pjesëtuar me seancat e zhvilluara gjatë regjistrimit.")} {stats.data?.excused_excluded?t("Excused classes excluded.","Mungesat me arsye përjashtohen."):t("Excused classes included.","Mungesat me arsye përfshihen.")}</p>{stats.data?.sessions.map(r=><div key={r.session_id}>{r.session_date} · {r.status?status(r.status,t):t("Unmarked","Pa vlerësim")}</div>)}</Panel>
 <Panel title={t("Progress timeline","Ecuria mësimore")}>{feedback.data?.length===0&&<p>{t("No published feedback yet.","Nuk ka komente të publikuara.")}</p>}{feedback.data?.map(f=><article key={f.id}><small>{f.published_at.slice(0,10)}</small><p>{sq?f.text_sq:f.text_en}</p></article>)}</Panel>
 <Panel title={t("Shared projects","Projektet e ndara")}>{failure&&<p role="alert">{failure}</p>}{projects.data?.map(pr=><article key={pr.id}><strong>{pr.title}</strong><p>{pr.description}</p>{pr.files?.map(f=><button key={f.id} onClick={()=>download(pr.id,f.id)}>{f.filename}</button>)}</article>)}{projects.data?.length===0&&"—"}</Panel>
 <Panel title={t("Certificates","Certifikatat")}><CertificateList rows={(certs.data??[]).filter(c=>c.child_id===child.id)} family p={p}/></Panel></>}</>
}
function Staff(p:Props){
 const {v,t}=p,[gid,set]=useState("");const groups=useData<Group[]>("/learning/classes",v),g=pick(groups.data,gid);
 const certs=useData<Cert[]>("/certificates",v),log=useData<S["CorrectionView"][]>("/attendance/corrections",v);
 return <><Panel title={t("Staff learning desk","Mësimdhënia · Stafi")}><Errors items={[groups,certs,log]}/><Pick value={g?.id??""} change={set} label={t("Class","Klasa")} options={(groups.data??[]).map(g=>({id:g.id,name:g.code}))}/>{groups.data?.length===0&&<p>{t("Create a class in Scheduling to begin.","Krijoni një klasë te Orari për të filluar.")}</p>}</Panel>
 {g&&<StaffClass key={g.id} {...p} g={g}/>}<Panel title={t("Certificate register","Regjistri i certifikatave")}><CertificateList p={p} family={false} rows={certs.data??[]}/></Panel>
 <Panel title={t("Attendance corrections","Korrigjimet e vijueshmërisë")}>{log.data?.map(c=><article key={c.id}>{c.corrected_at.slice(0,10)} · {status(c.old_status,t)} → {status(c.new_status,t)}<p>{c.reason}</p></article>)}{log.data?.length===0&&"—"}</Panel></>
}
function StaffClass({g,...p}:Props&{g:Group}){
 const {t,sq,v,act}=p,[month,setMonth]=useState(new Date().toISOString().slice(0,7));
 const objs=useData<Obj[]>("/objectives?program_id="+g.program_id,v),plans=useData<Plan[]>("/lesson-plans?program_id="+g.program_id,v);
 const rule=useData<Rule|null>("/completion-rules/"+g.offering_id,v),candidates=useData<{id:string;name:string}[]>("/completion-rules/"+g.offering_id+"/candidates",v);
 const marks=useData<{id:string;name:string;day:string;status:string}[]>(month&&"/cohorts/"+g.id+"/recorded-marks?month="+month,v);
 const [needed,update]=useState<string[]>([]);useEffect(()=>{if(rule.data!==undefined)update(rule.data?.required_objectives??[])},[rule.data]);
 const [planObj,setPlanObj]=useState<string[]>([]);
 function checks(list:string[],set:(ids:string[])=>void){return <fieldset><legend>{t("Objectives","Objektivat")}</legend>{objs.data?.map(o=><label key={o.id}><input type="checkbox" checked={list.includes(o.id)} onChange={e=>set(e.target.checked?[...list,o.id]:list.filter(i=>i!==o.id))}/>{sq?o.text_sq:o.text_en}</label>)}</fieldset>}
 return <><Errors items={[objs,plans,rule,candidates]}/><Panel title={t("Program objectives","Objektivat e programit")}>{objs.data?.map(o=><p key={o.id}>{o.code} · {sq?o.text_sq:o.text_en}</p>)}<Form title={t("Add objective","Shto objektiv")} save={f=>act("/objectives","POST",{...f,program_id:g.program_id})}><Field name="code" label={t("Code","Kodi")}/><Field name="text_sq" label="Shqip"/><Field name="text_en" label="English"/></Form></Panel>
 <Panel title={t("Lesson plan library","Biblioteka e planeve")}>{plans.data?.map(o=><article key={o.id}>{o.sequence}. {sq?o.title_sq:o.title_en}<p>{o.model_name} · {o.principles}</p></article>)}<Form title={t("Add lesson plan","Shto plan")} save={f=>act("/lesson-plans","POST",{...f,model_name:f.model_name||null,principles:f.principles||null,sequence:Number(f.sequence),program_id:g.program_id,objective_ids:planObj})}><Field name="sequence" type="number" label={t("Sequence","Renditja")}/><Field name="title_sq" label="Titulli (SQ)"/><Field name="title_en" label="Title (EN)"/><Field name="model_name" optional label={t("Model","Modeli")}/><Field name="principles" optional label={t("Principles","Parimet")}/>{checks(planObj,setPlanObj)}</Form></Panel>
 <Panel title={t("Completion rules and wording","Kriteret dhe formulimi")}>{rule.data!==undefined&&<Form key={JSON.stringify(rule.data)} title={t("Save completion rule","Ruaj kriteret")} save={f=>act("/completion-rules/"+g.offering_id,"PUT",{...f,min_attendance_pct:Number(f.min_attendance_pct),required_objectives:needed})}><Field name="min_attendance_pct" type="number" label={t("Minimum attendance (%)","Vijueshmëria minimale (%)")} value={String(rule.data?.min_attendance_pct??0)}/><Field name="wording_sq" label="Teksti i certifikatës (SQ)" value={rule.data?.wording_sq}/><Field name="wording_en" label="Certificate wording (EN)" value={rule.data?.wording_en}/>{checks(needed,update)}</Form>}
 {candidates.data?.length?<Form title={t("Issue certificate","Lësho certifikatë")} save={f=>act("/certificates","POST",f)}><label>{t("Completed enrollment","Regjistrimi i përfunduar")}<select name="enrollment_id">{candidates.data.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label></Form>:<p>{t("Only completed enrollments can receive certificates.","Vetëm regjistrimet e përfunduara mund të pajisen me certifikatë.")}</p>}</Panel>
 <Panel title={t("Monthly cohort report","Raporti mujor i klasës")}><label>{t("Month","Muaji")}<input type="month" value={month} onChange={e=>setMonth(e.target.value)}/></label>{month&&<a href={API_URL+"/cohorts/"+g.id+"/monthly-report?month="+month}>{t("Download Albanian report","Shkarko raportin në shqip")} (PDF)</a>}</Panel>
 <Panel title={t("Correct a recorded mark","Korrigjo vijueshmërinë")}><Errors items={[marks]}/>{marks.data?.length?<Form title={t("Record correction","Regjistro korrigjimin")} save={f=>act("/attendance/corrections","POST",{...f,old_status:marks.data?.find(m=>m.id===f.attendance_id)?.status})}><label>{t("Recorded mark","Prania e regjistruar")}<select name="attendance_id">{marks.data.map(m=><option key={m.id} value={m.id}>{m.day} · {m.name} · {status(m.status,t)}</option>)}</select></label><label>{t("New mark","Gjendja e re")}<select name="new_status">{statuses.map(s=><option key={s} value={s}>{status(s,t)}</option>)}</select></label><Field name="reason" label={t("Correction reason","Arsyeja e korrigjimit")}/></Form>:<p>{t("No marks in the selected month.","Nuk ka prani të regjistruar këtë muaj.")}</p>}</Panel></>
}
