import React, { useEffect, useState } from 'react';
import { AlertCircle, Download, Eye, FileText, RefreshCw } from 'lucide-react';
import { apiFetch, formatINR, formatIST, openAuthorizedPdf } from '../api';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
import { AuthUser } from '../types';

interface ReceiptsProps {
  user: AuthUser;
  onOpenStudent: (iaNumber: string) => void;
}

export default function Receipts({ user, onOpenStudent }: ReceiptsProps) {
  const [receipts, setReceipts] = useState<any[]>([]);
  const [queue, setQueue] = useState<any[]>([]);
  const [mockMode, setMockMode] = useState(false);
  const [loading, setLoading] = useState(true);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = async (silent = false) => {
    if (!silent) setLoading(true);
    if (!silent) setError(null);
    try {
      const res = await apiFetch('/receipts', user.token);
      setReceipts(res.receipts || res.invoices || []);
      setQueue(res.billing_queue || []);
      setMockMode(Boolean(res.documind_mock_mode));
      setError(null);
    } catch (err: any) {
      if (!silent) {
        setError(err?.message || 'Failed to load receipts.');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    load(false);
  }, [user.token]);

  useAutoRefresh(() => load(true), 15000, Boolean(user?.token));

  const handleRetryQueue = async (queueId: string) => {
    setRetryingId(queueId);
    try {
      await apiFetch(`/billing-queue/${encodeURIComponent(queueId)}/retry`, user.token, { method: 'POST' });
      await load();
    } catch (err: any) {
      setError(err?.message || 'Retry failed.');
    } finally {
      setRetryingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <FileText className="h-5 w-5 text-indigo-600" />
            DocuMind Receipts
          </h2>
          <p className="text-xs text-slate-500">
            Download official fee receipts or retry pending receipt generation items.
            {mockMode && ' · Test Receipt Mode is active (test receipts clearly labeled).'}
          </p>
        </div>
        <div className="flex items-center gap-2 self-start sm:self-auto">
          <span className="text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-2 py-1.5 font-medium">
            Auto-refresh: 15s
          </span>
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

      {error && (
        <div className="bg-rose-50 border border-rose-200 rounded-xl p-3 text-xs text-rose-700">{error}</div>
      )}

      {/* Pending / Failed Billing Queue */}
      {queue.filter((q) => q.status !== 'Completed').length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl p-4 space-y-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
            <AlertCircle className="h-4 w-4 text-amber-600" />
            Receipt Generation Recovery Queue
          </div>
          <div className="space-y-2">
            {queue
              .filter((q) => q.status !== 'Completed')
              .map((q) => (
                <div
                  key={q.id}
                  className="bg-white border border-amber-200 rounded-lg px-3 py-2 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs"
                >
                  <div>
                    <span className="font-mono font-semibold text-indigo-700">{q.ia_number}</span> ·{' '}
                    <span className="text-slate-700">{q.error_reason || q.status}</span>
                  </div>
                  {(user.role === 'admin' || user.role === 'accountant') && (
                    <button
                      onClick={() => handleRetryQueue(q.id)}
                      disabled={retryingId === q.id}
                      className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white font-semibold disabled:opacity-50 self-start sm:self-auto"
                    >
                      {retryingId === q.id ? 'Retrying...' : 'Retry Receipt'}
                    </button>
                  )}
                </div>
              ))}
          </div>
        </div>
      )}

      {/* Receipts Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                <th className="px-4 py-3">Document No</th>
                <th className="px-4 py-3">Student / Roll No</th>
                <th className="px-4 py-3">Type & Status</th>
                <th className="px-4 py-3 text-right">Detected Amt</th>
                <th className="px-4 py-3 text-right">Total Paid</th>
                <th className="px-4 py-3 text-right">Pending</th>
                <th className="px-4 py-3">Generated</th>
                <th className="px-4 py-3 text-right">PDF / Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {loading ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-xs text-slate-500">
                    Loading receipts...
                  </td>
                </tr>
              ) : receipts.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-xs text-slate-500">
                    No documents found.
                  </td>
                </tr>
              ) : (
                receipts.map((r) => {
                  const pdfHref = r.documind_document_id
                    ? `/api/v1/receipts/documents/${encodeURIComponent(r.documind_document_id)}/pdf`
                    : r.receipt_pdf_url || `/api/v1/receipts/${encodeURIComponent(r.ia_number)}/mock-pdf`;
                  return (
                    <tr key={r.ia_number} className="hover:bg-slate-50">
                      <td className="px-4 py-3">
                        {r.documind_receipt_no ? (
                          <div className="font-mono text-xs font-semibold text-slate-900">
                            {r.documind_receipt_no}
                          </div>
                        ) : (
                          <span className="text-xs text-amber-700 font-medium">Pending</span>
                        )}
                      </td>
                      <td
                        onClick={() => onOpenStudent(r.ia_number)}
                        className="px-4 py-3 cursor-pointer"
                      >
                        <div className="font-semibold text-slate-900">{r.student_name}</div>
                        <div className="text-xs font-mono text-indigo-700">{r.ia_number}</div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200 text-[10px] font-semibold">
                            {r.document_type_label || 'Payment Acknowledgement'}
                          </span>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                              r.doc_status === 'Test Document'
                                ? 'bg-purple-50 text-purple-700 border border-purple-200'
                                : r.doc_status === 'Failed Generation'
                                ? 'bg-rose-50 text-rose-700 border border-rose-200'
                                : r.doc_status === 'Issued'
                                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                                : 'bg-amber-50 text-amber-800 border border-amber-200'
                            }`}
                          >
                            {r.doc_status || 'Test Document'}
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-500 mt-0.5">
                          {r.verification_status || 'Cumulative Fee Sync'}
                          {r.queue_status ? ` · Retry: ${r.queue_status}` : ''}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right font-semibold text-slate-800 whitespace-nowrap">
                        {formatINR(r.latest_payment_amount ?? r.paid_amount)}
                      </td>
                      <td className="px-4 py-3 text-right font-semibold text-emerald-700 whitespace-nowrap">
                        {formatINR(r.paid_amount)}
                      </td>
                      <td className="px-4 py-3 text-right font-semibold text-amber-700 whitespace-nowrap">
                        {formatINR(r.balance_fee)}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-500 whitespace-nowrap">
                        {formatIST(r.generation_date || r.updated_at)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {r.documind_receipt_no ? (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              onClick={() => openAuthorizedPdf(pdfHref, user.token, false, `${r.documind_receipt_no}.pdf`).catch((e) => setError(e.message))}
                              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold"
                            >
                              <Eye className="h-3.5 w-3.5" />
                              View
                            </button>
                            <button
                              onClick={() => openAuthorizedPdf(pdfHref, user.token, true, `${r.documind_receipt_no}.pdf`).catch((e) => setError(e.message))}
                              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-indigo-50 hover:bg-indigo-100 text-indigo-700 text-xs font-semibold"
                            >
                              <Download className="h-3.5 w-3.5" />
                              Download
                            </button>
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
