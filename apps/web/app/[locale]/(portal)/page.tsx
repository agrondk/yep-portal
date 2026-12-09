import { Activity, Database, ShieldCheck } from "lucide-react";
import { getLocale, getTranslations } from "next-intl/server";
import { Link } from "@/i18n/navigation";
import { AdmissionsLinks } from "@/components/admissions-links";

export default async function Page() {
  const t = await getTranslations();
  const locale = await getLocale();
  return <>
    <div className="page-head"><div><h1>{t("dashboard")}</h1><p>{t("subtitle")}</p></div><span className="status">M00</span></div>
    <div className="form-links"><Link href="/demo/enrollment">
      {locale === "sq" ? "Hap prezantimin e regjistrimeve →" : "Open enrollment demo →"}
    </Link></div>
    <AdmissionsLinks/>
    <div className="form-links"><Link href="/learning">{locale==="sq"?"Hap hapësirën mësimore":"Open learning workspace"} →</Link></div>
    <div className="form-links"><Link href="/schedule">{locale==="sq"?"Hap orarin e klasave":"Open class schedule"} →</Link></div>
    <div className="grid">
      <article className="card"><div className="card-icon"><ShieldCheck/></div><h3>{t("foundation")}</h3><p>{t("foundationText")}</p></article>
      <article className="card"><div className="card-icon"><Database/></div><h3>PostgreSQL</h3><p>Structured, scoped records with append-only audit history.</p></article>
      <article className="card"><div className="card-icon"><Activity/></div><h3>System health</h3><p>Background jobs, private files and the notification outbox are connected.</p></article>
    </div>
  </>;
}
