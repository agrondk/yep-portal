"use client";
import {useEffect,useState} from "react";
import {useLocale} from "next-intl";
import {api,Form,Pick,Input} from "./finance";

type Row=Record<string,any>;
export function Surveys(){
 const sq=useLocale()==="sq",t=(en:string,al:string)=>sq?al:en;
 const [orgs,O]=useState<Row[]>([]),[org,S]=useState(""),[templates,T]=useState<Row[]>([]),[starters,B]=useState<Row[]>([]),[target,A]=useState<Row>({}),[campaigns,C]=useState<Row[]>([]),[draft,D]=useState<Row|null>(null),[tid,I]=useState(""),[rev,V]=useState(0),[error,E]=useState("");
 const refresh=()=>V(v=>v+1);
 useEffect(()=>{api("/operations/organizations").then((v:Row[])=>{const ok=v.filter(o=>o.roles.some((r:string)=>["owner_admin","operations_coordinator"].includes(r)));O(ok);S(ok[0]?.id??"")}).catch(e=>E(e.message))},[]);
 useEffect(()=>{let live=true;if(org)Promise.all(["templates","starters","targets","campaigns"].map(k=>api("/surveys/"+k+"?org="+org))).then(([ts,bs,as,cs])=>{if(!live)return;T(ts);B(bs);A(as);C(cs);I(old=>ts.some((v:Row)=>v.id===old&&v.status==="active")?old:ts.find((v:Row)=>v.status==="active")?.id??"")}).catch(e=>live&&E(e.message));return()=>{live=false}},[org,rev]);
 const tpl=templates.find(v=>v.id===tid),label=(v:Row)=>v[sq?"title_sq":"title_en"];
 function edit(v:Row){D({...v,questions:v.questions.map(({id,template_id,position,...q}:Row)=>q)})}
 return <main><h1>{t("Satisfaction surveys","Anketat e kënaqësisë")}</h1>{error&&<p role="alert">{error}</p>}
 <label>{t("Organization","Organizata")} <select value={org} onChange={e=>{S(e.target.value);D(null);T([]);C([]);I("");B([]);A({})}}>{orgs.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
 <h2>{t("Start a draft","Krijo një draft")}</h2>{starters.map(s=><button key={s.key} onClick={()=>edit(s)}>{label(s)}</button>)}
 {draft&&<Form key={org+draft.key+(draft.id??"")} title={t("Save new draft version","Ruaj versionin e ri")} run={async f=>{
 await api("/surveys/templates?org="+org,"POST",{key:f.key,title_en:f.title_en,title_sq:f.title_sq,audience:draft.audience,anonymous:f.anonymous==="yes",questions:draft.questions});D(null);refresh()}}>
 <Input name="key" label={t("Template key","Kodi")} v={draft.key}/><Input name="title_en" label="English" v={draft.title_en}/><Input name="title_sq" label="Shqip" v={draft.title_sq}/>
 <label>{t("Anonymous","Anonime")}<select name="anonymous" defaultValue={draft.anonymous?"yes":"no"}><option value="yes">{t("Yes","Po")}</option><option value="no">{t("No","Jo")}</option></select></label>
 {draft.questions.map((q:Row,i:number)=><fieldset key={i}><legend>{i+1}. {q.type} · {q.metric_tag}</legend>{["text_en","text_sq"].map(k=><label key={k}>{k==="text_sq"?"Shqip":"English"}<input required value={q[k]} onChange={e=>D({...draft,questions:draft.questions.map((x:Row,j:number)=>j===i?{...x,[k]:e.target.value}:x)})}/></label>)}
 <button type="button" onClick={()=>D({...draft,questions:draft.questions.filter((_:Row,j:number)=>i!==j)})}>{t("Remove","Hiq")}</button></fieldset>)}
 <button type="button" onClick={()=>D({...draft,questions:[...draft.questions,{type:"text",metric_tag:"other",required:false,options:[],text_sq:"",text_en:""}]})}>{t("Add comment question","Shto pyetje për koment")}</button></Form>}
 <h2>{t("Template versions","Versionet e anketave")}</h2>{templates.map(v=><details key={v.id}><summary>{label(v)} · v{v.version} · {v.status}</summary><ol>{v.questions.map((q:Row)=><li key={q.id}>{q.text_en} / {q.text_sq}</li>)}</ol><button onClick={()=>edit(v)}>{t("Revise","Rishiko")}</button>{v.status==="draft"&&<Form title={t("Activate version","Aktivizo versionin")} run={async()=>{await api("/surveys/templates/"+v.id+"/activate","POST");refresh()}}>{null}</Form>}</details>)}
 <h2>{t("Campaigns","Fushatat")}</h2><label>{t("Active template","Anketa aktive")}<select value={tid} onChange={e=>I(e.target.value)}>{templates.filter(v=>v.status==="active").map(v=><option key={v.id} value={v.id}>{label(v)} · v{v.version}</option>)}</select></label>
 {tpl&&<Form key={tid} title={t("Prepare invitations","Përgatit ftesat")} run={async f=>{await api("/surveys/campaigns?org="+org,"POST",{template_id:tid,target_id:f.target_id,open_from:new Date(f.start).toISOString(),open_until:new Date(f.end).toISOString()});refresh()}}>
 <Pick name="target_id" label={tpl.audience==="guardian"?t("Offering","Oferta"):t("School","Shkolla")} items={(target[tpl.audience]??[]).map((v:Row)=>[v.id,v.label])}/><Input type="datetime-local" name="start" label={t("Opens (local time)","Hapet (ora lokale)")}/><Input type="datetime-local" name="end" label={t("Closes (local time)","Mbyllet (ora lokale)")}/></Form>}
 {campaigns.map(c=><article key={c.id}><h3>{label(templates.find(v=>v.id===c.template_id)??{})}</h3><p>{c.status} · {c.invitation_count} {t("prepared invitations","ftesa të përgatitura")} · {new Date(c.open_until).toLocaleString()}</p>{c.status==="scheduled"&&<Form title={t("Open and queue invitations","Hap dhe vendos ftesat në radhë")} run={async()=>{await api("/surveys/campaigns/"+c.id+"/open","POST");refresh()}}>{null}</Form>}</article>)}</main>
}
