import { getLocale, getTranslations } from "next-intl/server";
import { AuthForm } from "@/components/auth-form";
import { AuthShell } from "@/components/auth-shell";
import { Link } from "@/i18n/navigation";

export default async function Page() {
  const t = await getTranslations();
  const locale = await getLocale();
  return <AuthShell title={t("welcome")}>
    <AuthForm mode="login" />
    <div className="form-links"><Link href="/demo/enrollment">
      {locale === "sq" ? "Hap prezantimin e regjistrimeve →" : "Open enrollment demo →"}
    </Link></div>
  </AuthShell>;
}
