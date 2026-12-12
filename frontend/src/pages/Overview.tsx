import React, { useMemo, useState } from 'react';
import { useEffect } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  CalendarClock,
  FileText,
  IndianRupee,
  Layers,
  PieChart,
  RefreshCw,
  Trash2,
  TrendingUp,
  Users,
} from 'lucide-react';
import { apiFetch, formatDateIN, formatINR, formatIST } from '../api';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
import { AuthUser, NavSection } from '../types';

interface OverviewProps {
  user: AuthUser;
  onOpenStudent: (iaNumber: string) => void;
  onNavigate: (section: NavSection) => void;
}

export default function Overview({ user, onOpenStudent, onNavigate }: OverviewProps) {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dismissingFeeId, setDismissingFeeId] = useState<number | null>(null);
  const [hoveredBarIdx, setHoveredBarIdx] = useState<number | null>(null);
  const [hoveredSegment, setHoveredSegment] = useState<'paid' | 'partial' | 'unpaid' | null>(null);
  const [chartTab, setChartTab] = useState<'monthly' | 'installments'>('monthly');

  const load = async (silent = false) => {
    if (!silent) setLoading(true);
    if (!silent) setError(null);
    try {
      const res = await apiFetch('/dashboard/overview', user.token);
      setData(res);
      setError(null);
    } catch (err: any) {
      if (!silent) {
        setError(err?.message || 'Failed to load dashboard overview.');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    load(false);
  }, [user.token]);

  useAutoRefresh(() => load(true), 15000, Boolean(user?.token));

  const handleDismissVerification = async (feeId: number, rollNo: string) => {
    if (!window.confirm(`Remove verification alert for ${rollNo}?`)) return;
    setDismissingFeeId(feeId);
    try {
      await apiFetch(`/payment-verifications/${encodeURIComponent(String(feeId))}/dismiss`, user.token, {
        method: 'POST',
      });
      await load(false);
    } catch (err: any) {
      setError(err?.message || 'Failed to remove verification alert.');
    } finally {
      setDismissingFeeId(null);
    }
  };

  const m = data?.metrics || {};
  const recentPayments = data?.payments || [];
  const pendingVerifications = data?.pending_verifications || [];
  const syncState = data?.sync_state || {};
  const charts = data?.charts || {};
  const monthlyChart: any[] = charts.monthly || [];
  const byBoard: any[] = charts.by_board || [];
  const byClass: any[] = charts.by_class || [];

  const totalAgreed = Number(m.total_agreed_fees || 0);
  const totalCollected = Number(m.total_collected || 0);
  const totalOutstanding = Number(m.total_outstanding || 0);
  const collectionPct = totalAgreed > 0 ? Math.min(100, Math.round((totalCollected / totalAgreed) * 100)) : 0;

  const paidStudents = Number(m.paid_students || 0);
  const partialStudents = Number(m.partially_paid_students || 0);
  const unpaidStudents = Number(m.unpaid_students || 0);
  const totalCount = Math.max(1, paidStudents + partialStudents + unpaidStudents);

  const installmentBars = useMemo(() => {
    return (recentPayments as any[])
      .slice(0, 8)
      .reverse()
      .map((p) => ({
        label: `${p.ia_number}`,
        sublabel: `${p.student_name || p.ia_number} · Inst #${p.installment_no} · ${formatDateIN(p.payment_date)}`,
        collected: Number(p.amount || 0),
        admissions: 1,
      }));
  }, [recentPayments]);

  const activeBars =
    chartTab === 'installments' && installmentBars.length > 0
      ? installmentBars
      : monthlyChart.map((row) => ({
          label: row.month,
          sublabel: `${row.admissions || 0} student(s)`,
          collected: Number(row.collected || 0),
          admissions: Number(row.admissions || 0),
        }));

  const maxBarCollected = Math.max(1, ...activeBars.map((b) => b.collected));

  // SVG Donut ring geometry
  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  const collectedArc = (collectionPct / 100) * circumference;

  if (loading && !data) {
    return (
      <div className="py-16 text-center text-sm text-slate-500">Loading payment-first overview...</div>
    );
  }

  if (error && !data) {
    return (
      <div className="rounded-xl bg-rose-50 border border-rose-200 p-4 text-sm text-rose-700 flex items-center justify-between">
        <span>{error}</span>
        <button onClick={() => load(false)} className="px-3 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-medium">
          Retry
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight">Academy Payment Analytics</h2>
          <p className="text-xs text-slate-500">
            Real-time fee collection telemetry from GenieCampus (Read-Only)
            {m.test_records_excluded > 0 && ` · ${m.test_records_excluded} synthetic test records excluded`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-2.5 py-1.5 font-medium">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
            Auto-refresh: 15s
          </span>
          {syncState?.last_poll_at && (
            <span className="text-xs text-slate-600 bg-white border border-slate-200 rounded-lg px-2.5 py-1.5 shadow-2xs">
              Last Poll: {formatIST(syncState.last_poll_at)}
            </span>
          )}
          <button
            onClick={() => load(false)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-200 hover:border-indigo-300 hover:bg-indigo-50/40 text-xs font-semibold text-slate-700 transition-all"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Hero KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <button
          type="button"
          onClick={() => onNavigate('payments')}
          className="group text-left bg-gradient-to-br from-emerald-600 to-teal-700 rounded-2xl p-4 text-white shadow-sm hover:shadow-lg hover:-translate-y-0.5 transition-all"
        >
          <div className="flex items-center justify-between text-xs font-medium text-emerald-100">
            <span>Total Collected</span>
            <span className="p-1.5 rounded-lg bg-white/15">
              <IndianRupee className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 text-2xl font-bold tracking-tight">{formatINR(totalCollected)}</div>
          <div className="mt-1.5 flex items-center justify-between text-xs text-emerald-100">
            <span>{collectionPct}% of {formatINR(totalAgreed)}</span>
            <ArrowUpRight className="h-3.5 w-3.5 opacity-80 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform" />
          </div>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('students')}
          className="group text-left bg-white rounded-2xl border border-slate-200/90 p-4 shadow-sm hover:border-amber-300 hover:shadow-md hover:-translate-y-0.5 transition-all"
        >
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Pending Balance</span>
            <span className="p-1.5 rounded-lg bg-amber-50 text-amber-600">
              <CalendarClock className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900 tracking-tight">{formatINR(totalOutstanding)}</div>
          <div className="mt-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>
              {m.overdue_payments ?? 0} overdue · {m.upcoming_payments ?? 0} upcoming
            </span>
            <ArrowUpRight className="h-3.5 w-3.5 text-slate-400 group-hover:text-amber-600 transition-colors" />
          </div>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('students')}
          className="group text-left bg-white rounded-2xl border border-slate-200/90 p-4 shadow-sm hover:border-indigo-300 hover:shadow-md hover:-translate-y-0.5 transition-all"
        >
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Enrolled Students</span>
            <span className="p-1.5 rounded-lg bg-indigo-50 text-indigo-600">
              <Users className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900 tracking-tight">{m.total_students ?? 0}</div>
          <div className="mt-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>
              {paidStudents} full · {partialStudents} partial
            </span>
            <ArrowUpRight className="h-3.5 w-3.5 text-slate-400 group-hover:text-indigo-600 transition-colors" />
          </div>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('receipts')}
          className="group text-left bg-white rounded-2xl border border-slate-200/90 p-4 shadow-sm hover:border-sky-300 hover:shadow-md hover:-translate-y-0.5 transition-all"
        >
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Receipts & Alerts</span>
            <span className="p-1.5 rounded-lg bg-sky-50 text-sky-600">
              <FileText className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2 text-2xl font-bold text-slate-900 tracking-tight">{m.pending_receipts ?? 0}</div>
          <div className="mt-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>
              {pendingVerifications.length} verification alert(s)
            </span>
            <ArrowUpRight className="h-3.5 w-3.5 text-slate-400 group-hover:text-sky-600 transition-colors" />
          </div>
        </button>
      </div>

      {/* Pending Verification / Alerts (with Admin Remove Option) */}
      {pendingVerifications.length > 0 && (
        <div className="bg-amber-50/90 border border-amber-200 rounded-2xl p-4">
          <div className="flex items-center justify-between gap-2 mb-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
              <AlertTriangle className="h-4 w-4 text-amber-600" />
              Payment Increases Pending Transaction Verification ({pendingVerifications.length})
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {pendingVerifications.map((item: any) => (
              <div
                key={`${item.roll_no}-${item.fee_id}`}
                className="bg-white border border-amber-200 rounded-xl p-3 hover:border-amber-400 transition-all flex flex-col justify-between gap-2 shadow-2xs"
              >
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => onOpenStudent(item.roll_no)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') onOpenStudent(item.roll_no);
                  }}
                  className="text-left cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-slate-900">{item.student_name || item.roll_no}</span>
                    <span className="text-[11px] font-mono text-slate-500">{item.roll_no}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-600">
                    Paid: <span className="font-semibold text-slate-900">{formatINR(item.last_seen_fee_paid)}</span>{' '}
                    (prev {formatINR(item.previous_fee_paid)})
                  </div>
                  <div className="mt-1 text-[11px] font-medium text-amber-700">
                    {item.last_verified_status === 'decreased_fee_paid'
                      ? 'Decreased fee_paid — manual verification required'
                      : item.last_verified_status || 'Payment recorded — receipt pending verification'}
                  </div>
                </div>
                {user.role === 'admin' && item.fee_id != null && (
                  <div className="pt-1.5 border-t border-amber-100 flex justify-end">
                    <button
                      type="button"
                      onClick={() => handleDismissVerification(Number(item.fee_id), item.roll_no)}
                      disabled={dismissingFeeId === Number(item.fee_id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50 transition-colors"
                    >
                      <Trash2 className="h-3 w-3" />
                      {dismissingFeeId === Number(item.fee_id) ? 'Removing...' : 'Remove'}
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Visual Payments Analytics Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Interactive Fee Recovery Ring & Status Split */}
        <div className="lg:col-span-5 bg-white rounded-2xl border border-slate-200 p-5 shadow-sm flex flex-col justify-between gap-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-xl bg-indigo-50 text-indigo-600">
                <PieChart className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-900">Fee Recovery & Payment Mix</h3>
                <p className="text-[11px] text-slate-500">Hover segments or click to inspect students</p>
              </div>
            </div>
            <span className="px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-bold">
              {collectionPct}% Collected
            </span>
          </div>

          <div className="flex flex-col sm:flex-row items-center gap-6">
            <div className="relative flex items-center justify-center shrink-0">
              <svg width="140" height="140" viewBox="0 0 140 140" className="-rotate-90">
                <circle
                  cx="70"
                  cy="70"
                  r={radius}
                  fill="none"
                  stroke="#f1f5f9"
                  strokeWidth="16"
                />
                <circle
                  cx="70"
                  cy="70"
                  r={radius}
                  fill="none"
                  stroke="url(#collectedGradient)"
                  strokeWidth="16"
                  strokeLinecap="round"
                  strokeDasharray={`${collectedArc} ${circumference}`}
                  className="transition-all duration-700 ease-out"
                />
                <defs>
                  <linearGradient id="collectedGradient" x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="#10b981" />
                    <stop offset="100%" stopColor="#4f46e5" />
                  </linearGradient>
                </defs>
              </svg>
              <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
                <span className="text-2xl font-extrabold text-slate-900">{collectionPct}%</span>
                <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">Recovered</span>
              </div>
            </div>

            <div className="flex-1 w-full space-y-2.5">
              <div className="flex items-center justify-between text-xs p-2.5 rounded-xl bg-emerald-50/70 border border-emerald-100">
                <span className="font-medium text-emerald-900">Collected Fees</span>
                <span className="font-bold text-emerald-700">{formatINR(totalCollected)}</span>
              </div>
              <div className="flex items-center justify-between text-xs p-2.5 rounded-xl bg-amber-50/70 border border-amber-100">
                <span className="font-medium text-amber-900">Pending Receivables</span>
                <span className="font-bold text-amber-700">{formatINR(totalOutstanding)}</span>
              </div>
              <div className="flex items-center justify-between text-xs px-2.5 py-1.5 text-slate-500">
                <span>Total Agreed Fee</span>
                <span className="font-semibold text-slate-800">{formatINR(totalAgreed)}</span>
              </div>
            </div>
          </div>

          {/* Interactive Student Status Stacked Bar */}
          <div className="space-y-2 pt-2 border-t border-slate-100">
            <div className="flex items-center justify-between text-[11px] font-semibold text-slate-600">
              <span>Student Fee Status Distribution</span>
              <span>{paidStudents + partialStudents + unpaidStudents} Active</span>
            </div>
            <div className="h-3 w-full rounded-full bg-slate-100 overflow-hidden flex">
              <div
                onMouseEnter={() => setHoveredSegment('paid')}
                onMouseLeave={() => setHoveredSegment(null)}
                onClick={() => onNavigate('students')}
                style={{ width: `${(paidStudents / totalCount) * 100}%` }}
                className="bg-emerald-500 hover:bg-emerald-400 cursor-pointer transition-all duration-300"
                title={`Fully Paid: ${paidStudents}`}
              />
              <div
                onMouseEnter={() => setHoveredSegment('partial')}
                onMouseLeave={() => setHoveredSegment(null)}
                onClick={() => onNavigate('students')}
                style={{ width: `${(partialStudents / totalCount) * 100}%` }}
                className="bg-indigo-500 hover:bg-indigo-400 cursor-pointer transition-all duration-300"
                title={`Partially Paid: ${partialStudents}`}
              />
              <div
                onMouseEnter={() => setHoveredSegment('unpaid')}
                onMouseLeave={() => setHoveredSegment(null)}
                onClick={() => onNavigate('students')}
                style={{ width: `${(unpaidStudents / totalCount) * 100}%` }}
                className="bg-amber-400 hover:bg-amber-300 cursor-pointer transition-all duration-300"
                title={`Unpaid: ${unpaidStudents}`}
              />
            </div>
            <div className="flex flex-wrap gap-3 text-[11px]">
              <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md transition-colors ${hoveredSegment === 'paid' ? 'bg-emerald-100 text-emerald-900 font-semibold' : 'text-slate-600'}`}>
                <span className="h-2 w-2 rounded-full bg-emerald-500" /> Fully Paid ({paidStudents})
              </span>
              <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md transition-colors ${hoveredSegment === 'partial' ? 'bg-indigo-100 text-indigo-900 font-semibold' : 'text-slate-600'}`}>
                <span className="h-2 w-2 rounded-full bg-indigo-500" /> Partial ({partialStudents})
              </span>
              {unpaidStudents > 0 && (
                <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md transition-colors ${hoveredSegment === 'unpaid' ? 'bg-amber-100 text-amber-900 font-semibold' : 'text-slate-600'}`}>
                  <span className="h-2 w-2 rounded-full bg-amber-400" /> Unpaid ({unpaidStudents})
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Interactive Collections Bar Chart */}
        <div className="lg:col-span-7 bg-white rounded-2xl border border-slate-200 p-5 shadow-sm flex flex-col justify-between gap-4">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-xl bg-emerald-50 text-emerald-600">
                <BarChart3 className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-900">Collections & Payment Flow</h3>
                <p className="text-[11px] text-slate-500">Hover bars for detailed breakdown or switch view</p>
              </div>
            </div>
            <div className="inline-flex rounded-xl border border-slate-200 bg-slate-50 p-0.5 text-xs self-start sm:self-auto">
              <button
                type="button"
                onClick={() => {
                  setChartTab('monthly');
                  setHoveredBarIdx(null);
                }}
                className={`px-3 py-1.5 rounded-lg font-semibold transition-all ${
                  chartTab === 'monthly' ? 'bg-white text-indigo-700 shadow-xs' : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                Monthly Trend
              </button>
              <button
                type="button"
                onClick={() => {
                  setChartTab('installments');
                  setHoveredBarIdx(null);
                }}
                className={`px-3 py-1.5 rounded-lg font-semibold transition-all ${
                  chartTab === 'installments' ? 'bg-white text-indigo-700 shadow-xs' : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                Per Payment ({installmentBars.length})
              </button>
            </div>
          </div>

          {activeBars.length === 0 ? (
            <div className="py-14 text-center text-xs text-slate-500">
              Collection charts will populate automatically once post-cutover payments are recorded.
            </div>
          ) : (
            <div className="space-y-3">
              {/* Hover Inspector Strip */}
              <div className="min-h-[34px] flex items-center justify-between px-3 py-1.5 rounded-xl bg-slate-50 border border-slate-100 text-xs">
                {hoveredBarIdx !== null && activeBars[hoveredBarIdx] ? (
                  <>
                    <span className="font-semibold text-slate-800 truncate">
                      {activeBars[hoveredBarIdx].label} ·{' '}
                      <span className="font-normal text-slate-500">{activeBars[hoveredBarIdx].sublabel}</span>
                    </span>
                    <span className="font-bold text-indigo-700 shrink-0 ml-2">
                      {formatINR(activeBars[hoveredBarIdx].collected)}
                    </span>
                  </>
                ) : (
                  <span className="text-slate-500 flex items-center gap-1.5">
                    <TrendingUp className="h-3.5 w-3.5 text-indigo-500" />
                    Hover any bar below to inspect collected fee details
                  </span>
                )}
              </div>

              {/* Interactive Bars */}
              <div className="h-48 flex items-end gap-3 pt-4 px-2 border-b border-slate-100">
                {activeBars.map((bar, idx) => {
                  const pctHeight = Math.max(10, Math.round((bar.collected / maxBarCollected) * 100));
                  const isHovered = hoveredBarIdx === idx;
                  return (
                    <div
                      key={`${bar.label}-${idx}`}
                      onMouseEnter={() => setHoveredBarIdx(idx)}
                      onMouseLeave={() => setHoveredBarIdx(null)}
                      onClick={() => onNavigate('payments')}
                      className="flex-1 h-full flex flex-col items-center justify-end gap-2 cursor-pointer group min-w-[36px]"
                    >
                      <div className="text-[11px] font-bold text-slate-700 group-hover:text-indigo-700 transition-colors">
                        {formatINR(bar.collected)}
                      </div>
                      <div
                        style={{ height: `${pctHeight}%` }}
                        className={`w-full max-w-[52px] rounded-t-xl transition-all duration-300 ${
                          isHovered
                            ? 'bg-gradient-to-t from-indigo-600 to-violet-500 shadow-lg shadow-indigo-500/25 scale-[1.03]'
                            : 'bg-gradient-to-t from-indigo-500/90 to-sky-400/90'
                        }`}
                      />
                      <div className="pb-1 text-[11px] font-semibold text-slate-600 truncate max-w-full">
                        {bar.label}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Board & Class Collection Breakdown */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* By Board */}
        <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-xl bg-violet-50 text-violet-600">
                <Layers className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-900">Collections by Board</h3>
                <p className="text-[11px] text-slate-500">Collected vs. agreed fee across active boards</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('students')}
              className="text-xs font-semibold text-indigo-600 hover:text-indigo-700"
            >
              View Students
            </button>
          </div>
          {byBoard.length === 0 ? (
            <div className="py-6 text-center text-xs text-slate-500">No board collection data yet.</div>
          ) : (
            <div className="space-y-3">
              {byBoard.map((row: any) => {
                const agreed = Number(row.agreed || 0);
                const collected = Number(row.collected || 0);
                const pct = agreed > 0 ? Math.min(100, Math.round((collected / agreed) * 100)) : 0;
                return (
                  <div key={row.board} className="space-y-1.5 p-2.5 rounded-xl hover:bg-slate-50 transition-colors">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-slate-900">
                        {row.board}{' '}
                        <span className="font-normal text-slate-500">({row.students} student{row.students === 1 ? '' : 's'})</span>
                      </span>
                      <span className="font-bold text-emerald-700">
                        {formatINR(collected)}{' '}
                        <span className="font-normal text-slate-400">/ {formatINR(agreed)} ({pct}%)</span>
                      </span>
                    </div>
                    <div className="h-2.5 w-full rounded-full bg-slate-100 overflow-hidden">
                      <div
                        style={{ width: `${Math.max(4, pct)}%` }}
                        className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-emerald-500 transition-all duration-500"
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* By Class */}
        <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-xl bg-sky-50 text-sky-600">
                <BarChart3 className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-900">Collections by Class</h3>
                <p className="text-[11px] text-slate-500">Fee recovery split across grade batches</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('payments')}
              className="text-xs font-semibold text-indigo-600 hover:text-indigo-700"
            >
              Payment Ledger
            </button>
          </div>
          {byClass.length === 0 ? (
            <div className="py-6 text-center text-xs text-slate-500">No class collection data yet.</div>
          ) : (
            <div className="space-y-3">
              {byClass.map((row: any) => {
                const agreed = Number(row.agreed || 0);
                const collected = Number(row.collected || 0);
                const pct = agreed > 0 ? Math.min(100, Math.round((collected / agreed) * 100)) : 0;
                return (
                  <div key={row.class_grade} className="space-y-1.5 p-2.5 rounded-xl hover:bg-slate-50 transition-colors">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-slate-900">
                        Class {row.class_grade}{' '}
                        <span className="font-normal text-slate-500">({row.students} student{row.students === 1 ? '' : 's'})</span>
                      </span>
                      <span className="font-bold text-indigo-700">
                        {formatINR(collected)}{' '}
                        <span className="font-normal text-slate-400">/ {formatINR(agreed)} ({pct}%)</span>
                      </span>
                    </div>
                    <div className="h-2.5 w-full rounded-full bg-slate-100 overflow-hidden">
                      <div
                        style={{ width: `${Math.max(4, pct)}%` }}
                        className="h-full rounded-full bg-gradient-to-r from-sky-500 to-indigo-600 transition-all duration-500"
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
