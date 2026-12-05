"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useLocale } from "next-intl";
import { Link, usePathname } from "@/i18n/navigation";

const programs = ["Robotics Lab", "Creative Coding"] as const;
type Program = typeof programs[number];
const capacities: Record<Program, number> = { "Robotics Lab": 2, "Creative Coding": 1 };
const stages = ["submitted", "review", "waitlist", "offered", "accepted", "enrolled"] as const;
type Stage = typeof stages[number];
type Entry = { id: string; student: string; guardian: string; program: Program; stage: Stage };
const initial: Entry[] = [
  { id: "101", student: "Era Demo", guardian: "Arta Demo", program: "Robotics Lab", stage: "submitted" },
  { id: "102", student: "Luan Demo", guardian: "Dren Demo", program: "Robotics Lab", stage: "enrolled" },
  { id: "103", student: "Bora Demo", guardian: "Rina Demo", program: "Creative Coding", stage: "offered" },
];
const storageKey = "yep.presentation.enrollment.v1";
const copy = {
  en: {
    title: "Enrollment", demo: "Presentation mode", desc: "Sample families · Changes stay in this browser tab.",
    list: "Applications", seats: "Seats by program", new: "New application", reset: "Restart demo",
    resetAsk: "Restore the sample applications and clear this walkthrough?", yes: "Restore samples", cancel: "Cancel",
    student: "Student", guardian: "Guardian", program: "Program", status: "Status", open: "View application",
    back: "All applications", submit: "Submit application", consent: "Record the guardian’s agreement to participate",
    review: "Start review", offer: "Issue offer", accept: "Accept as guardian", confirm: "Confirm enrollment",
    wait: "Add to waiting list", withdraw: "Release offer", free: "available", done: "Enrollment confirmed",
    terms: "Participation agreement", confirmed: "The seat is confirmed in the program register.",
    full: "All seats are held or confirmed. This application can join the waiting list.",
    names: ["Submitted", "In review", "Waiting list", "Offer issued", "Offer accepted", "Enrolled"],
    missing: "Application unavailable", login: "Portal login", reserved: "Held", enrolled: "Enrolled",
    note: "Use fictional names for this walkthrough.", invalid: "Enter both names.", waiting: "First in line receives the next available offer.",
  },
  sq: {
    title: "Regjistrimet", demo: "Prezantim", desc: "Familje shembull · Ndryshimet ruhen në këtë skedë të shfletuesit.",
    list: "Aplikimet", seats: "Vendet sipas programit", new: "Aplikim i ri", reset: "Rinis prezantimin",
    resetAsk: "Të rikthehen aplikimet shembull dhe të pastrohet ky prezantim?", yes: "Rikthe shembujt", cancel: "Anulo",
    student: "Nxënësi", guardian: "Kujdestari", program: "Programi", status: "Statusi", open: "Shiko aplikimin",
    back: "Të gjitha aplikimet", submit: "Dorëzo aplikimin", consent: "Regjistro pëlqimin e kujdestarit për pjesëmarrje",
    review: "Fillo shqyrtimin", offer: "Dërgo ofertë", accept: "Prano si kujdestar", confirm: "Konfirmo regjistrimin",
    wait: "Shto në listën e pritjes", withdraw: "Liro vendin", free: "të lira", done: "Regjistrimi u konfirmua",
    terms: "Pëlqimi për pjesëmarrje", confirmed: "Vendi është konfirmuar në regjistrin e programit.",
    full: "Të gjitha vendet janë të rezervuara ose të konfirmuara. Aplikimi mund të hyjë në listën e pritjes.",
    names: ["Dorëzuar", "Në shqyrtim", "Në pritje", "Ofertë e dërguar", "Ofertë e pranuar", "Regjistruar"],
    missing: "Aplikimi nuk gjendet", login: "Hyr në portal", reserved: "Të rezervuara", enrolled: "Të regjistruar",
    note: "Përdorni emra të trilluar për këtë prezantim.", invalid: "Plotësoni të dy emrat.", waiting: "Aplikimi i parë në pritje merr ofertën e radhës.",
  },
};

function validEntry(value: unknown): value is Entry {
  if (!value || typeof value !== "object") return false;
  const row = value as Entry;
  return [row.student, row.guardian, row.id].every(v => typeof v === "string")
    && programs.includes(row.program) && stages.includes(row.stage);
}

function occupancy(rows: Entry[], program: Program) {
  const members = rows.filter(row => row.program === program);
  const held = members.filter(row => row.stage === "offered" || row.stage === "accepted").length;
  const enrolled = members.filter(row => row.stage === "enrolled").length;
  return { held, enrolled, free: capacities[program] - held - enrolled };
}

