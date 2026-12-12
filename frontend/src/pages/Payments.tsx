import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, CreditCard, Download, RefreshCw, Search, Trash2 } from 'lucide-react';
import { apiFetch, formatINR, formatIST, openAuthorizedPdf } from '../api';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
import { AuthUser, DetectedIncreaseRow, PaymentRow } from '../types';

interface PaymentsProps {
  user: AuthUser;
  onOpenStudent: (iaNumber: string) => void;
}

export default function Payments({ user, onOpenStudent }: PaymentsProps) {
  const [items, setItems] = useState<PaymentRow[]>([]);
  const [detected, setDetected] = useState<DetectedIncreaseRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(20);
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dismissingFeeId, setDismissingFeeId] = useState<number | null>(null);

  const load = async (targetPage = page, silent = false) => {
    if (!silent) setLoading(true);
    if (!silent) setError(null);
    try {
      const params = new URLSearchParams({
        page: String(targetPage),
        page_size: String(pageSize),
      });
      if (q.trim()) params.set('q', q.trim());
      if (status !== 'all') params.set('status', status);
      const res = await apiFetch(`/payments?${params.toString()}`, user.token);
      setItems(res.items || []);
      setDetected(res.detected_increases || []);
      setTotal(res.total || 0);
      setError(null);
    } catch (err: any) {
      if (!silent) {
        setError(err?.message || 'Failed to load payments.');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    load(1, false);
    setPage(1);
  }, [status]);

  useAutoRefresh(() => load(page, true), 15000, Boolean(user?.token));

  const handleDismissVerification = async (e: React.MouseEvent, feeId: number, rollNo: string) => {
    e.stopPropagation();
    if (!window.confirm(`Remove verification alert for ${rollNo}?`)) return;
    setDismissingFeeId(feeId);
    try {
      await apiFetch(`/payment-verifications/${encodeURIComponent(String(feeId))}/dismiss`, user.token, {
        method: 'POST',
      });
      await load(page, false);
    } catch (err: any) {
      setError(err?.message || 'Failed to remove verification alert.');
    } finally {
      setDismissingFeeId(null);
    }
  };

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    load(1);
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <CreditCard className="h-5 w-5 text-indigo-600" />
            Payments & Installments
          </h2>
          <p className="text-xs text-slate-500">
            Distinguishes verified transactions from cumulative fee increases awaiting transaction confirmation.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-2 py-1 font-medium">
            Auto-refresh: 15s
          </span>
          <div className="text-xs text-slate-500 font-medium">{total} verified record(s)</div>
          <button
            type="button"
            onClick={() => load(page, false)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-xs font-medium text-slate-700"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Detected Cumulative Increases / Decreased Alerts */}
      {detected.length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl p-4 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            Detected Cumulative Changes Pending Verification ({detected.length})
          </div>
          <div className="overflow-x-auto bg-white rounded-lg border border-amber-200">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-amber-50/70 border-b border-amber-200 text-amber-900 font-semibold">
                  <th className="px-3 py-2">Roll No</th>
                  <th className="px-3 py-2">Student</th>
                  <th className="px-3 py-2">Type</th>
                  <th className="px-3 py-2 text-right">Prev Paid</th>
                  <th className="px-3 py-2 text-right">Current Paid</th>
                  <th className="px-3 py-2 text-right">Delta</th>
                  <th className="px-3 py-2">Updated</th>
                  {user.role === 'admin' && <th className="px-3 py-2 text-right">Action</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-amber-100">
                {detected.map((d) => (
                  <tr
                    key={`${d.ia_number}-${d.fee_id}`}
                    onClick={() => onOpenStudent(d.ia_number)}
                    className="hover:bg-amber-50/40 cursor-pointer"
                  >
                    <td className="px-3 py-2 font-mono font-semibold text-indigo-700">{d.ia_number}</td>
                    <td className="px-3 py-2 font-medium text-slate-900">{d.student_name}</td>
                    <td className="px-3 py-2">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                          d.last_verified_status === 'decreased_fee_paid'
                            ? 'bg-rose-100 text-rose-700'
                            : 'bg-amber-100 text-amber-800'
                        }`}
                      >
                        {d.last_verified_status === 'decreased_fee_paid'
                          ? 'Decreased Amount — Manual Check'
                          : d.last_verified_status || 'Detected Cumulative Increase'}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-right">{formatINR(d.previous_fee_paid)}</td>
                    <td className="px-3 py-2 text-right font-semibold">{formatINR(d.last_seen_fee_paid)}</td>
                    <td className="px-3 py-2 text-right font-semibold text-amber-800">
                      {d.delta_amount >= 0 ? `+${formatINR(d.delta_amount)}` : formatINR(d.delta_amount)}
                    </td>
                    <td className="px-3 py-2 text-slate-500">{formatIST(d.updated_at)}</td>
                    {user.role === 'admin' && (
                      <td className="px-3 py-2 text-right">
                        <button
                          type="button"
                          onClick={(e) => handleDismissVerification(e, Number(d.fee_id), d.ia_number)}
                          disabled={dismissingFeeId === Number(d.fee_id)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                        >
                          <Trash2 className="h-3 w-3" />
                          {dismissingFeeId === Number(d.fee_id) ? 'Removing...' : 'Remove'}
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Quick Filter Chips + Search & Filter */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {[
            { id: 'all', label: 'All Transactions' },
            { id: 'verified', label: 'Verified Only' },
            { id: 'unverified', label: 'Pending Verification' },
          ].map((chip) => (
            <button
              key={chip.id}
              type="button"
              onClick={() => setStatus(chip.id)}
              className={`px-3 py-1.5 rounded-full text-xs font-semibold border transition-all ${
                status === chip.id
                  ? 'bg-indigo-600 text-white border-indigo-600 shadow-xs'
                  : 'bg-white text-slate-600 border-slate-200 hover:border-indigo-300 hover:text-indigo-700'
              }`}
            >
              {chip.label}
            </button>
          ))}
        </div>
        <div className="text-xs font-semibold text-slate-600 bg-white border border-slate-200 rounded-full px-3 py-1">
          Page Volume: <span className="text-emerald-700">{formatINR(items.reduce((acc, p) => acc + Number(p.amount || 0), 0))}</span>
        </div>
      </div>

      <form
        onSubmit={handleSearch}
        className="bg-white rounded-2xl border border-slate-200 p-3 sm:p-4 shadow-sm flex flex-col sm:flex-row gap-3"
      >
        <div className="flex-1 relative">
          <Search className="h-4 w-4 text-slate-400 absolute left-3 top-2.5" />
          <input
            type="text"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search roll no, student name, transaction ref..."
            className="w-full pl-9 pr-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        <button
          type="submit"
          className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold transition-colors"
        >
          Search
        </button>
      </form>

      {error && (
        <div className="bg-rose-50 border border-rose-200 rounded-xl p-3 text-xs text-rose-700">{error}</div>
      )}

      {/* Verified Payments Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                <th className="px-4 py-3">Date</th>
                <th className="px-4 py-3">Roll No / Student</th>
                <th className="px-4 py-3">Transaction Ref</th>
                <th className="px-4 py-3">Verification</th>
                <th className="px-4 py-3 text-right">Amount</th>
                <th className="px-4 py-3">Receipt</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-4 py-10 text-center text-xs text-slate-500">
                    Loading payments...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-10 text-center text-xs text-slate-500">
                    No matching payment transactions found.
                  </td>
                </tr>
              ) : (
                items.map((p) => (
                  <tr
                    key={p.id}
                    onClick={() => onOpenStudent(p.ia_number)}
                    className="hover:bg-indigo-50/40 cursor-pointer transition-colors"
                  >
                    <td className="px-4 py-3 text-xs text-slate-600 whitespace-nowrap">
                      {formatIST(p.payment_date)}
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-900">{p.student_name || p.ia_number}</div>
                      <div className="text-xs font-mono text-indigo-700">
                        {p.ia_number} · Inst #{p.installment_no}
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-700">{p.transaction_ref}</td>
                    <td className="px-4 py-3">
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                        <CheckCircle2 className="h-3 w-3" />
                        {p.verification_type || 'Verified Transaction'}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right font-semibold text-emerald-700 whitespace-nowrap">
                      {formatINR(p.amount)}
                    </td>
                    <td className="px-4 py-3 text-xs" onClick={(e) => e.stopPropagation()}>
                      {p.documind_receipt_no ? (
                        <button
                          type="button"
                          onClick={() => {
                            const href = p.documind_document_id
                              ? `/api/v1/receipts/documents/${encodeURIComponent(p.documind_document_id)}/pdf`
                              : p.receipt_pdf_url || `/api/v1/receipts/${encodeURIComponent(p.ia_number)}/mock-pdf`;
                            openAuthorizedPdf(href, user.token, true, `${p.documind_receipt_no}.pdf`).catch((e) => setError(e.message));
                          }}
                          className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800 hover:underline"
                        >
                          <Download className="h-3.5 w-3.5" />
                          {p.documind_receipt_no}
                        </button>
                      ) : (
                        <span className="text-amber-700">Pending</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="px-4 py-3 border-t border-slate-100 flex items-center justify-between text-xs text-slate-600">
          <span>
            Page {page} of {totalPages}
          </span>
          <div className="flex items-center gap-2">
            <button
              disabled={page <= 1}
              onClick={() => {
                const next = page - 1;
                setPage(next);
                load(next);
              }}
              className="p-1.5 rounded-lg border border-slate-200 disabled:opacity-40 hover:bg-slate-50"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <button
              disabled={page >= totalPages}
              onClick={() => {
                const next = page + 1;
                setPage(next);
                load(next);
              }}
              className="p-1.5 rounded-lg border border-slate-200 disabled:opacity-40 hover:bg-slate-50"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
