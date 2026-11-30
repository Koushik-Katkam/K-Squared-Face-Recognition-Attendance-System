"use client";

import React, { useState } from "react";
import { CalendarClock, X } from "lucide-react";
import { updateFacultyAssignment } from "@/lib/api";

interface Props {
  assignmentId: string;
  facultyLabel: string;
  initialStartDate: string;
  initialEndDate: string;
  initialIsActive: boolean;
}

export default function EditAssignmentButton({
  assignmentId,
  facultyLabel,
  initialStartDate,
  initialEndDate,
  initialIsActive,
}: Props) {
  const [open, setOpen] = useState(false);
  const [startDate, setStartDate] = useState(initialStartDate);
  const [endDate, setEndDate] = useState(initialEndDate);
  const [isActive, setIsActive] = useState(initialIsActive);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setErrorMsg(null);
    try {
      await updateFacultyAssignment(assignmentId, {
        start_date: startDate,
        end_date: endDate,
        is_active: isActive,
      });
      setOpen(false);
      window.location.reload();
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center space-x-1 px-2.5 py-1 rounded text-xs font-semibold bg-slate-50 border border-slate-300 text-slate-700 hover:bg-slate-100"
      >
        <CalendarClock className="w-3.5 h-3.5 text-institutional-blue" />
        <span>Edit Dates</span>
      </button>

      {open && (
        <div className="fixed inset-0 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl max-w-sm w-full shadow-xl border border-slate-200 overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between">
              <h3 className="font-semibold text-sm text-institutional-navy flex items-center space-x-2">
                <CalendarClock className="w-4 h-4 text-institutional-blue" />
                <span>Edit Validity Window</span>
              </h3>
              <button type="button" onClick={() => setOpen(false)} className="text-slate-400 hover:text-slate-700">
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleSave} className="p-5 space-y-3.5 text-left">
              <div className="text-xs text-slate-600">
                Instructor: <span className="font-semibold text-slate-800">{facultyLabel}</span>
              </div>

              {errorMsg && (
                <div className="p-2 rounded bg-red-50 border border-red-200 text-xs text-red-700">
                  {errorMsg}
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor={`edit-start-${assignmentId}`} className="block text-xs font-semibold uppercase text-slate-700 mb-1">
                    Start Date
                  </label>
                  <input
                    id={`edit-start-${assignmentId}`}
                    type="date"
                    required
                    value={startDate}
                    onChange={(e) => setStartDate(e.target.value)}
                    className="w-full px-3 py-2 text-xs border border-slate-300 rounded-lg focus:ring-2 focus:ring-institutional-navy"
                  />
                </div>
                <div>
                  <label htmlFor={`edit-end-${assignmentId}`} className="block text-xs font-semibold uppercase text-slate-700 mb-1">
                    End Date
                  </label>
                  <input
                    id={`edit-end-${assignmentId}`}
                    type="date"
                    required
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                    className="w-full px-3 py-2 text-xs border border-slate-300 rounded-lg focus:ring-2 focus:ring-institutional-navy"
                  />
                </div>
              </div>

              <label className="flex items-center space-x-2 text-xs font-medium text-slate-700 cursor-pointer pt-1">
                <input
                  type="checkbox"
                  checked={isActive}
                  onChange={(e) => setIsActive(e.target.checked)}
                  className="rounded border-slate-300 text-institutional-navy focus:ring-institutional-navy"
                />
                <span>Assignment Active</span>
              </label>

              <div className="flex justify-end space-x-2 pt-2">
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg text-slate-600 hover:bg-slate-100"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-institutional-navy text-white hover:bg-institutional-navy/90 disabled:opacity-50"
                >
                  {saving ? "Updating..." : "Save Window"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
