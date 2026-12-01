import React, { useEffect, useState } from 'react';
import { CheckCircle2, Clock, Loader2, AlertTriangle, XCircle, Sparkles, RefreshCw, ChevronDown, ChevronUp } from 'lucide-react';
import { apiFetch, formatIST } from '../api';
import { TrackerStep } from '../types';

interface Props {
  iaNumber: string;
  token: string;
  canRetry?: boolean;
  durationMs?: number;
  onComplete?: (steps: TrackerStep[]) => void;
}

const STATUS_BADGE: Record<string, { bg: string; icon: any }> = {
  Pending: { bg: 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300', icon: Clock },
  Processing: { bg: 'bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300', icon: Loader2 },
  Completed: { bg: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300', icon: CheckCircle2 },
  Failed: { bg: 'bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300', icon: XCircle },
  'Requires attention': { bg: 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300', icon: AlertTriangle },
  Simulated: { bg: 'bg-purple-100 text-purple-700 dark:bg-purple-950 dark:text-purple-300', icon: Sparkles },
};

export const AutomationTracker: React.FC<Props> = ({ iaNumber, token, canRetry, durationMs, onComplete }) => {
  const [steps, setSteps] = useState<TrackerStep[]>([]);
  const [loading, setLoading] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [expandedStep, setExpandedStep] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fetchTracker = async () => {
    try {
      const res = await apiFetch<{ ia_number: string; onboarding_status: string; steps: TrackerStep[] }>(
        `/admissions/${encodeURIComponent(iaNumber)}/tracker`,
        token
      );
      setSteps(res.steps);
      setError(null);
      if (onComplete) onComplete(res.steps);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchTracker();
    const timer = setInterval(fetchTracker, 5000);
    return () => clearInterval(timer);
  }, [iaNumber]);

  if (loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-slate-500 p-4">
        <Loader2 className="w-4 h-4 animate-spin" /> Loading automation progress...
      </div>
    );
  }

  if (error) return <div className="p-4 rounded-xl bg-rose-50 text-rose-700 text-sm">{error}</div>;

  const completed = steps.filter((s) => s.status === 'Completed').length;
  const simulated = steps.filter((s) => s.status === 'Simulated').length;
  const pending = steps.filter((s) => s.status === 'Pending' || s.status === 'Processing').length;
  const failed = steps.filter((s) => s.status === 'Failed' || s.status === 'Requires attention').length;
  const pct = steps.length ? Math.round(((completed + simulated) / steps.length) * 100) : 0;
  const currentOp = steps.find((s) => s.status === 'Processing' || s.status === 'Failed' || s.status === 'Pending')?.title || 'All operations finished';

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
            Live Automation Progress — {iaNumber}
          </h3>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Current: {currentOp} {durationMs ? `• ${durationMs} ms` : ''}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={fetchTracker}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 text-xs font-medium"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button
            onClick={() => setExpanded(!expanded)}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300 text-xs font-medium"
          >
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            {expanded ? 'Compact View' : 'Inspect All 12 Steps'}
          </button>
        </div>
      </div>

      {/* Compact Summary Bar */}
      <div className="space-y-2">
        <div className="w-full h-2.5 bg-slate-100 dark:bg-slate-800 rounded-full overflow-hidden">
          <div className="h-full bg-indigo-600 transition-all" style={{ width: `${pct}%` }} />
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-xs">
          <div className="p-2 rounded-xl bg-slate-50 dark:bg-slate-950">Overall: <strong>{pct}%</strong></div>
          <div className="p-2 rounded-xl bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200">Completed: <strong>{completed}</strong></div>
          <div className="p-2 rounded-xl bg-purple-50 text-purple-800 dark:bg-purple-950/40 dark:text-purple-200">Simulated: <strong>{simulated}</strong></div>
          <div className="p-2 rounded-xl bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">Pending: <strong>{pending}</strong></div>
          <div className="p-2 rounded-xl bg-rose-50 text-rose-800 dark:bg-rose-950/40 dark:text-rose-200">Attention/Failed: <strong>{failed}</strong></div>
        </div>
      </div>

      {/* Expandable Steps */}
      {expanded && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 pt-2">
          {steps.map((s) => {
            const cfg = STATUS_BADGE[s.status] || STATUS_BADGE.Pending;
            const Icon = cfg.icon;
            const isOpen = expandedStep === s.step;
            return (
              <div
                key={s.step}
                className="p-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-950/40"
              >
                <button
                  type="button"
                  onClick={() => setExpandedStep(isOpen ? null : s.step)}
                  className="w-full flex items-center justify-between gap-2 text-left"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="h-5 w-5 rounded-full bg-indigo-50 text-indigo-700 text-[11px] font-semibold flex items-center justify-center shrink-0">
                      {s.step}
                    </span>
                    <span className="text-xs font-medium truncate">{s.title}</span>
                  </div>
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium shrink-0 ${cfg.bg}`}>
                    <Icon className={`w-3 h-3 ${s.status === 'Processing' ? 'animate-spin' : ''}`} />
                    {s.status}
                  </span>
                </button>
                {isOpen && (
                  <div className="mt-2 pt-2 border-t border-slate-200/70 dark:border-slate-800 text-xs text-slate-600 dark:text-slate-400 space-y-1">
                    <div>{s.explanation}</div>
                    {s.completed_at && <div className="text-[11px] text-slate-400">{formatIST(s.completed_at)}</div>}
                    {s.error && canRetry && (
                      <button onClick={fetchTracker} className="text-indigo-600 underline font-medium">
                        Retry Step
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
