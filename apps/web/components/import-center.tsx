"use client";
import {useState,useEffect} from "react";
import {useLocale} from "next-intl";
import {api,Form,Input,Pick} from "./finance";
import {API_URL} from "@/lib/api/client";
type Job={id:string;filename:string;status:string;headers:string[];mapping:Record<string,string>;values:Record<string,Record<string,string>>};
type Row={id:string;row_no:number;status:string;message:string;normalized:Record<string,string>;prior:Record<string,string>|null;reviewed:boolean};
type Org={id:string;name:string;roles:string[]};
export function ImportCenter(){
 const sq=useLocale()==="sq", t=(en:string,al:string)=>sq?al:en;
 const [orgs,O]=useState<Org[]>([]),[org,S]=useState(""),[jobs,J]=useState<Job[]>([]),[id,I]=useState(""),[rows,R]=useState<Row[]>([]),[err,E]=useState(""),[rev,V]=useState(0),[busy,B]=useState(false);
 const job=jobs.find(j=>j.id===id),base="/imports/"+id;
 useEffect(()=>{api("/operations/organizations").then((all:Org[])=>{const v=all.filter(o=>o.roles.some(r=>["owner_admin","operations_coordinator"].includes(r)));O(v);S(v[0]?.id??"")}).catch(e=>E(e.message))},[]);
 useEffect(()=>{let live=true;if(org)api("/imports/jobs?org="+org).then((v:Job[])=>{if(live){J(v);I(old=>v.some(j=>j.id===old)?old:v[0]?.id??"")}}).catch(e=>live&&E(e.message));return()=>{live=false}},[org,rev]);
 useEffect(()=>{let live=true;if(id)api(base+"/rows").then((v:Row[])=>live&&R(v)).catch(e=>live&&E(e.message));return()=>{live=false}},[base,id,rev]);
 async function action(path:string){await api(base+path,"POST");V(n=>n+1)}
 return <main><h1>{t("Historical import center","Importimi i të dhënave historike")}</h1>
 <p>{t("Available profile: historical locations. Previewing never creates a location. Confirmed new locations are inactive.","Profili: lokacionet historike. Parapamja nuk krijon lokacione. Lokacionet e importuara janë joaktive.")}</p>
 {err&&<p role="alert">{err}</p>}<label>{t("Organization","Organizata")} <select value={org} onChange={e=>{S(e.target.value);J([]);I("");R([])}}>{orgs.map(o=><option value={o.id} key={o.id}>{o.name}</option>)}</select></label>
 {org&&<form onSubmit={async e=>{e.preventDefault();if(busy)return;B(true);E("");try{const data=new FormData(e.currentTarget),q=new URLSearchParams({org});for(const k of ["sheet","encoding","header","path","widths","delimiter"]){if(data.get(k))q.set(k,String(data.get(k)));data.delete(k)}const csrf=decodeURIComponent(document.cookie.split("; ").find(v=>v.startsWith("yep_csrf="))?.slice(9)??"");const res=await fetch(API_URL+"/imports/upload?"+q,{method:"POST",credentials:"include",headers:{"X-CSRF-Token":csrf},body:data});const body=await res.json();if(!res.ok)throw Error(body.message??res.statusText);I(body[0].id);V(n=>n+1)}catch(ex){E((ex as Error).message)}finally{B(false)}}}>
 <input type="file" name="files" aria-label="Import files" required multiple/><details><summary>{t("File options","Opsionet e skedarit")}</summary><Input name="sheet" label="Sheet" optional/><Input name="header" type="number" label="Header row" v="1"/><Pick optional name="encoding" label="Encoding" items={["utf-8-sig","cp1250","cp1252","iso8859_2"]}/><Input name="delimiter" label="Delimiter" optional/><Input name="widths" label="Fixed column widths" optional/><Input name="path" label="JSON / XML record path" optional/></details><button disabled={busy}>{t("Upload for review","Ngarko për shqyrtim")}</button></form>}
 <h2>{t("Jobs","Importet")}</h2><select aria-label="Import job" value={id} onChange={e=>{I(e.target.value);R([])}}>{jobs.map(j=><option value={j.id} key={j.id}>{j.filename} · {j.status}</option>)}</select>
 {job&&<section key={id}>{!["committed","rolled_back"].includes(job.status)&&<>
 <Form title={t("Save mapping and preview","Ruaj lidhjet dhe shfaq parapamjen")} run={async f=>{const {aliases,...fields}=f;await api(base+"/mapping","PUT",{mapping:Object.fromEntries(Object.entries(fields).filter(([,v])=>v)),values:JSON.parse(aliases||"{}")});await action("/preview")}}>
 {["source_key","name","type","address"].map(k=><label key={k}>{k}<select name={k} defaultValue={job.mapping[k]??""} required={k!=="address"}><option value="">—</option>{job.headers.map(h=><option key={h}>{h}</option>)}</select></label>)}
 <Input name="aliases" optional label={'Value aliases (JSON), e.g. {"type":{"Qendra":"center"}}'} v={JSON.stringify(job.values)}/></Form></>}
 {job.status==="previewed"&&<p>{t("Compare the proposed values with the previous values before confirming.","Krahasoni vlerat e propozuara me ato të mëparshme para konfirmimit.")} <a href={API_URL+base+"/errors.csv"}>Errors CSV</a></p>}
 <table><thead><tr>{["#","Status","Proposed","Before","Review"].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{rows.map(r=><tr key={r.id}><td>{r.row_no}</td><td>{r.status}{r.reviewed?" ✓":""}</td><td>{JSON.stringify(r.normalized)}</td><td>{r.prior?JSON.stringify(r.prior):"—"}</td><td>{r.message}{job.status==="previewed"&&["error","needs_review"].includes(r.status)&&<Form title={t("Apply decision","Ruaj vendimin")} run={async f=>action("/rows/"+r.row_no+"/resolve?action="+f.decision)}><Pick name="decision" label="Decision" items={r.status==="error"?["skip"]:["skip","accept"]}/></Form>}</td></tr>)}</tbody></table>
 {job.status==="previewed"&&<Form title={t("Confirm import","Konfirmo importimin")} run={async()=>action("/commit?confirm=true")}><label><input required type="checkbox"/>{t("I reviewed this batch.","E shqyrtova këtë grup.")}</label></Form>}
 {job.status!=="rolled_back"&&<Form title={t("Roll back job","Zhbëj importin")} run={async()=>action("/rollback")}><label><input required type="checkbox"/>{t("Confirm rollback","Konfirmo zhbërjen")}</label></Form>}</section>}</main>
}