export function EnrollmentDemo() {
  const locale = useLocale();
  const path = usePathname();
  const t = locale === "sq" ? copy.sq : copy.en;
  const [rows, setRows] = useState<Entry[]>(initial);
  const [view, setView] = useState("");
  const [ready, setReady] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
      if (Array.isArray(saved) && saved.every(validEntry)) setRows(saved);
    } catch { /* A fresh sample register works when storage is unavailable. */ }
    function navigate() {
      setView(window.location.hash.slice(1));
      setConsent(false);
      setError(false);
      setResetting(false);
    }
    navigate();
    setReady(true);
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  useEffect(() => {
    if (ready) {
      try { sessionStorage.setItem(storageKey, JSON.stringify(rows)); } catch { /* In-memory walkthrough. */ }
    }
  }, [rows, ready]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const student = String(data.get("student")).trim();
    const guardian = String(data.get("guardian")).trim();
    const program = programs.find(value => value === data.get("program"));
    if (!student || !guardian || !program) { setError(true); return; }
    const id = crypto.randomUUID();
    setRows(previous => [...previous, { id, student, guardian, program, stage: "submitted" }]);
    window.location.hash = id;
  }
  const entry = rows.find(row => row.id === view);
  const label = (stage: Stage) => t.names[stages.indexOf(stage)];
  function advance(to: Stage) {
    if (!entry) return;
    setRows(previous => previous.map(row => {
      if (row.id !== entry.id || row.stage !== entry.stage) return row;
      if (to === "offered" && occupancy(previous, row.program).free <= 0) return row;
      return { ...row, stage: to };
    }));
  }
  const firstWaiting = entry && rows.find(row => row.program === entry.program && row.stage === "waitlist");
  const canOffer = entry && occupancy(rows, entry.program).free > 0 && (!firstWaiting || firstWaiting.id === entry.id);
  return <main className="admission-demo">
    <header className="admission-bar"><b>Young Engineers Prishtina</b><nav>
      <Link href="/login">{t.login}</Link><Link href={path + (view ? "#" + view : "")} locale={locale === "sq" ? "en" : "sq"}>{locale === "sq" ? "English" : "Shqip"}</Link>
    </nav></header>
    <div className="admission-body">
      <small>{t.demo}</small><h1>{t.title}</h1><p>{t.desc}</p>
      <nav className="admission-tabs" aria-label={t.title}>
        <a href="#applications" aria-current={!view || view === "applications" || entry ? "page" : undefined}>{t.list}</a>
        <a href="#seats" aria-current={view === "seats" ? "page" : undefined}>{t.seats}</a>
        <a href="#new" aria-current={view === "new" ? "page" : undefined}>+ {t.new}</a>
      </nav>
      <section className="admission-panel">
      {view === "new" ? <form onSubmit={submit}><h2>{t.new}</h2><p>{t.note}</p>
        <label>{t.student}<input name="student" maxLength={80} required /></label>
        <label>{t.guardian}<input name="guardian" maxLength={80} required /></label>
        <label>{t.program}<select name="program">{programs.map(p => <option key={p}>{p}</option>)}</select></label>
        {error && <p role="alert">{t.invalid}</p>}<button>{t.submit}</button></form>
      : view === "seats" ? <><h2>{t.seats}</h2>{programs.map(p => {
        const count = occupancy(rows, p);
        return <article key={p}><h3>{p}</h3><p>{count.free}/{capacities[p]} {t.free} · {t.reserved} {count.held} · {t.enrolled} {count.enrolled}</p></article>;
      })}</> : entry ? <><a href="#applications">← {t.back}</a><h2>{entry.student}</h2>
        <p>{t.guardian} · {entry.guardian}</p><p>{t.program} · {entry.program}</p>
        <h3 aria-live="polite">{label(entry.stage)}</h3>
        {entry.stage === "submitted" && <button onClick={() => advance("review")}>{t.review}</button>}
        {(entry.stage === "review" || entry.stage === "waitlist") && (canOffer
          ? <button onClick={() => advance("offered")}>{t.offer}</button>
          : <><p>{occupancy(rows,entry.program).free ? t.waiting : t.full}</p>{entry.stage === "review" && <button onClick={() => advance("waitlist")}>{t.wait}</button>}</>)}
        {entry.stage === "offered" && <div className="admission-actions"><button onClick={() => advance("accepted")}>{t.accept}</button><button className="secondary" onClick={() => advance("review")}>{t.withdraw}</button></div>}
        {entry.stage === "accepted" && <><label className="admission-check"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />{t.consent}</label><button disabled={!consent} onClick={() => advance("enrolled")}>{t.confirm}</button></>}
        {entry.stage === "enrolled" && <p>{t.confirmed}</p>}
      </> : (!view || view === "applications") ? <><h2>{t.list} <span>{rows.length}</span></h2>
        {rows.map(row => <a className="admission-row" key={row.id} href={"#" + row.id}>
          <div><strong>{row.student}</strong><p>{row.program}</p></div><span>{label(row.stage)} →</span>
        </a>)}</> : <><h2>{t.missing}</h2><a href="#applications">{t.back}</a></>}
      </section>
      {resetting ? <div className="admission-actions"><p>{t.resetAsk}</p><button onClick={() => { setRows(initial); setConsent(false); setResetting(false); window.location.hash = "applications"; }}>{t.yes}</button><button className="secondary" onClick={() => setResetting(false)}>{t.cancel}</button></div>
      : <button className="secondary" onClick={() => setResetting(true)}>{t.reset}</button>}
    </div>
  </main>;
}
