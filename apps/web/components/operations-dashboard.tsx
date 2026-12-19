"use client";
import {useEffect,useState} from "react";
import {useLocale} from "next-intl";
import {Link} from "@/i18n/navigation";
import {api} from "./finance";

type Org={id:string;name:string;roles:string[]};
type Queue={as_of:string;timezone:string;metrics:Record<string,number>;definitions:Record<string,string>;pending_reasons:Record<string,number>};
const areas=[
 ["applications_to_review","Applications to review","Aplikimet për shqyrtim","/admin/admissions"],
 ["pending_enrollments","Pending enrollments","Regjistrimet në pritje","/admin/admissions"],
 ["expiring_offers","Offers expiring within 24 hours","Ofertat që skadojnë brenda 24 orëve","/admin/admissions"],
 ["school_confirmations","Sessions awaiting confirmation","Seancat në pritje të konfirmimit","/partners"],
 ["renewals","Agreements expiring within 30 days","Marrëveshjet që skadojnë brenda 30 ditëve","/partners"],
 ["low_stock","Items below minimum stock","Artikujt nën stokun minimal","/inventory"],
 ["over_capacity","Offerings over capacity","Ofertat mbi kapacitet","/admin/admissions"],
 ["room_conflicts","Overlapping room bookings","Rezervimet e mbivendosura","/schedule"],
] as const;

export function OperationsDashboard(){
 const sq=useLocale()==="sq";
 const [orgs,setOrgs]=useState<Org[]>([]),[org,setOrg]=useState(""),[rev,refresh]=useState(0);
 const [queue,setQueue]=useState<Queue|null>(null),[error,setError]=useState(""),[loaded,setLoaded]=useState(false);
 useEffect(()=>{let live=true;api("/operations/organizations").then((all:Org[])=>{
   if(!live)return;const allowed=all.filter(o=>o.roles.some(r=>["owner_admin","operations_coordinator"].includes(r)));
   setOrgs(allowed);setOrg(allowed[0]?.id??"");setLoaded(true);
 }).catch(e=>live&&setError(e.message));return()=>{live=false}},[]);
 useEffect(()=>{let live=true;if(org){api("/dashboards/operations?org="+org).then((v:Queue)=>{
   if(live)setQueue(v);
 }).catch(e=>live&&setError(e.message))}return()=>{live=false}},[org,rev]);
 return <main><h1>{sq?"Puna operative sot":"Operations today"}</h1>
 {error&&<p role="alert">{error}</p>}
 {loaded&&!org&&<p>{sq?"Nuk keni qasje në këtë panel.":"No organization available for this dashboard."}</p>}
 {org&&<><label>{sq?"Organizata":"Organization"} <select value={org} onChange={e=>{setQueue(null);setError("");setOrg(e.target.value)}}>
 {orgs.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
 <button onClick={()=>{setQueue(null);setError("");refresh(x=>x+1)}}>{sq?"Rifresko":"Refresh"}</button></>}
 {org&&!queue&&!error&&<p role="status">{sq?"Duke ngarkuar…":"Loading…"}</p>}
 {queue&&<><p>{sq?"Përditësuar më":"As of"} {new Date(queue.as_of).toLocaleString(sq?"sq":"en",{timeZone:queue.timezone})} ({queue.timezone})</p>
 <dl>{areas.map(([key,en,al,href])=><div key={key}><dt><Link href={href}>{sq?al:en}</Link></dt>
 <dd><strong>{queue.metrics[key]}</strong> · {queue.definitions[key]}</dd></div>)}</dl>
 {Object.keys(queue.pending_reasons).length>0&&<section><h2>{sq?"Arsyet e pritjes":"Pending requirements"}</h2>
 <ul>{Object.entries(queue.pending_reasons).map(([why,n])=><li key={why}>{why}: {n}</li>)}</ul></section>}</>}</main>
}
