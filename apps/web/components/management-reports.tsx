"use client";
import {useEffect,useState} from "react";
import {api,Form,Input,Pick} from "./finance";

type Org={id:string;name:string;roles:string[]};
type Result={start:string;end:string;period:string;timezone:string;as_of:string;population:string;metrics:Record<string,number>;definitions:Record<string,string>};
export function ManagementReports(){
 const [orgs,set]=useState<Org[]>([]),[report,R]=useState<Result|null>(null),[error,E]=useState("");
 useEffect(()=>{api("/operations/organizations").then((v:Org[])=>set(v.filter(o=>o.roles.some(r=>["owner_admin","operations_coordinator"].includes(r))))).catch(e=>E(e.message))},[]);
 return <main><h1>Enrollment and delivery</h1>{error&&<p role="alert">{error}</p>}
 <Form title="Run report" run={async f=>{R(null);const q=new URLSearchParams(Object.entries(f).filter(([,v])=>v));R(await api("/reports/enrollment-delivery?"+q))}}>
 <Pick label="Organization" name="org" items={orgs.map(o=>[o.id,o.name])}/><Pick label="Period" name="period" items={["MTD","YTD","custom"]}/><Input label="Through" name="end" type="date" v={new Date().toLocaleDateString("en-CA")}/><Input optional label="Start (custom range)" name="start" type="date"/>
 </Form>{report&&<section><h2>{report.period}: {report.start} – {report.end}</h2><p>{report.population}. Timezone: {report.timezone}. As of {report.as_of}.</p><dl>{Object.entries(report.metrics).map(([k,v])=><div key={k}><dt>{k.replaceAll("_"," ")}</dt><dd><strong>{v}</strong> · {report.definitions[k]}</dd></div>)}</dl><button onClick={()=>window.print()}>Print report</button></section>}</main>
}
