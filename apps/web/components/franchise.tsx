"use client";
import {useEffect,useState} from "react";
import {api,Form,Input,Pick} from "./finance";
import {API_URL} from "@/lib/api/client";

type Row=Record<string,any>;
const root="/franchise";
const bases:Record<string,string[]>={fixed_periodic:["period"],percent_of_revenue:["invoiced","paid"],per_student:["children"],per_group:["groups"],per_kit:["kits"],other:["sessions","enrollments"]};
export function Franchise(){
 const [orgs,os]=useState<Row[]>([]),[org,O]=useState(""),[agreements,A]=useState<Row[]>([]),[aid,I]=useState("");
 const [suppliers,S]=useState<Row[]>([]),[rules,R]=useState<Row[]>([]),[reports,H]=useState<Row[]>([]),[kind,K]=useState("per_student");
 const [revision,U]=useState(0),[error,E]=useState(""),[message,M]=useState("");
 const refresh=()=>U(x=>x+1);
 useEffect(()=>{api("/operations/organizations").then((list:Row[])=>{const allowed=list.filter(o=>o.roles.some((r:string)=>["owner_admin","finance_officer"].includes(r)));os(allowed);O(allowed[0]?.id??"")}).catch(e=>E(e.message))},[]);
 useEffect(()=>{let active=true;if(org)Promise.all([api(root+"/agreements?org="+org),api("/suppliers?org="+org)]).then(([a,s])=>{if(active){A(a);S(s);I(v=>a.some((i:Row)=>i.id===v)?v:a[0]?.id??"")}}).catch(e=>active&&E(e.message));return()=>{active=false}},[org,revision]);
 useEffect(()=>{let active=true;if(aid)Promise.all(["rules","reports"].map(k=>api(root+"/"+k+"?agreement_id="+aid))).then(([r,h])=>{if(active){R(r);H(h)}}).catch(e=>active&&E(e.message));return()=>{active=false}},[aid,revision]);
 const owner=orgs.find(o=>o.id===org)?.roles.includes("owner_admin");
 return <main><h1>Franchise reporting</h1><p>Big Builders · Bricks Challenge · Algo Play · Galileo Technic. All other programs are excluded.</p>
 {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
 <label>Organization <select value={org} onChange={e=>{O(e.target.value);I("");A([]);H([]);R([]);S([]);M("")}}>{orgs.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
 {owner&&<details><summary>New franchise agreement</summary>{!suppliers.length?<p>Create the franchisor as a supplier in Expenses first.</p>:<Form title="Save agreement" run={async f=>{const a=await api(root+"/agreements?org="+org,"POST",{...f,end_date:f.end_date||null});I(a.id);refresh()}}>
 <Pick name="franchisor_party_id" label="Franchisor" items={suppliers.map(s=>[s.id,s.display_name])}/><Input name="start_date" type="date" label="Agreement starts"/><Input optional name="end_date" type="date" label="Ends"/><Input name="notes" optional label="Terms / notes"/></Form>}</details>}
 {agreements.length>0&&<label>Agreement <select value={aid} onChange={e=>{I(e.target.value);H([]);R([])}}>{agreements.map(a=><option key={a.id} value={a.id}>{suppliers.find(s=>s.id===a.franchisor_party_id)?.display_name} · {a.start_date} · {a.currency}</option>)}</select></label>}
 {aid&&<><h2>Fee rules</h2>{!rules.length&&<p>Terms not configured. Reports can be previewed but no fee is calculated.</p>}{rules.map(r=><p key={r.id}>{r.basis_definition}: {r.rate_or_amount} × {r.basis} ({r.period}, from {r.valid_from})</p>)}
 {owner&&<details><summary>Add fee rule</summary><Form title="Save rule" run={async f=>{await api(root+"/rules","POST",{...f,type:kind,valid_to:f.valid_to||null,agreement_id:aid});refresh()}}>
 <label>Fee type <select value={kind} onChange={e=>K(e.target.value)}>{Object.keys(bases).map(k=><option key={k}>{k}</option>)}</select></label><Pick name="basis" label="Basis" items={bases[kind]}/><Input name="basis_definition" label="Contract definition"/><Input name="rate_or_amount" type="number" label="Amount in EUR or percent"/><Pick name="period" label="Calendar period" items={["monthly","quarterly","yearly"]}/><Input type="date" name="valid_from" label="Effective from"/><Input optional type="date" name="valid_to" label="Effective through"/></Form></details>}
 <h2>Generate report</h2><p>Use a full calendar month, quarter or year for its corresponding fee rules. Children are counted once overall; a child can have multiple enrollments. Groups have members or delivered sessions in the period. Invoiced means gross attributed invoice lines. Paid means their share of allocated, unreversed receipts.</p>
 <Form title="Generate new version" run={async f=>{await api(root+"/reports/generate?agreement_id="+aid+"&from="+f.from+"&to="+f.to,"POST");refresh()}}><Input name="from" type="date" label="From"/><Input name="to" type="date" label="Through"/></Form>
 <h2>Report history</h2>{reports.map(r=><details key={r.id}><summary>{r.period_start} – {r.period_end} · v{r.version} · {r.status}</summary><p>{r.snapshot.terms}</p><table><thead><tr>{["Scope","Children","Enrollments","Groups","Sessions","Kits","Invoiced €","Paid €"].map(k=><th key={k}>{k}</th>)}</tr></thead><tbody>{Object.entries(r.snapshot.metrics).map(([k,m])=><tr key={k}><th>{k}</th>{["children","enrollments","groups","sessions","kits","invoiced","paid"].map(c=><td key={c}>{(m as Row)[c]}</td>)}</tr>)}</tbody></table>
 {r.snapshot.fees.map((f:Row)=><p key={f.rule}>{f.definition}: {f.value} {f.basis} at {f.rate} = €{f.amount}</p>)}
 {["csv","xlsx","pdf"].map(fmt=><a key={fmt} href={API_URL+root+"/reports/"+r.id+"/export?format="+fmt}>Download {fmt.toUpperCase()} </a>)}
 {(r.status==="draft"?["finalize"]:r.status==="final"?["submit","create-fee-bill"]:["create-fee-bill"]).map(action=><Form key={action} title={action} run={async()=>{const result=await api(root+"/reports/"+r.id+"/"+action,"POST");M(result.document_id?"Draft supplier bill: "+result.document_id:"Report "+result.status);refresh()}}>{null}</Form>)}</details>)}</>}</main>
}
