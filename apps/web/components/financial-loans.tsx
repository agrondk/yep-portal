"use client";
import {useState,useEffect} from "react";
import {useLocale} from "next-intl";
import {api,Form,Input,Pick} from "./finance";
type Row=Record<string,any>;
export function FinancialLoans(){
 const sq=useLocale()==="sq",t=(en:string,al:string)=>sq?al:en;
 const [orgs,O]=useState<Row[]>([]),[org,S]=useState(""),[loans,L]=useState<Row[]>([]),[id,I]=useState(""),[d,D]=useState<Row|null>(null),[parties,P]=useState<Row[]>([]),[accounts,A]=useState<Row[]>([]),[rev,U]=useState(0),[err,E]=useState("");
 const refresh=()=>U(x=>x+1);
 useEffect(()=>{api("/operations/organizations").then((v:Row[])=>{const os=v.filter(o=>o.roles.some((r:string)=>["owner_admin","finance_officer"].includes(r)));O(os);S(os[0]?.id??"")}).catch(e=>E(e.message))},[]);
 useEffect(()=>{let live=true;if(org)Promise.all([api("/loans?org="+org),api("/finance/parties"),api("/finance/accounts")]).then(([ls,ps,as])=>{if(!live)return;L(ls);I(old=>ls.some((l:Row)=>l.id===old)?old:ls[0]?.id??"");P(ps.filter((p:Row)=>p.organization_id===org&&p.type==="lender"));A(as.filter((a:Row)=>a.organization_id===org&&a.active))}).catch(e=>live&&E(e.message));return()=>{live=false}},[org,rev]);
 useEffect(()=>{let live=true;if(id)api("/loans/"+id).then(v=>live&&D(v)).catch(e=>live&&E(e.message));return()=>{live=false}},[id,rev]);
 return <main><h1>{t("Financial loans","Kreditë financiare")}</h1><p>{t("Borrowing and repayment, not equipment checkout.","Huamarrje dhe shlyerje, jo huazim pajisjesh.")}</p>{err&&<p role="alert">{err}</p>}
 <label>{t("Organization","Organizata")} <select value={org} onChange={e=>{S(e.target.value);I("");D(null);P([]);A([]);L([])}}>{orgs.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
 {org&&<><details><summary>{t("Register lender","Regjistro huadhënës")}</summary><Form title={t("Save","Ruaj")} run={async f=>{await api("/finance/parties","POST",{organization_id:org,type:"lender",display_name:f.name});refresh()}}><Input name="name" label={t("Name","Emri")}/></Form></details>
 <details><summary>{t("New loan agreement","Marrëveshje e re")}</summary><Form title={t("Save loan","Ruaj kredinë")} run={async f=>{const v=await api("/loans","POST",f);I(v.id);refresh()}}>
 <Pick name="lender_party_id" label="Lender" items={parties.map(p=>[p.id,p.display_name])}/><Input name="reference" label="Reference"/><Input type="number" name="principal" label="Contract principal"/><Input name="currency" label="Currency" v="EUR"/><Input type="date" name="disbursement_date" label="Start"/><Input type="date" name="maturity_date" label="Maturity"/><Input optional name="interest_terms" label="Interest terms"/><Input optional name="fees_terms" label="Fee terms"/></Form></details></>}
 <label>{t("Agreement","Marrëveshja")} <select value={id} onChange={e=>{I(e.target.value);D(null)}}>{loans.map(l=><option key={l.id} value={l.id}>{l.reference}</option>)}</select></label>
 {d&&d.id===id&&<section><h2>{d.reference} · {d.currency}</h2><p>{t("Outstanding principal","Principal i pashlyer")}: {d.actual.outstanding_principal} · Interest paid: {d.actual.interest} · Fees paid: {d.actual.fee}</p>
 <Form title={t("Post cash movement","Regjistro lëvizjen")} run={async(f,k)=>{await api("/loans/"+id+"/transactions","POST",f,k);refresh()}}>
 <Pick name="kind" label="Type" items={["disbursement","repayment"]}/><Pick name="cash_account_id" label="Cash account" items={accounts.filter(a=>a.currency===d.currency).map(a=>[a.id,a.name])}/><Input type="date" name="day" label="Posting date"/>{["principal","interest","fee"].map(k=><Input key={k} name={k} type="number" label={k} v="0"/>)}</Form>
 <h3>{t("Remaining on effective schedule","Këstet e mbetura sipas planit")}</h3>{d.remaining_installments.map((i:Row)=><p key={i.due_date}>{i.due_date} · Principal {i.principal_repayment} · Interest {i.interest} · Fees {i.fee}</p>)}
 <h3>{t("Actual transactions","Transaksionet faktike")}</h3>{d.transactions.map((e:Row)=><div key={e.id}>{e.date} · {e.type} · {e.amount}</div>)}
 <details><summary>{t("Reverse a posting","Anulo një transaksion")}</summary><Form title="Reverse entire payment" run={async(f,k)=>{const {pid,...body}=f;await api("/loans/"+id+"/transactions/"+pid+"/reverse","POST",body,k);refresh()}}>
 <Pick name="pid" label="Payment" items={[...new Map<string,string>(d.transactions.filter((e:Row)=>!e.reverses_id&&!d.transactions.some((r:Row)=>r.reverses_id===e.id)).map((e:Row)=>[e.payment_id,e.date+" · "+e.payment_id])).entries()]}/><Input type="date" name="day" label="Reversal date"/><Input name="reason" label="Reason"/></Form></details>
 <h3>{t("Planned installments","Këstet e planifikuara")}</h3>{d.versions.map((v:Row)=><details key={v.id}><summary>v{v.version} · {v.effective_from}</summary>{v.installments.map((i:Row)=><p key={i.id}>{i.due_date} · Principal {i.principal_due} · Interest {i.interest_due} · Fees {i.fees_due}</p>)}</details>)}
 <Form title="Save new schedule version" run={async f=>{const installments=f.rows.trim().split(/\r?\n/).map(line=>{const [due_date,principal_due,interest_due,fees_due,...rest]=line.split(",").map(v=>v.trim());if(rest.length||!fees_due)throw Error("Enter four values per row.");return {due_date,principal_due,interest_due,fees_due}});await api("/loans/"+id+"/schedules","POST",{effective_from:f.effective_from,installments});refresh()}}>
 <Input name="effective_from" type="date" label="Effective from"/><label>One installment per line: YYYY-MM-DD, principal, interest, fees<textarea required name="rows"/></label></Form></section>}</main>
}
