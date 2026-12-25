"use client";
import {useEffect,useState} from "react";
import {useLocale} from "next-intl";
import {Link} from "@/i18n/navigation";
import {API_URL} from "@/lib/api/client";
export function AdmissionsLinks(){
 const sq=useLocale()==="sq";
 const [roles,setRoles]=useState<string[]>([]);
 useEffect(()=>{fetch(API_URL+"/me",{credentials:"include"}).then(r=>r.ok?r.json():null).then(d=>setRoles(d?.roles??[])).catch(()=>{})},[]);
 return <nav className="form-links" aria-label={sq?"Pranimet":"Admissions"}>
 {roles.length>0&&<Link href="/communications">{sq?"Komunikimi":"Communications"}</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator"].includes(r))&&<Link href="/surveys">{sq?"Anketat":"Satisfaction surveys"}</Link>}
 {roles.some(r=>["owner_admin","finance_officer"].includes(r))&&<Link href="/loans">{sq?"Kreditë financiare":"Financial loans"}</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator"].includes(r))&&<Link href="/imports">{sq?"Importet historike":"Historical imports"}</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator"].includes(r))&&<Link href="/operations-dashboard">{sq?"Puna operative sot":"Operations today"}</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator"].includes(r))&&<Link href="/management-reports">{sq?"Regjistrimet dhe seancat":"Enrollment and delivery"}</Link>}
 {roles.some(r=>["owner_admin","finance_officer"].includes(r))&&<Link href="/franchise">{sq?"Raportet e franshizës":"Franchise reporting"}</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator","finance_officer","instructor"].includes(r))&&<><Link href="/inventory">{sq?"Inventari":"Inventory"}</Link><Link href="/expenses">{sq?"Shpenzimet":"Expenses"}</Link></>}
 {roles.some(r=>["owner_admin","operations_coordinator","finance_officer","instructor"].includes(r))&&<Link href="/staff">{sq?"Stafi dhe orët":"Staff and hours"} →</Link>}
 {roles.some(r=>["owner_admin","finance_officer","guardian","school_coordinator"].includes(r))&&<Link href="/finance">{sq?"Faturat dhe pagesat":"Invoices and payments"} →</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator","school_coordinator"].includes(r))&&<Link href="/partners">{sq?"Shkollat dhe partnerët":"Schools and partners"} →</Link>}
 {roles.includes("guardian")&&<Link href="/family">{sq?"Familja ime dhe regjistrimet":"My family and enrollments"} →</Link>}
 {roles.some(r=>["owner_admin","operations_coordinator"].includes(r))&&<Link href="/admin/admissions">{sq?"Menaxhimi i pranimeve":"Admissions desk"} →</Link>}</nav>
}
