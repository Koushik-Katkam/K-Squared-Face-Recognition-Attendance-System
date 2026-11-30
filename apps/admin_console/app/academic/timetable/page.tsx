"use client";

import React, { useEffect, useState } from "react";
import { Calendar, Clock, RefreshCw, UserCheck, AlertTriangle } from "lucide-react";
import {
  getOfferings,
  getFacultyDirectory,
  listTimetableSlots,
  createTimetableSlot,
  listFacultySubstitutions,
  createFacultySubstitution,
  listTimetableExceptions,
  createTimetableException,
  SubjectOfferingItem,
} from "@/lib/api";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export default function TimetableManagementPage() {
  const [offerings, setOfferings] = useState<SubjectOfferingItem[]>([]);
  const [facultyList, setFacultyList] = useState<any[]>([]);
  const [slots, setSlots] = useState<any[]>([]);
  const [substitutions, setSubstitutions] = useState<any[]>([]);
  const [exceptions, setExceptions] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [slotOfferingId, setSlotOfferingId] = useState("");
  const [slotFacultyId, setSlotFacultyId] = useState("");
  const [slotDay, setSlotDay] = useState(0);
  const [slotStart, setSlotStart] = useState("09:00");
  const [slotEnd, setSlotEnd] = useState("09:50");
  const [slotRoom, setSlotRoom] = useState("LH-101");

  const [subOfferingId, setSubOfferingId] = useState("");
  const [subOrigFacultyId, setSubOrigFacultyId] = useState("");
  const [subDelegateFacultyId, setSubDelegateFacultyId] = useState("");
  const [subDate, setSubDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [subReason, setSubReason] = useState("");

  const [excOfferingId, setExcOfferingId] = useState("");
  const [excDate, setExcDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [excType, setExcType] = useState<"CANCELLED" | "RESCHEDULED">("CANCELLED");
  const [replacementDate, setReplacementDate] = useState("");
  const [replacementStart, setReplacementStart] = useState("");
  const [replacementEnd, setReplacementEnd] = useState("");
  const [replacementRoom, setReplacementRoom] = useState("");
  const [excReason, setExcReason] = useState("");

  const loadAll = async () => {
    setLoading(true);
    try {
      const [offs, facs, sl, subs, excs] = await Promise.all([
        getOfferings(),
        getFacultyDirectory(),
        listTimetableSlots(),
        listFacultySubstitutions(),
        listTimetableExceptions(),
      ]);
      const offList = offs || [];
      const facList = facs || [];
      setOfferings(offList);
      setFacultyList(facList);
      setSlots(sl || []);
      setSubstitutions(subs || []);
      setExceptions(excs || []);
      if (offList.length > 0 && !slotOfferingId) {
        setSlotOfferingId(offList[0].id);
        setSubOfferingId(offList[0].id);
        setExcOfferingId(offList[0].id);
      }
      if (facList.length > 0 && !slotFacultyId) {
        setSlotFacultyId(facList[0].id);
        setSubOrigFacultyId(facList[0].id);
        setSubDelegateFacultyId(facList[facList.length > 1 ? 1 : 0].id);
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAll();
  }, []);

  const handleCreateSlot = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!slotOfferingId || !slotFacultyId) return;
    try {
      await createTimetableSlot({
        offering_id: slotOfferingId,
        faculty_id: slotFacultyId,
        day_of_week: slotDay,
        start_time: slotStart,
        end_time: slotEnd,
        room_code: slotRoom,
      });
      setFeedback("Weekly timetable slot saved.");
      await loadAll();
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not save the schedule change.");
    }
  };

  const handleCreateSub = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!subOfferingId || !subOrigFacultyId || !subDelegateFacultyId || !subReason.trim()) return;
    try {
      await createFacultySubstitution({
        offering_id: subOfferingId,
        original_faculty_id: subOrigFacultyId,
        substitute_faculty_id: subDelegateFacultyId,
        substitution_date: subDate,
        reason: subReason.trim(),
      });
      setSubReason("");
      setFeedback("Faculty substitution approved.");
      await loadAll();
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not save the schedule change.");
    }
  };

  const handleCreateExc = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!excOfferingId || !excReason.trim()) return;
    try {
      await createTimetableException({
        offering_id: excOfferingId,
        exception_date: excDate,
        exception_type: excType,
        reason: excReason.trim(),
        ...(excType === "RESCHEDULED" && {
          rescheduled_date: replacementDate,
          rescheduled_start_time: replacementStart,
          rescheduled_end_time: replacementEnd,
          rescheduled_room_code: replacementRoom.trim(),
        }),
      });
      setExcReason("");
      setFeedback(`Class exception (${excType}) recorded.`);
      await loadAll();
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not save the schedule change.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="font-serif text-2xl font-bold text-institutional-navy">
            Timetable, Substitutions &amp; Class Exceptions
          </h1>
          <p className="text-sm text-institutional-muted">
            Configure weekly recurring schedules, delegated faculty substitutions, and cancelled/rescheduled classes.
          </p>
        </div>
        <button
          onClick={loadAll}
          className="inline-flex items-center space-x-2 px-3.5 py-2 border border-slate-300 rounded-lg text-xs font-semibold bg-white hover:bg-slate-50"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          <span>Refresh</span>
        </button>
      </div>

      {feedback && (
        <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-xl text-xs text-emerald-800">
          {feedback}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <form onSubmit={handleCreateSlot} className="bg-white p-5 rounded-xl border border-slate-200 space-y-3">
          <h2 className="font-semibold text-sm text-institutional-navy flex items-center space-x-2">
            <Clock className="w-4 h-4" />
            <span>Add Timetable Slot</span>
          </h2>
          <select value={slotOfferingId} onChange={(e) => setSlotOfferingId(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg">
            {offerings.map((o) => (
              <option key={o.id} value={o.id}>{o.subject_code} Sec {o.section}</option>
            ))}
          </select>
          <select value={slotFacultyId} onChange={(e) => setSlotFacultyId(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg">
            {facultyList.map((f) => (
              <option key={f.id} value={f.id}>{f.full_name} ({f.employee_id})</option>
            ))}
          </select>
          <select value={slotDay} onChange={(e) => setSlotDay(Number(e.target.value))} className="w-full px-3 py-2 text-xs border rounded-lg">
            {DAYS.map((d, idx) => (
              <option key={d} value={idx}>{d}</option>
            ))}
          </select>
          <div className="grid grid-cols-3 gap-2">
            <input value={slotStart} onChange={(e) => setSlotStart(e.target.value)} placeholder="09:00" className="px-2 py-2 text-xs border rounded-lg" />
            <input value={slotEnd} onChange={(e) => setSlotEnd(e.target.value)} placeholder="09:50" className="px-2 py-2 text-xs border rounded-lg" />
            <input value={slotRoom} onChange={(e) => setSlotRoom(e.target.value)} placeholder="LH-101" className="px-2 py-2 text-xs border rounded-lg" />
          </div>
          <button type="submit" className="w-full py-2 rounded-lg text-xs font-semibold bg-institutional-navy text-white">
            Save Timetable Slot
          </button>
        </form>

        <form onSubmit={handleCreateSub} className="bg-white p-5 rounded-xl border border-slate-200 space-y-3">
          <h2 className="font-semibold text-sm text-institutional-navy flex items-center space-x-2">
            <UserCheck className="w-4 h-4" />
            <span>Authorize Faculty Substitution</span>
          </h2>
          <select value={subOfferingId} onChange={(e) => setSubOfferingId(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg">
            {offerings.map((o) => (
              <option key={o.id} value={o.id}>{o.subject_code} Sec {o.section}</option>
            ))}
          </select>
          <select value={subOrigFacultyId} onChange={(e) => setSubOrigFacultyId(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg">
            {facultyList.map((f) => (
              <option key={f.id} value={f.id}>Original: {f.full_name}</option>
            ))}
          </select>
          <select value={subDelegateFacultyId} onChange={(e) => setSubDelegateFacultyId(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg">
            {facultyList.map((f) => (
              <option key={f.id} value={f.id}>Substitute: {f.full_name}</option>
            ))}
          </select>
          <input type="date" value={subDate} onChange={(e) => setSubDate(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg" />
          <input value={subReason} onChange={(e) => setSubReason(e.target.value)} placeholder="Delegation reason..." required className="w-full px-3 py-2 text-xs border rounded-lg" />
          <button type="submit" className="w-full py-2 rounded-lg text-xs font-semibold bg-indigo-700 text-white">
            Approve Substitution
          </button>
        </form>

        <form onSubmit={handleCreateExc} className="bg-white p-5 rounded-xl border border-slate-200 space-y-3">
          <h2 className="font-semibold text-sm text-institutional-navy flex items-center space-x-2">
            <AlertTriangle className="w-4 h-4" />
            <span>Record Class Exception</span>
          </h2>
          <select value={excOfferingId} onChange={(e) => setExcOfferingId(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg">
            {offerings.map((o) => (
              <option key={o.id} value={o.id}>{o.subject_code} Sec {o.section}</option>
            ))}
          </select>
          <input type="date" value={excDate} onChange={(e) => setExcDate(e.target.value)} className="w-full px-3 py-2 text-xs border rounded-lg" />
          <select value={excType} onChange={(e) => setExcType(e.target.value as "CANCELLED" | "RESCHEDULED")} className="w-full px-3 py-2 text-xs border rounded-lg">
            <option value="CANCELLED">CANCELLED</option>
            <option value="RESCHEDULED">RESCHEDULED</option>
          </select>
          {excType === "RESCHEDULED" && (
            <fieldset className="space-y-2 text-sm">
              <legend>Replacement schedule</legend>
              <label className="block">Date <input type="date" required value={replacementDate} onChange={(e) => setReplacementDate(e.target.value)} /></label>
              <label className="block">Starts <input type="time" required value={replacementStart} onChange={(e) => setReplacementStart(e.target.value)} /></label>
              <label className="block">Ends <input type="time" required value={replacementEnd} onChange={(e) => setReplacementEnd(e.target.value)} /></label>
              <label className="block">Classroom <input required maxLength={50} value={replacementRoom} onChange={(e) => setReplacementRoom(e.target.value)} /></label>
            </fieldset>
          )}
          <input value={excReason} onChange={(e) => setExcReason(e.target.value)} placeholder="Exception justification..." required className="w-full px-3 py-2 text-xs border rounded-lg" />
          <button type="submit" className="w-full py-2 rounded-lg text-xs font-semibold bg-amber-700 text-white">
            Save Class Exception
          </button>
        </form>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        <div className="px-5 py-3 border-b bg-slate-50 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-institutional-navy flex items-center space-x-2">
            <Calendar className="w-4 h-4" />
            <span>Active Weekly Slots ({slots.length}), Substitutions ({substitutions.length}), Exceptions ({exceptions.length})</span>
          </h3>
        </div>
        {loading ? (
          <div className="p-6 text-xs text-slate-500">Loading institutional timetable...</div>
        ) : (
          <div className="p-5 grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            {slots.map((s) => (
              <div key={s.id} className="p-3 rounded-lg border border-slate-200 flex items-center justify-between">
                <div>
                  <span className="font-semibold text-slate-800">{DAYS[s.day_of_week] ?? s.day_of_week}</span>
                  <span className="text-slate-500 ml-2">{s.start_time}–{s.end_time} ({s.room_code})</span>
                </div>
                <span className="font-mono text-[11px] text-slate-500">{s.offering_id.slice(0, 8)}</span>
              </div>
            ))}
            {slots.length === 0 && <div className="text-slate-500">No timetable slots scheduled yet.</div>}
          </div>
        )}
      </div>
    </div>
  );
}
