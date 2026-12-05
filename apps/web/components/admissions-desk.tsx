"use client";
import {FormEvent, ReactNode, useCallback, useEffect, useState} from "react";
import {useLocale} from "next-intl";
import {API_URL} from "@/lib/api/client";
import type {components} from "@/lib/api/schema";
import "./admissions.css";

type S=components["schemas"];
type Data={children:S["ChildView"][];apps:S["ApplicationView"][];offers:S["OfferView"][];enrollments:S["EnrollmentView"][];catalog:S["PublicOfferingResponse"][];consents:S["Consents"];renewals:S["RenewalView"][];views:S["SavedFilter"][];versions:S["ConsentView"][];owner:boolean;family:boolean};
const blank:Data={children:[],apps:[],offers:[],enrollments:[],catalog:[],consents:{documents:[],history:[]},renewals:[],views:[],versions:[],owner:false,family:false};
async function call<T>(path:string,method="GET",body?:unknown):Promise<T>{
 const csrf=decodeURIComponent(document.cookie.split("; ").find(c=>c.startsWith("yep_csrf="))?.slice(9)??sessionStorage.getItem("yep_csrf")??"");
 const res=await fetch(API_URL+path,{method,credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:body===undefined?undefined:JSON.stringify(body)});
 const result=await res.json().catch(()=>null);
 if(!res.ok)throw Object.assign(new Error(result?.message??result?.detail?.[0]?.msg??res.statusText),{code:result?.code});
 return result as T;
}
type Fields=Record<string,string>;
function Form({children,label,run}:{children:ReactNode;label:string;run:(f:Fields)=>Promise<void>}){
 const [busy,setBusy]=useState(false);
 async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();if(busy)return;const el=e.currentTarget;setBusy(true);try{await run(Object.fromEntries(new FormData(el)) as Fields);}finally{setBusy(false)}}
 return <form onSubmit={submit}>{children}<button disabled={busy}>{label}</button></form>;
}
function Field({label,name,type="text",required=true,initial}:{label:string;name:string;type?:string;required?:boolean;initial?:string}){
 return <label>{label}<input name={name} type={type} required={required} defaultValue={initial}/></label>;
}
const sqState:Record<string,string>={draft:"Projekt",submitted:"Dërguar",under_review:"Në shqyrtim",info_requested:"Kërkohet informacion",waitlisted:"Në pritje",offered:"Ofertë",declined:"Refuzuar",closed:"Mbyllur",withdrawn:"Tërhequr",enrolled:"Regjistruar",pending_requirements:"Në pritje të kushteve",confirmed:"Konfirmuar",active:"Aktiv",cancelled:"Anuluar",completed:"Përfunduar",transferred:"Transferuar",open:"Hapur",expired:"Skaduar",accepted:"Pranuar",payment:"Pagesa",participation_terms:"Kushtet e pjesëmarrjes",data_processing:"Përpunimi i të dhënave",photo_video:"Foto dhe video",free:"Falas",paid:"Me pagesë",sponsored:"Sponsorizuar"};
export function AdmissionsDesk({staff}:{staff:boolean}){
 const sq=useLocale()==="sq", t=(en:string,al:string)=>sq?al:en, state=(v:string)=>sq?(sqState[v]??v.replaceAll("_"," ")):v.replaceAll("_"," ");
 const [data,setData]=useState<Data>(blank),[ready,setReady]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
 const [q,setQ]=useState(""),[status,setStatus]=useState(""),[off,setOff]=useState(""),[search,setSearch]=useState<{id:string;name:string}[]>([]),[list,setList]=useState<S["WaitView"][]>([]),[clock,setClock]=useState(Date.now());
 const query=new URLSearchParams({q,status,...(off?{offering_id:off}:{})}).toString();
 const load=useCallback(async()=>{
   const me=await call<{roles:string[]}>("/me");
   const owner=me.roles.includes("owner_admin"),base=staff?"/admissions":"/me";
   const catalog=await call<Data["catalog"]>("/public/offerings");
   if(!staff){try{await call("/me/household")}catch(e){if((e as {code:string}).code==="HOUSEHOLD_NOT_FOUND"){setData({...blank,catalog});setReady(true);return}throw e}}
   const [apps,offers,enrollments,children,consents,renewals,views,versions]=await Promise.all([
     call<Data["apps"]>(base+"/applications"+(staff?"?"+query:"")),call<Data["offers"]>(base+"/offers"),call<Data["enrollments"]>(base+"/enrollments"),
     staff?[]:call<Data["children"]>("/me/children"),staff?blank.consents:call<Data["consents"]>("/me/consents"),
     staff?[]:call<Data["renewals"]>("/me/renewals"),staff?call<Data["views"]>("/admissions/views"):[],staff&&owner?call<Data["versions"]>("/admissions/consent-documents"):[]]);
   setData({apps,offers,enrollments,children,consents,renewals,views,versions,catalog,owner,family:true});setReady(true);
 },[staff,query]);
 useEffect(()=>{load().catch(e=>setError(e.message))},[load]);
 useEffect(()=>{const i=setInterval(()=>setClock(Date.now()),30000);return()=>clearInterval(i)},[]);
 async function task(fn:()=>Promise<unknown>){setError("");setNotice("");try{await fn();await load();if(staff&&off)setList(await call("/admissions/waitlists/"+off));setNotice(t("Saved.","U ruajt."))}catch(e){setError(e instanceof Error?e.message:String(e))}}
 const post=(path:string,body?:unknown)=>task(()=>call(path,"POST",body));
 const btn=(label:string,path:string,body?:unknown)=><button type="button" onClick={()=>void post(path,body)}>{label}</button>;
 const title=(o:Data["catalog"][number])=>(sq?o.title_sq:o.title_en)||(sq?o.program_name_sq:o.program_name_en)||o.slug;
 const offeringSelect=(name="offering_id")=><label>{t("Offering","Programi")}<select required name={name} defaultValue=""><option value="">{t("Choose a program","Zgjidh programin")}</option>{data.catalog.map(o=><option key={o.id} value={o.id}>{title(o)} · {o.start_date}</option>)}</select></label>;
 const childName=(id:string)=>{const c=data.children.find(x=>x.id===id);return c?c.first_name+" "+c.last_name:data.apps.find(x=>x.child_id===id)?.child_name??id.slice(0,8)};
 const offeringName=(id:string)=>{const o=data.catalog.find(x=>x.id===id);return o?title(o):data.apps.find(x=>x.offering_id===id)?.offering_name??id.slice(0,8)};
 const review=(id:string,action:string,f:Fields={})=>post("/admissions/applications/"+id+"/review",{action,message:f.message??"",priority:Number(f.priority??0)});
 const empty=<p>{t("No records yet.","Ende nuk ka të dhëna.")}</p>;
 return <div className="admissions"><header><small>YEP / M02</small><h1>{staff?t("Admissions desk","Menaxhimi i pranimeve"):t("My family","Familja ime")}</h1><p>{staff?t("Review applications, allocate places and manage enrollment.","Shqyrtoni aplikimet, ndani vendet dhe menaxhoni regjistrimet."):t("Manage your children, applications and program places.","Menaxhoni fëmijët, aplikimet dhe regjistrimet në programe.")}</p></header>
 {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}{!ready&&!error&&<p>{t("Loading…","Duke u ngarkuar…")}</p>}
 {ready&&!staff&&!data.family&&<section><h2>{t("Create household","Krijo familjen")}</h2><Form label={t("Create household","Krijo familjen")} run={f=>post("/me/household",f)}><Field name="name" label={t("Household name","Emri i familjes")}/></Form></section>}
 {ready&&!staff&&!data.family&&<section><h2>{t("Join an existing household","Bashkohu me një familje")}</h2><Form label={t("Accept invitation","Prano ftesën")} run={f=>post("/me/household/invitations/accept",f)}><Field name="token" label={t("Invitation code","Kodi i ftesës")}/></Form></section>}
 {ready&&(staff||data.family)&&<>
 {!staff&&<details><summary>{t("Invite another guardian","Fto një kujdestar tjetër")}</summary><Form label={t("Send invitation","Dërgo ftesën")} run={f=>post("/me/household/invitations",f)}><Field name="email" type="email" label={t("Guardian email","Email i kujdestarit")}/></Form></details>}
 {!staff&&<section><h2>{t("Children","Fëmijët")}</h2><ul>{data.children.map(c=><li key={c.id}>{c.first_name} {c.last_name} · {c.date_of_birth}</li>)}</ul><Form label={t("Add child","Shto fëmijën")} run={f=>post("/me/children",f)}><Field name="first_name" label={t("First name","Emri")}/><Field name="last_name" label={t("Last name","Mbiemri")}/><Field name="date_of_birth" type="date" label={t("Date of birth","Datëlindja")}/></Form></section>}
 <section><h2>{staff?t("Staff-assisted application","Aplikim me ndihmën e stafit"):t("Browse and apply","Shfleto dhe apliko")}</h2>
 {staff&&<Form label={t("Find children","Kërko fëmijët")} run={async f=>{try{setSearch(await call("/admissions/children?q="+encodeURIComponent(f.q)))}catch(e){setError(String(e))}}}><Field name="q" label={t("Child name","Emri i fëmijës")}/></Form>}
 <Form label={staff?t("Submit assisted application","Dërgo aplikimin"):t("Create draft","Krijo projektin")} run={f=>post(staff?"/admissions/assisted-applications":"/me/applications",f)}>
 <label>{t("Child","Fëmija")}<select name="child_id" required>{(staff?search:data.children.map(c=>({id:c.id,name:childName(c.id)}))).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>{offeringSelect()}<Field name="preferred_schedule" required={false} label={t("Preferred schedule","Orari i preferuar")}/></Form></section>
 <section><h2>{t("Applications","Aplikimet")}</h2>
 {staff&&<><div className="controls"><label>{t("Search","Kërko")}<input value={q} onChange={e=>setQ(e.target.value)}/></label><label>{t("Status","Gjendja")}<select value={status} onChange={e=>setStatus(e.target.value)}><option value="">{t("All","Të gjitha")}</option>{Object.keys(sqState).slice(0,10).map(k=><option key={k} value={k}>{state(k)}</option>)}</select></label><label>{t("Filter by offering","Filtro sipas programit")}<select value={off} onChange={e=>{setOff(e.target.value);setList([])}}><option value="">{t("All","Të gjitha")}</option>{data.catalog.map(o=><option key={o.id} value={o.id}>{title(o)}</option>)}</select></label></div>
 <Form label={t("Save view","Ruaj pamjen")} run={f=>post("/admissions/views",{name:f.name,q,status,offering_id:off||null})}><Field name="name" label={t("View name","Emri i pamjes")}/></Form>{data.views.map(v=><button key={v.name} onClick={()=>{setQ(v.q??"");setStatus(v.status??"");setOff(v.offering_id??"")}}>{v.name}</button>)}
 {data.owner&&<a href={API_URL+"/admissions/applications/export?"+query}>{t("Export CSV","Eksporto CSV")}</a>}{off&&<><button onClick={async()=>{try{setList(await call("/admissions/waitlists/"+off))}catch(e){setError(String(e))}}}>{t("View waitlist","Shiko listën e pritjes")}</button><ol>{list.map(x=><li key={x.application_id}>{data.apps.find(a=>a.id===x.application_id)?.child_name??x.application_id} · {x.priority}</li>)}</ol></>}</>}
 {!data.apps.length&&empty}{data.apps.map(a=><article key={a.id}><h3>{a.child_name} · {a.offering_name}</h3><strong>{state(a.status)}</strong><p>{t("Age at reference date","Mosha më datën referuese")} {a.eligibility_result.reference_date}: {a.eligibility_result.age} ({a.eligibility_result.minimum}–{a.eligibility_result.maximum}). {a.eligibility_result.eligible?t("Eligible","Plotëson kriteret"):t("Staff override required","Kërkohet miratim nga stafi")}</p>
 <details><summary>{t("Timeline","Historiku")}</summary><ol>{a.history?.map((h,i)=><li key={i}>{h.created_at.slice(0,10)} · {state(h.action.split(".").pop()??h.action)} {h.message}</li>)}</ol></details>
 {a.questions?.map(x=><p key={x.id}>{x.message}{x.response&&" → "+x.response}</p>)}
 {!staff&&<>{a.status==="draft"&&<><Form label={t("Save schedule","Ruaj orarin")} run={f=>task(()=>call("/me/applications/"+a.id,"PUT",f))}><Field name="preferred_schedule" initial={a.preferred_schedule??""} required={false} label={t("Schedule","Orari")}/></Form>{btn(t("Submit application","Dërgo aplikimin"),"/me/applications/"+a.id+"/submit")}</>}
 {a.status==="info_requested"&&<Form label={t("Send response","Dërgo përgjigjen")} run={f=>post("/me/applications/"+a.id+"/respond",f)}><Field name="message" label={t("Your response","Përgjigjja juaj")}/></Form>}
 {!["enrolled","closed","declined","withdrawn"].includes(a.status)&&btn(t("Withdraw application","Tërhiq aplikimin"),"/me/applications/"+a.id+"/withdraw")}</>}
 {staff&&<>{a.status==="submitted"&&<button onClick={()=>void review(a.id,"review")}>{t("Start review","Fillo shqyrtimin")}</button>}
 <Form label={t("Add private note","Shto shënim privat")} run={f=>review(a.id,"note",f)}><Field name="message" label={t("Internal note","Shënim i brendshëm")}/></Form>
 {a.status==="under_review"&&<><Form label={t("Request information","Kërko informacion")} run={f=>review(a.id,"request_info",f)}><Field name="message" label={t("Question","Pyetja")}/></Form>{!a.eligibility_result.eligible&&<Form label={t("Override eligibility","Mirato përjashtimin")} run={f=>review(a.id,"override",f)}><Field name="message" label={t("Reason","Arsyeja")}/></Form>}<button onClick={()=>void review(a.id,"decline")}>{t("Decline application","Refuzo aplikimin")}</button></>}
 {["waitlisted","under_review"].includes(a.status)&&<><Form label={t("Set waitlist priority","Vendos prioritetin")} run={f=>review(a.id,a.status==="waitlisted"?"reorder":"waitlist",f)}><Field name="priority" type="number" initial="0" label={t("Priority","Prioriteti")}/></Form><Form label={t("Make offer","Krijo ofertë")} run={f=>post("/admissions/offers",{application_id:a.id,expires_at:new Date(f.expires).toISOString(),reserves_seat:f.reserve==="on"})}><Field name="expires" type="datetime-local" label={t("Offer expires","Oferta skadon")}/><label><input type="checkbox" name="reserve" defaultChecked/>{t("Reserve a seat","Rezervo vendin")}</label></Form></>}</>}</article>)}</section>
 <section><h2>{t("Offers","Ofertat")}</h2>{!data.offers.length&&empty}{data.offers.map(o=>{const a=data.apps.find(x=>x.id===o.application_id);const mins=Math.max(0,Math.ceil((Date.parse(o.expires_at)-clock)/60000));return <article key={o.id}><h3>{a?a.child_name+" · "+a.offering_name:o.application_id}</h3><strong>{state(o.status==="open"&&!mins?"expired":o.status)}</strong><p>{new Date(o.expires_at).toLocaleString(sq?"sq":"en-GB")}{o.status==="open"&&" · "+mins+" min"}</p>{o.status==="open"&&mins>0&&(staff?btn(t("Withdraw offer","Tërhiq ofertën"),"/admissions/offers/"+o.id+"/withdraw"):<>{btn(t("Accept offer","Prano ofertën"),"/me/offers/"+o.id+"/accept")}{btn(t("Decline offer","Refuzo ofertën"),"/me/offers/"+o.id+"/decline")}</>)}</article>})}</section>
 <section><h2>{t("Enrollments","Regjistrimet")}</h2>{!data.enrollments.length&&empty}{data.enrollments.map(e=><article key={e.id}><h3>{childName(e.child_id)} · {offeringName(e.offering_id)}</h3><strong>{state(e.status)}</strong> · {state(e.funding)}
 <ul>{e.pending_reasons.map(p=><li key={p}>{state(p.split(":").pop()??p)} {staff&&p.startsWith("document:")&&btn(t("Mark received","Shëno si të pranuar"),"/admissions/enrollments/"+e.id,{action:"document_received",reason:p.slice(9)})}</li>)}</ul>
 {staff&&<>{e.status==="confirmed"&&btn(t("Activate","Aktivizo"),"/admissions/enrollments/"+e.id,{action:"activate"})}{e.status==="active"&&btn(t("Complete enrollment","Përfundo regjistrimin"),"/admissions/enrollments/"+e.id,{action:"complete"})}
 {["confirmed","active","pending_requirements"].includes(e.status)&&<Form label={t("Update enrollment","Ndrysho regjistrimin")} run={f=>post("/admissions/enrollments/"+e.id,{...f,target_enrollment_id:f.target_enrollment_id||null})}><select aria-label="Action" name="action"><option value="cancel">{t("Cancel","Anulo")}</option><option value="transfer">{t("Transfer","Transfero")}</option></select><Field name="reason" label={t("Reason","Arsyeja")}/><label>{t("Transfer destination","Destinacioni")}<select name="target_enrollment_id"><option value="">—</option>{data.enrollments.filter(x=>x.child_id===e.child_id&&x.offering_id!==e.offering_id&&["confirmed","active"].includes(x.status)).map(x=><option key={x.id} value={x.id}>{offeringName(x.offering_id)}</option>)}</select></label></Form>}
 <Form label={t("Invite to renew","Fto për vazhdim")} run={f=>post("/admissions/renewals",{enrollment_id:e.id,target_offering_id:f.offering_id,expires_at:new Date(f.expires).toISOString()})}>{offeringSelect()}<Field name="expires" type="datetime-local" label={t("Invitation expires","Ftesa skadon")}/></Form></>}</article>)}</section>
 {!staff&&<section><h2>{t("Consents","Pëlqimet")}</h2>{data.children.map(c=><article key={c.id}><h3>{childName(c.id)}</h3>{data.consents.documents.map(d=>{const decision=data.consents.history.find(h=>h.child_id===c.id&&h.consent_document_id===d.id);return <div key={d.id}><h4>{state(d.key)} · v{d.version} · {d.required?t("Required","I detyrueshëm"):t("Optional","Opsional")}</h4><p>{sq?d.text_sq:d.text_en}</p>{btn(decision?.accepted?t("Withdraw consent","Tërhiq pëlqimin"):t("Give consent","Jep pëlqimin"),"/me/consents",{child_id:c.id,consent_document_id:d.id,accepted:!decision?.accepted})}</div>})}</article>)}{data.renewals.map(r=><article key={r.id}><h3>{offeringName(r.target_offering_id)}</h3>{btn(t("Accept renewal invitation","Prano ftesën për vazhdim"),"/me/renewals/"+r.id+"/accept")}</article>)}</section>}
 {staff&&data.owner&&<section><h2>{t("Enrollment policy","Kushtet e regjistrimit")}</h2><Form label={t("Save document checklist","Ruaj listën e dokumenteve")} run={f=>task(()=>call("/admissions/requirements/"+f.offering_id,"PUT",{documents:f.docs.split(",").map(x=>x.trim()).filter(Boolean)}))}>{offeringSelect()}<Field name="docs" required={false} label={t("Required documents (comma-separated)","Dokumentet e kërkuara (ndarë me presje)")}/></Form>
 <details><summary>{t("Consent versions","Versionet e pëlqimeve")}</summary>{data.versions.map(d=><p key={d.id}>{state(d.key)} v{d.version}: {sq?d.text_sq:d.text_en}</p>)}</details>
 <Form label={t("Publish new version","Publiko versionin e ri")} run={f=>post("/admissions/consent-documents",{key:f.key,text_sq:f.text_sq,text_en:f.text_en,required:f.required==="on",effective_from:new Date(f.effective).toISOString()})}><select name="key" aria-label="Consent">{["participation_terms","data_processing","photo_video"].map(k=><option key={k} value={k}>{state(k)}</option>)}</select><Field name="text_sq" label="Shqip"/><Field name="text_en" label="English"/><Field name="effective" type="datetime-local" label={t("Effective from","Në fuqi nga")}/><label><input name="required" type="checkbox"/>{t("Required","I detyrueshëm")}</label></Form></section>}
 </>}</div>;
}
