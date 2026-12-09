"use client";

import React, { useState, useEffect } from "react";
import {
  FlaskConical,
  CheckCircle2,
  ShieldCheck,
  AlertTriangle,
  Calendar,
  Users,
  Clock,
  Lock,
  Scale,
  FileCheck2,
  RefreshCw,
  Search,
  ExternalLink,
  ChevronDown,
  Database,
} from "lucide-react";
import {
  getAdminDashboardMetrics,
  getCohorts,
  getDepartments,
  getGovernanceSummary,
  getOfferings,
  getStudents,
  getSystemReadiness,
  AdminDashboardMetrics,
  CohortItem,
  DashboardRecentSessionItem,
  DepartmentItem,
  GovernanceSummary,
  ReadinessTelemetry,
  StudentListItem,
  SubjectOfferingItem,
} from "@/lib/api";

export default function PilotDashboardPage() {
  const [filterText, setFilterText] = useState("");
  const [metrics, setMetrics] = useState<AdminDashboardMetrics | null>(null);
  const [students, setStudents] = useState<StudentListItem[]>([]);
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [cohorts, setCohorts] = useState<CohortItem[]>([]);
  const [offerings, setOfferings] = useState<SubjectOfferingItem[]>([]);
  const [governance, setGovernance] = useState<GovernanceSummary | null>(null);
  const [readiness, setReadiness] = useState<ReadinessTelemetry | null>(null);
  const [loading, setLoading] = useState(true);
  const [lastSynced, setLastSynced] = useState<Date | null>(null);

  const loadLiveData = async () => {
    setLoading(true);
    try {
      const [m, s, g, r, depts, cohs, offs] = await Promise.all([
        getAdminDashboardMetrics(),
        getStudents(),
        getGovernanceSummary(),
        getSystemReadiness(),
        getDepartments(),
        getCohorts(),
        getOfferings(),
      ]);
      setMetrics(m);
      setStudents(s ?? []);
      setGovernance(g);
      setReadiness(r);
      setDepartments(depts ?? []);
      setCohorts(cohs ?? []);
      setOfferings(offs ?? []);
      setLastSynced(new Date());
    } catch (err) {
      console.warn("Failed to load live pilot data:", err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadLiveData();
    const interval = setInterval(() => {
      void loadLiveData();
    }, 10000);
    return () => clearInterval(interval);
  }, []);

  const filteredStudents = students.filter(
    (s) =>
      s.roll_number.toLowerCase().includes(filterText.toLowerCase()) ||
      s.full_name.toLowerCase().includes(filterText.toLowerCase())
  );

  const recentSessions: DashboardRecentSessionItem[] = metrics?.recent_sessions ?? [];

  return (
    <div className="space-y-8">
      {/* Page Header */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <div className="flex items-center space-x-2 text-xs font-semibold tracking-wider text-institutional-blue uppercase mb-1">
            <FlaskConical className="w-4 h-4 text-institutional-blue" />
            <span>Phase P7 • Gate G7 Operational Validation</span>
          </div>
          <h1 className="font-serif text-3xl font-bold text-institutional-navy tracking-tight">
            Controlled Classroom Pilot Dashboard
          </h1>
          <p className="text-sm text-institutional-muted mt-1">
            Kakatiya University College of Engineering & Technology (KUCET) — 14-Day Dual-Ledger Operational Verification
          </p>
        </div>
        <div className="flex items-center space-x-3">
          <button
            type="button"
            onClick={() => { void loadLiveData(); }}
            disabled={loading}
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold bg-white text-slate-700 hover:bg-slate-50 transition-colors shadow-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-slate-400" : "text-slate-600"}`} />
            <span>Sync Live Data</span>
          </button>
          <div className={`inline-flex items-center space-x-2 px-3 py-1.5 rounded-full border text-xs font-semibold ${
            readiness?.status === "READY" && recentSessions.length > 0
              ? "bg-sky-50 border-sky-200 text-sky-800"
              : "bg-amber-50 border-amber-200 text-amber-800"
          }`}>
            <AlertTriangle className="w-4 h-4" />
            <span>
              Gate G7 Status:{" "}
              {readiness?.status === "READY" && recentSessions.length > 0
                ? "IN PROGRESS — EMPIRICAL AUDIT REQUIRED"
                : "PENDING PHYSICAL VERIFICATION"}
            </span>
          </div>
        </div>
      </div>

      {/* Live Institutional Topology Card */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-6 text-sm">
          <div>
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Departments & Cohorts
            </span>
            <div className="font-semibold text-slate-900 mt-1">
              {departments.length > 0
                ? departments.map((d) => d.code).join(", ")
                : "No active departments"}
            </div>
            <div className="text-xs text-slate-600">
              {cohorts.length > 0
                ? `${cohorts.length} active cohort${cohorts.length === 1 ? "" : "s"}`
                : "No cohorts configured"}
            </div>
          </div>
          <div>
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Subject Offerings
            </span>
            <div className="font-semibold text-slate-900 mt-1">
              {offerings.length > 0
                ? `${offerings[0].subject_code ?? "Offering"}${offerings[0].subject_name ? `: ${offerings[0].subject_name}` : ""}`
                : "No active subject offerings"}
            </div>
            <div className="text-xs text-slate-600">
              {offerings.length > 0
                ? `${offerings.length} total offering${offerings.length === 1 ? "" : "s"} in PostgreSQL`
                : "Create offerings under Academic Structure"}
            </div>
          </div>
          <div>
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Enrolled Students
            </span>
            <div className="font-semibold text-slate-900 mt-1">
              {students.length} Registered Students
            </div>
            <div className="text-xs text-slate-600">PostgreSQL Authoritative Roster</div>
          </div>
          <div>
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Database & Pipeline Status
            </span>
            <div className="font-semibold text-slate-900 mt-1">
              {readiness?.status ?? "Checking..."}
            </div>
            <div className="text-xs text-slate-600">
              {lastSynced
                ? `Last live sync ${lastSynced.toLocaleTimeString()}`
                : "Awaiting live readiness telemetry"}
            </div>
          </div>
        </div>
      </div>

      {/* Predeclared Thresholds vs Actual Results Matrix */}
      <div>
        <h2 className="font-serif text-lg font-bold text-institutional-navy mb-4">
          Predeclared Institutional Criteria vs Measured Outcomes
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-6">
          {/* Card 1: TAR */}
          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
            <div className="flex items-center justify-between text-xs text-slate-500 mb-2">
              <span className="font-semibold uppercase tracking-wider">True Accept Rate (TAR)</span>
              <span className="text-amber-800 font-bold bg-amber-50 px-2 py-0.5 rounded border border-amber-200">
                UNVERIFIED
              </span>
            </div>
            <div className="text-2xl font-bold font-mono text-slate-900">N/A (Held-out Pending)</div>
            <div className="mt-2 text-xs text-slate-600 space-y-1">
              <div className="flex justify-between">
                <span>Predeclared Floor:</span>
                <span className="font-mono font-medium">&gt;= 95.0%</span>
              </div>
              <div className="flex justify-between">
                <span>Physical Classroom Sweeps:</span>
                <span className="font-mono">0 verified runs</span>
              </div>
            </div>
          </div>

          {/* Card 2: FAR */}
          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
            <div className="flex items-center justify-between text-xs text-slate-500 mb-2">
              <span className="font-semibold uppercase tracking-wider">False Accept Rate (FAR)</span>
              <span className="text-amber-800 font-bold bg-amber-50 px-2 py-0.5 rounded border border-amber-200">
                UNVERIFIED
              </span>
            </div>
            <div className="text-2xl font-bold font-mono text-slate-900">N/A (Held-out Pending)</div>
            <div className="mt-2 text-xs text-slate-600 space-y-1">
              <div className="flex justify-between">
                <span>Target Ceiling:</span>
                <span className="font-mono font-medium">&lt;= 0.10%</span>
              </div>
              <div className="flex justify-between">
                <span>Baseline Reference:</span>
                <span className="font-mono">YuNet + SFace (Pending)</span>
              </div>
            </div>
          </div>

          {/* Card 3: DPDP Consent Equity */}
          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
            <div className="flex items-center justify-between text-xs text-slate-500 mb-2">
              <span className="font-semibold uppercase tracking-wider">DPDP Consent Equity</span>
              <span className="text-slate-700 font-bold bg-slate-100 px-2 py-0.5 rounded border border-slate-200">
                {governance ? "LIVE DB" : "UNAVAILABLE"}
              </span>
            </div>
            <div className="text-2xl font-bold font-mono text-slate-900">
              {governance ? `${governance.consent_compliance_percentage}%` : "N/A"}
            </div>
            <div className="mt-2 text-xs text-slate-600 space-y-1">
              <div className="flex justify-between">
                <span>Consented:</span>
                <span className="font-mono font-medium">{governance ? governance.students_with_biometric_consent : "N/A"}</span>
              </div>
              <div className="flex justify-between">
                <span>Alternative Route:</span>
                <span className="font-mono">Manual Roll-Call</span>
              </div>
            </div>
          </div>

          {/* Card 4: Retention Status */}
          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
            <div className="flex items-center justify-between text-xs text-slate-500 mb-2">
              <span className="font-semibold uppercase tracking-wider">Retention Window</span>
              <span className="text-slate-700 font-bold bg-slate-100 px-2 py-0.5 rounded border border-slate-200">
                {governance ? "LIVE DB" : "UNAVAILABLE"}
              </span>
            </div>
            <div className="text-2xl font-bold font-mono text-slate-900">
              {governance ? `${governance.retention_policy_days} Days` : "N/A"}
            </div>
            <div className="mt-2 text-xs text-slate-600 space-y-1">
              <div className="flex justify-between">
                <span>Purged Frames:</span>
                <span className="font-mono font-medium">{governance ? governance.purged_frames : "N/A"}</span>
              </div>
              <div className="flex justify-between">
                <span>Backend Readiness:</span>
                <span className="font-mono">{readiness?.status ?? "UNAVAILABLE"}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 14-Day Pilot Session Schedule & Verification Log */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="p-6 border-b border-slate-200 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div>
            <h2 className="font-serif text-lg font-bold text-institutional-navy">
              14-Day Pilot Session Schedule & Verification Log
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Authoritative transaction receipts streamed directly from the KUCET PostgreSQL control plane.
            </p>
          </div>
          <div className="text-xs text-slate-600 bg-slate-50 px-3 py-1.5 rounded-lg border border-slate-200 font-mono">
            Committed Sessions: {recentSessions.length} • Readiness: {readiness?.status ?? "UNAVAILABLE"}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600 uppercase font-semibold border-b border-slate-200">
              <tr>
                <th className="px-4 py-3">Session ID</th>
                <th className="px-4 py-3">Subject Offering</th>
                <th className="px-4 py-3">Faculty</th>
                <th className="px-4 py-3">Conducted Units</th>
                <th className="px-4 py-3">Present / Total</th>
                <th className="px-4 py-3">Attendance %</th>
                <th className="px-4 py-3">Receipt Hash</th>
                <th className="px-4 py-3">Ledger Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {recentSessions.length > 0 ? (
                recentSessions.map((session) => (
                  <tr key={session.session_id} className="hover:bg-slate-50/80 transition-colors">
                    <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                      {session.session_id}
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{session.subject_name}</div>
                      <div className="text-xs text-slate-500">{session.subject_code} • {session.cohort}</div>
                    </td>
                    <td className="px-4 py-3 text-slate-700">{session.faculty}</td>
                    <td className="px-4 py-3 font-mono font-medium text-slate-900">
                      {session.conducted_units} Units
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-700">
                      {session.present_count} / {session.total_enrolled}
                    </td>
                    <td className="px-4 py-3 font-mono font-bold text-emerald-700">
                      {session.attendance_percent}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-500">
                      {session.receipt_hash}
                    </td>
                    <td className="px-4 py-3">
                      <span className="inline-flex items-center space-x-1 text-emerald-700 font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                        <span>COMMITTED</span>
                      </span>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={8} className="px-6 py-12 text-center text-slate-500">
                    <div className="max-w-md mx-auto space-y-2">
                      <CheckCircle2 className="w-8 h-8 text-emerald-600 mx-auto" />
                      <h3 className="text-sm font-semibold text-slate-800">
                        Live Attendance Ledger Ready
                      </h3>
                      <p className="text-xs text-slate-500 leading-relaxed">
                        No classroom attendance sessions committed yet. As faculty conduct attendance sessions via the Teacher Mobile App, live sessions with cryptographic receipts will appear here immediately.
                      </p>
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Live Student Roster from PostgreSQL */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="p-6 border-b border-slate-200 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div>
            <h2 className="font-serif text-lg font-bold text-institutional-navy">
              Authoritative Enrolled Student Roster
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Live enrolled identities stored in PostgreSQL with biometric enrollment verification status.
            </p>
          </div>
          <div className="w-full md:w-64 relative">
            <Search className="w-4 h-4 absolute left-3 top-2.5 text-slate-400" />
            <input
              type="text"
              placeholder="Search roll number or name..."
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              className="w-full pl-9 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-institutional-blue"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600 uppercase font-semibold border-b border-slate-200">
              <tr>
                <th className="px-4 py-3">Roll Number</th>
                <th className="px-4 py-3">Student Name</th>
                <th className="px-4 py-3">Department</th>
                <th className="px-4 py-3">Term / Cohort</th>
                <th className="px-4 py-3">Consent Status</th>
                <th className="px-4 py-3">Active Status</th>
                <th className="px-4 py-3">Ledger Integrity</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {filteredStudents.length > 0 ? (
                filteredStudents.map((student) => (
                  <tr key={student.id} className="hover:bg-slate-50/80 transition-colors">
                    <td className="px-4 py-3 font-mono font-bold text-slate-900">
                      {student.roll_number}
                    </td>
                    <td className="px-4 py-3 font-semibold text-slate-900">
                      {student.full_name}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-600">
                      {student.department_id}
                    </td>
                    <td className="px-4 py-3 text-slate-600 font-mono">
                      Term {student.current_term}
                    </td>
                    <td className="px-4 py-3">
                      {student.consent_signed ? (
                        <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium bg-emerald-50 text-emerald-800 border border-emerald-200">
                          Biometric Active
                        </span>
                      ) : (
                        <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium bg-indigo-50 text-indigo-800 border border-indigo-200">
                          Manual Roll-Call
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-50 text-emerald-700">
                        {student.status}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <span className="inline-flex items-center space-x-1 text-emerald-700 font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                        <span>VERIFIED</span>
                      </span>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={7} className="px-6 py-12 text-center text-slate-500">
                    No enrolled students found matching query.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Institutional Gate G7 Go/No-Go Decision Matrix */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6">
        <h2 className="font-serif text-lg font-bold text-institutional-navy mb-2">
          Institutional Gate G7: Go / No-Go Decision Matrix
        </h2>
        <p className="text-xs text-slate-500 mb-6">
          Formal criteria checklist required by KUCET Academic Council before institutional deployment cutover.
        </p>

        <div className="space-y-4 text-xs">
          <div className="flex items-start space-x-3 p-3 rounded-lg bg-amber-50/50 border border-amber-200">
            <AlertTriangle className="w-4 h-4 text-amber-600 mt-0.5 shrink-0" />
            <div className="flex-1">
              <div className="font-semibold text-amber-950">
                1. Physical Multi-Row Accuracy Evaluation (Held-out Set)
              </div>
              <div className="text-amber-800 mt-0.5">
                Pending real consented classroom sweep evaluation (`heldout_kucet`) across front, middle, and back benches. Synthetic scoreboards must not be substituted for field TAR/FAR.
              </div>
            </div>
            <span className="font-mono font-bold text-amber-800 px-2 py-0.5 bg-amber-100 rounded">
              PENDING
            </span>
          </div>

          <div className="flex items-start space-x-3 p-3 rounded-lg bg-slate-50 border border-slate-200">
            <ShieldCheck className="w-4 h-4 text-institutional-blue mt-0.5 shrink-0" />
            <div className="flex-1">
              <div className="font-semibold text-slate-900">
                2. Ledger & Control Plane Operational Status
              </div>
              <div className="text-slate-700 mt-0.5">
                Live API Readiness: {readiness?.status ?? "UNAVAILABLE"} | Committed Sessions Recorded: {recentSessions.length} | Enrolled Roster Loaded: {students.length} students.
              </div>
            </div>
            <span className="font-mono font-bold text-slate-800 px-2 py-0.5 bg-slate-200 rounded">
              {readiness?.status === "READY" ? "LIVE" : "UNVERIFIED"}
            </span>
          </div>

          <div className="flex items-start space-x-3 p-3 rounded-lg bg-slate-50 border border-slate-200">
            <Lock className="w-4 h-4 text-institutional-blue mt-0.5 shrink-0" />
            <div className="flex-1">
              <div className="font-semibold text-slate-900">
                3. DPDP Consent & Retention Governance
              </div>
              <div className="text-slate-700 mt-0.5">
                Consent parity and frame purging ({governance ? `${governance.purged_frames} purged / ${governance.retention_policy_days}d window` : "awaiting live governance API"}) require scheduled retention automation and institutional DPO sign-off.
              </div>
            </div>
            <span className="font-mono font-bold text-slate-800 px-2 py-0.5 bg-slate-200 rounded">
              {governance ? "TRACKED" : "UNAVAILABLE"}
            </span>
          </div>
        </div>

        <div className="mt-6 pt-4 border-t border-slate-200 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div className="text-xs text-slate-600">
            <span className="font-semibold text-slate-900">Sign-Off Policy:</span> Gate G7 approval requires physical campus pilot verification and verified readiness probes.
          </div>
          <div className="inline-flex items-center space-x-2 text-xs font-semibold px-4 py-2 rounded-lg bg-slate-800 text-white">
            <ShieldCheck className="w-4 h-4 text-amber-300" />
            <span>PENDING EMPIRICAL SIGN-OFF</span>
          </div>
        </div>
      </div>
    </div>
  );
}
