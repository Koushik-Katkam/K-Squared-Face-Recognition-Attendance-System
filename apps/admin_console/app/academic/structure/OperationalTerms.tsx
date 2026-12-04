"use client";

import { useEffect, useState, type FormEvent } from "react";
import { getStoredUser, getTerms, setTermStatus, type TermItem } from "@/lib/api";

export default function OperationalTerms({ initialTerms }: { initialTerms: TermItem[] }) {
  const [terms, setTerms] = useState(initialTerms);
  const [canEdit, setCanEdit] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let mounted = true;
    setCanEdit(getStoredUser()?.role === "SUPER_ADMIN");
    void getTerms().then((results) => {
      if (mounted && results) setTerms(results);
    });
    return () => { mounted = false; };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>, term: TermItem) {
    event.preventDefault();
    const statusReason = reason.trim();
    if (statusReason.length < 5) {
      setError("Enter a reason of at least five characters.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const updated = await setTermStatus(term.id, !term.is_active, statusReason);
      setTerms((current) => current.map((item) => item.id === updated.id ? updated : item));
      setSelected(null);
      setReason("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update semester status");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="divide-y divide-slate-100">
      {terms.length === 0 && <p className="p-6 text-center text-sm text-slate-600">No semesters available.</p>}
      {terms.map((term) => (
        <div className="space-y-3 p-4" key={term.id}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="font-semibold">{term.term_type} semester</p>
              <p className="text-sm text-slate-600">{term.start_date} to {term.end_date}</p>
            </div>
            <p className="text-sm">{term.is_active ? "Open" : "Closed"}</p>
            {canEdit && selected !== term.id && (
              <button type="button" disabled={saving} className="rounded border px-3 py-1 text-sm"
                onClick={() => { setSelected(term.id); setReason(""); setError(""); }}>
                {term.is_active ? "Close semester" : "Reopen semester"}
              </button>
            )}
          </div>
          {selected === term.id && (
            <form className="space-y-2" onSubmit={(event) => void submit(event, term)}>
              <label className="block text-sm" htmlFor={`reason-${term.id}`}>Reason for status change</label>
              <textarea id={`reason-${term.id}`} className="block w-full rounded border p-2" required
                minLength={5} maxLength={255} value={reason} onChange={(event) => setReason(event.target.value)} />
              {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
              <button type="submit" className="rounded bg-institutional-navy px-3 py-2 text-sm text-white" disabled={saving}>
                {saving ? "Saving…" : term.is_active ? "Confirm closure" : "Confirm reopening"}
              </button>
              <button type="button" className="px-3 py-2 text-sm" disabled={saving}
                onClick={() => setSelected(null)}>Cancel</button>
            </form>
          )}
        </div>
      ))}
    </div>
  );
}
