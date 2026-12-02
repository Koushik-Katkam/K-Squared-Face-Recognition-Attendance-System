"use client";

import { useEffect, useState } from "react";
import {
  getOfferings, getTerms, getOfferingAnalytics, getOfferingAttendanceExportUrl,
  getOfferingAttendanceXlsxExportUrl, getOfferingCorrectionsExportUrl,
  type SubjectOfferingItem, type TermItem, type OfferingAttendanceAnalytics,
} from "@/lib/api";

const field = "mt-1 block w-full rounded-lg border border-slate-300 bg-white p-2 text-sm";
const action = "inline-flex items-center rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium";
const pageSize = 25;

export default function AttendanceReportsPage() {
  const [offerings, setOfferings] = useState<SubjectOfferingItem[] | null>(null);
  const [terms, setTerms] = useState<TermItem[]>([]);
  const [termId, setTermId] = useState("");
  const [selection, select] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [catalogError, setCatalogError] = useState(false);
  const [report, setReport] = useState<{ data: OfferingAttendanceAnalytics; time: Date } | null>(null);
  const [failedId, setFailedId] = useState("");
  const visibleOfferings = (offerings ?? []).filter(o => !termId || o.term_id === termId);
  const offering = visibleOfferings.find(o => o.id === selection) ?? visibleOfferings[0];
  const id = offering?.id ?? "";

  useEffect(() => {
    let current = true;
    setCatalogError(false);
    void Promise.all([getOfferings(), getTerms()])
      .then(([items, academicTerms]) => {
        if (!current) return;
        setOfferings(items);
        setTerms(academicTerms ?? []);
        setCatalogError(items === null);
      })
      .catch(() => {
        if (!current) return;
        setOfferings([]);
        setCatalogError(true);
      });
    return () => { current = false; };
  }, [refresh]);

  useEffect(() => {
    let current = true;
    setReport(null);
    setFailedId("");
    setPage(0);
    if (id) {
      void getOfferingAnalytics(id)
        .then(data => {
          if (!current) return;
          if (data?.offering_id === id) setReport({ data, time: new Date() });
          else setFailedId(id);
        })
        .catch(() => {
          if (!current) return;
          setFailedId(id);
        });
    }
    return () => { current = false; };
  }, [id, refresh]);

  const data = report?.data.offering_id === id ? report.data : null;
  const rows = data?.student_stats ?? [];
  const query = search.trim().toLowerCase();
  const matches = rows.filter(s => [s.roll_number, s.full_name].some(v => v.toLowerCase().includes(query)));
  const lastPage = Math.max(0, Math.ceil(matches.length / pageSize) - 1);
  const offset = Math.min(page, lastPage) * pageSize;
  const term = terms.find(t => t.id === offering?.term_id);

  return <section className="space-y-6">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><h1 className="font-serif text-2xl font-bold">Attendance Ledger &amp; Analytics</h1>
        <p className="text-sm text-slate-600">Attendance uses the conducted units for which each student was eligible. A zero denominator is shown as N/A.</p></div>
      <button type="button" className={action + " print:hidden"} onClick={() => setRefresh(n => n + 1)}>Refresh</button>
    </header>
    {catalogError ? <p role="alert">The list of authorized offerings could not be loaded.</p>
      : offerings === null ? <p role="status">Loading offerings…</p>
      : <div className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-2 print:hidden">
        <label>Academic term<select className={field} value={termId} onChange={e => setTermId(e.target.value)}>
          <option value="">All terms</option>{terms.map(t => <option key={t.id} value={t.id}>{t.term_type} · {t.start_date} to {t.end_date}</option>)}
        </select></label>
        <label>Course offering<select className={field} disabled={!visibleOfferings.length} value={id} onChange={e => select(e.target.value)}>
          {!visibleOfferings.length && <option value="">No authorized offerings</option>}
          {visibleOfferings.map(o => <option key={o.id} value={o.id}>{o.subject_code ?? o.subject_id} · {o.subject_name} · {o.cohort_name} · Section {o.section}</option>)}
        </select></label>
      </div>}
    {id && !data && <p role={failedId === id ? "alert" : "status"}>{failedId === id ? "The ledger could not be loaded. Refresh to retry." : "Loading the selected ledger…"}</p>}
    {data && offering && <>
      <div><h2 className="font-semibold">{offering.subject_name ?? offering.subject_id} · Section {offering.section}</h2>
        <p className="text-sm text-slate-600">{offering.cohort_name} {term && <>· {term.term_type} ({term.start_date} to {term.end_date})</>} · {data.total_sessions} finalized sessions · {data.total_conducted_units} conducted units</p>
        <p className="text-xs text-slate-600">KUCET · Ledger refreshed {report?.time.toLocaleString()}</p>
      </div>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <a className={action} href={getOfferingAttendanceExportUrl(id)} download>Full offering CSV</a>
        <a className={action} href={getOfferingAttendanceXlsxExportUrl(id)} download>Full offering Excel</a>
        <a className={action} href={getOfferingCorrectionsExportUrl(id)} download>Correction history CSV</a>
        <button type="button" className={action} onClick={() => window.print()}>Print filtered register</button>
        <label>Find a student<input type="search" className={field} value={search} onChange={e => { setSearch(e.target.value); setPage(0); }} placeholder="Name or roll number" /></label>
      </div>
      <p role="status" className="text-sm">{matches.length} of {rows.length} students{query && <> matching “{search.trim()}”</>}</p>
      <div className="overflow-x-auto rounded-xl border bg-white"><table className="w-full text-left text-sm">
        <caption className="sr-only">Attendance for {offering.subject_name}, section {offering.section}</caption>
        <thead><tr>{["Roll number", "Student", "Eligible conducted units", "Attended units", "Attendance"].map(h => <th key={h} scope="col" className="p-3">{h}</th>)}</tr></thead>
        <tbody>{matches.map((s,i) => <tr key={s.student_id} className={i >= offset && i < offset + pageSize ? "border-t" : "hidden border-t print:table-row"}>
          <td className="p-3">{s.roll_number}</td><th scope="row" className="p-3 font-normal">{s.full_name}</th>
          <td className="p-3">{s.eligible_conducted_units}</td><td className="p-3">{s.attended_conducted_units}</td>
          <td className="p-3">{s.eligible_conducted_units > 0 && s.attendance_percent !== null ? s.attendance_percent.toFixed(1) + "%" : "N/A"}</td>
        </tr>)}</tbody>
      </table></div>
      {matches.length > pageSize && <nav aria-label="Register pages" className="flex items-center gap-4 print:hidden">
        <button type="button" className={action} disabled={!page} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page + 1} of {lastPage + 1}</span>
        <button type="button" className={action} disabled={page >= lastPage} onClick={() => setPage(page + 1)}>Next</button>
      </nav>}
    </>}
  </section>;
}
