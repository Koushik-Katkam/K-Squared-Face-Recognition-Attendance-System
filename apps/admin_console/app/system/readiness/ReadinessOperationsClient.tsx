"use client";

import React, { useEffect, useState } from "react";
import { Activity, AlertTriangle, RefreshCw, RotateCcw, ShieldCheck } from "lucide-react";
import {
  getSloOverview,
  getCircuitBreakersStatus,
  getDeadLetterJobs,
  retryDeadLetterJob,
  SloOverviewResponse,
  DeadLetterJobItem,
} from "@/lib/api";

export default function ReadinessOperationsClient() {
  const [slos, setSlos] = useState<SloOverviewResponse | null>(null);
  const [breakers, setBreakers] = useState<Record<string, any> | null>(null);
  const [dlqJobs, setDlqJobs] = useState<DeadLetterJobItem[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [retryingId, setRetryingId] = useState<string | null>(null);

  const loadOperationalState = async () => {
    setLoading(true);
    try {
      const [sRes, bRes, dRes] = await Promise.all([
        getSloOverview(),
        getCircuitBreakersStatus(),
        getDeadLetterJobs(25),
      ]);
      setSlos(sRes);
      setBreakers(bRes);
      setDlqJobs(dRes);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadOperationalState();
  }, []);

  const handleRetryJob = async (jobId: string) => {
    setRetryingId(jobId);
    try {
      await retryDeadLetterJob(jobId);
      await loadOperationalState();
    } finally {
      setRetryingId(null);
    }
  };

  return (
    <div className="space-y-6">
      {/* Live SLO & Error Budget Panel */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6 space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <Activity className="w-5 h-5 text-institutional-navy" />
            <h2 className="font-serif text-lg font-bold text-slate-900">
              Rolling-Window SLOs & Error Budgets
            </h2>
          </div>
          <div className="flex items-center space-x-2">
            {slos && (
              <span
                className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
                  slos.overall_health === "HEALTHY"
                    ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                    : slos.overall_health === "NO_DATA"
                    ? "bg-slate-100 text-slate-600 border-slate-300"
                    : "bg-red-50 text-red-700 border-red-200"
                }`}
              >
                {slos.overall_health}
              </span>
            )}
            <button
              type="button"
              onClick={loadOperationalState}
              disabled={loading}
              className="inline-flex items-center space-x-1 px-2.5 py-1 rounded text-xs font-semibold border border-slate-300 text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 text-xs">
          {slos?.objectives?.map((obj) => (
            <div key={obj.id} className="p-3.5 rounded-lg border border-slate-200 bg-slate-50 space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-800">{obj.name}</span>
                <span
                  className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                    obj.status === "PASSING"
                      ? "bg-emerald-100 text-emerald-800"
                      : obj.status === "NO_DATA"
                      ? "bg-slate-200 text-slate-700"
                      : "bg-red-100 text-red-800"
                  }`}
                >
                  {obj.status}
                </span>
              </div>
              <div className="flex justify-between text-slate-600 font-mono">
                <span>Target: {obj.target_percentage}%</span>
                <span>
                  Measured:{" "}
                  {obj.current_performance !== null ? `${obj.current_performance}%` : "NO_DATA"}
                </span>
              </div>
              <div className="flex justify-between text-slate-500 font-mono text-[11px]">
                <span>Events: {obj.total_events} (Bad: {obj.bad_events})</span>
                <span>
                  Budget:{" "}
                  {obj.remaining_budget_percentage !== null
                    ? `${obj.remaining_budget_percentage}%`
                    : "N/A"}
                </span>
              </div>
            </div>
          )) || (
            <div className="col-span-3 text-slate-500 py-2">
              {loading ? "Loading live SLO metrics..." : "SLO endpoint unreachable."}
            </div>
          )}
        </div>
      </div>

      {/* Circuit Breakers & Dead-Letter Queue Triage */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6 space-y-3">
          <div className="flex items-center space-x-2">
            <ShieldCheck className="w-5 h-5 text-institutional-blue" />
            <h2 className="font-serif text-lg font-bold text-slate-900">Downstream Circuit Breakers</h2>
          </div>
          {breakers && Object.keys(breakers).length > 0 ? (
            <div className="space-y-2 text-xs">
              {Object.entries(breakers).map(([name, info]) => (
                <div
                  key={name}
                  className="p-3 rounded-lg border border-slate-200 bg-slate-50 flex items-center justify-between"
                >
                  <div>
                    <div className="font-mono font-semibold text-slate-800">{name}</div>
                    <div className="text-slate-500">
                      Failures: {info.failure_count} / {info.failure_threshold}
                    </div>
                  </div>
                  <span
                    className={`px-2.5 py-0.5 rounded-full font-semibold ${
                      info.state === "CLOSED"
                        ? "bg-emerald-100 text-emerald-800"
                        : info.state === "HALF_OPEN"
                        ? "bg-amber-100 text-amber-800"
                        : "bg-red-100 text-red-800"
                    }`}
                  >
                    {info.state}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-500">No active dependency circuit breakers tripped or initialized yet.</p>
          )}
        </div>

        <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6 space-y-3">
          <div className="flex items-center space-x-2">
            <AlertTriangle className="w-5 h-5 text-amber-600" />
            <h2 className="font-serif text-lg font-bold text-slate-900">Dead-Letter Queue (Poison-Pill Jobs)</h2>
          </div>
          {dlqJobs === null ? (
            <p className="text-xs text-slate-500">
              Sign in as Admin/Operator to inspect and retry dead-lettered vision jobs.
            </p>
          ) : dlqJobs.length === 0 ? (
            <p className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg p-3">
              Zero poison-pill jobs quarantined in dead-letter queue.
            </p>
          ) : (
            <div className="space-y-2 text-xs max-h-60 overflow-y-auto">
              {dlqJobs.map((job) => (
                <div
                  key={job.id}
                  className="p-3 rounded-lg border border-red-200 bg-red-50/40 flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="font-mono font-semibold text-slate-800 truncate">
                      {job.id} • {job.attempt_count}/{job.max_attempts} attempts
                    </div>
                    <div className="text-red-700 truncate">{job.error_message}</div>
                  </div>
                  <button
                    type="button"
                    disabled={retryingId === job.id}
                    onClick={() => handleRetryJob(job.id)}
                    className="inline-flex items-center space-x-1 px-2.5 py-1 rounded bg-institutional-navy text-white hover:bg-institutional-navy/90 disabled:opacity-50 flex-shrink-0"
                  >
                    <RotateCcw className="w-3 h-3" />
                    <span>{retryingId === job.id ? "..." : "Retry"}</span>
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
