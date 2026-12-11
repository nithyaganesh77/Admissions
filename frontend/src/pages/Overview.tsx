import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  CreditCard,
  FileText,
  IndianRupee,
  RefreshCw,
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

  const m = data?.metrics || {};
  const recentPayments = data?.payments || [];
  const upcomingDues = data?.upcoming_dues || [];
  const pendingVerifications = data?.pending_verifications || [];
  const syncState = data?.sync_state || {};

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Academy Payment Overview</h2>
          <p className="text-xs text-slate-500">
            Real-time student fee synchronization from GenieCampus (Read-Only)
            {m.test_records_excluded > 0 && ` · ${m.test_records_excluded} synthetic test records excluded from totals`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-2 py-1.5 font-medium">
            Auto-refresh: 15s
          </span>
          {syncState?.last_poll_at && (
            <span className="text-xs text-slate-500 bg-white border border-slate-200 rounded-lg px-2.5 py-1.5">
              Last Poll: {formatIST(syncState.last_poll_at)}
            </span>
          )}
          <button
            onClick={() => load(false)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-xs font-medium text-slate-700"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* KPI Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500 mb-2">
            <span>Paid & Active Students</span>
            <Users className="h-4 w-4 text-indigo-600" />
          </div>
          <div className="text-2xl font-bold text-slate-900">{m.total_students ?? 0}</div>
          <div className="mt-1 text-xs text-slate-500">
            {m.paid_students ?? 0} fully paid · {m.partially_paid_students ?? 0} partial
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500 mb-2">
            <span>Total Collected</span>
            <IndianRupee className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="text-2xl font-bold text-emerald-700">{formatINR(m.total_collected)}</div>
          <div className="mt-1 text-xs text-slate-500">
            of {formatINR(m.total_agreed_fees)} total agreed fees
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500 mb-2">
            <span>Pending Balance</span>
            <CalendarClock className="h-4 w-4 text-amber-600" />
          </div>
          <div className="text-2xl font-bold text-amber-700">{formatINR(m.total_outstanding)}</div>
          <div className="mt-1 text-xs text-slate-500">
            {m.upcoming_payments ?? 0} upcoming · {m.overdue_payments ?? 0} overdue
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500 mb-2">
            <span>Receipts & Verification</span>
            <FileText className="h-4 w-4 text-sky-600" />
          </div>
          <div className="text-2xl font-bold text-slate-900">{m.pending_receipts ?? 0}</div>
          <div className="mt-1 text-xs text-slate-500">
            {m.pending_verifications ?? 0} awaiting transaction · {m.decreased_fee_alerts ?? 0} alerts
          </div>
        </div>
      </div>

      {/* Pending WhatsApp Consent Banner */}
      {(m.pending_consent_count ?? 0) > 0 && (
        <div className="bg-indigo-50 border border-indigo-200 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <div className="text-sm font-semibold text-indigo-950">
              {m.pending_consent_count} Paid Student(s) Awaiting WhatsApp Consent
            </div>
            <div className="text-xs text-indigo-800">
              Confirm parent consent in bulk on the Students page to automatically send held payment PDFs.
            </div>
          </div>
          <button
            onClick={() => onNavigate('students')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shrink-0"
          >
            Confirm in Students <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Pending Verification / Alerts */}
      {pendingVerifications.length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl p-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-900 mb-2">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            Payment Increases Pending Transaction Verification ({pendingVerifications.length})
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {pendingVerifications.map((item: any) => (
              <button
                key={`${item.roll_no}-${item.fee_id}`}
                onClick={() => onOpenStudent(item.roll_no)}
                className="text-left bg-white border border-amber-200 rounded-lg p-3 hover:border-amber-400 transition-colors"
              >
                <div className="flex items-center justify-between">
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
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Two-Column Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Recent Payments */}
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-4 py-3.5 border-b border-slate-100 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <CreditCard className="h-4 w-4 text-indigo-600" />
              <h3 className="text-sm font-semibold text-slate-900">Recent Verified Payments</h3>
            </div>
            <button
              onClick={() => onNavigate('payments')}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-700"
            >
              View all <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="divide-y divide-slate-100">
            {recentPayments.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500">No verified payments recorded yet.</div>
            ) : (
              recentPayments.slice(0, 6).map((p: any) => (
                <div
                  key={`${p.ia_number}-${p.transaction_ref}`}
                  onClick={() => onOpenStudent(p.ia_number)}
                  className="px-4 py-3 hover:bg-slate-50 cursor-pointer flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-slate-900 truncate">
                      {p.student_name || p.ia_number}
                    </div>
                    <div className="text-xs text-slate-500 truncate">
                      {p.ia_number} · Inst #{p.installment_no} · {p.payment_method} · {formatDateIN(p.payment_date)}
                    </div>
                  </div>
                  <div className="text-right shrink-0">
                    <div className="text-sm font-semibold text-emerald-700">{formatINR(p.amount)}</div>
                    <div className="text-[11px] text-slate-500">
                      {p.documind_receipt_no ? (
                        <span className="inline-flex items-center gap-1 text-emerald-700">
                          <CheckCircle2 className="h-3 w-3" /> {p.documind_receipt_no}
                        </span>
                      ) : (
                        'Receipt pending'
                      )}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Upcoming & Overdue Dues */}
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-4 py-3.5 border-b border-slate-100 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <CalendarClock className="h-4 w-4 text-amber-600" />
              <h3 className="text-sm font-semibold text-slate-900">Pending Balances & Due Dates</h3>
            </div>
            <button
              onClick={() => onNavigate('students')}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-700"
            >
              All students <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="divide-y divide-slate-100">
            {upcomingDues.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500">All tracked students are fully paid.</div>
            ) : (
              upcomingDues.slice(0, 6).map((s: any) => (
                <div
                  key={s.ia_number}
                  onClick={() => onOpenStudent(s.ia_number)}
                  className="px-4 py-3 hover:bg-slate-50 cursor-pointer flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-slate-900 truncate">{s.student_name}</div>
                    <div className="text-xs text-slate-500 truncate">
                      {s.ia_number} · {s.board} Class {s.class_grade} · Due: {formatDateIN(s.next_due_date)}
                    </div>
                  </div>
                  <div className="text-right shrink-0">
                    <div className="text-sm font-semibold text-amber-700">{formatINR(s.balance_fee)}</div>
                    <span
                      className={`inline-block text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                        s.due_status === 'Overdue'
                          ? 'bg-rose-100 text-rose-700'
                          : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      {s.due_status}
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
