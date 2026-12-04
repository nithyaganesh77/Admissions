import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Contact,
  Download,
  FileText,
  MessageSquare,
} from 'lucide-react';
import { apiFetch, formatDateIN, formatINR, formatIST, openAuthorizedPdf } from '../api';
import { AuthUser } from '../types';

interface StudentDetailsProps {
  user: AuthUser;
  iaNumber: string;
  onBack: () => void;
}

export default function StudentDetails({ user, iaNumber, onBack }: StudentDetailsProps) {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    apiFetch(`/students/${encodeURIComponent(iaNumber)}`, user.token)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err: any) => {
        if (active) setError(err?.message || 'Failed to load student details.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [iaNumber, user.token]);

  if (loading) {
    return <div className="py-12 text-center text-sm text-slate-500">Loading student profile...</div>;
  }

  if (error || !data?.student) {
    return (
      <div className="space-y-3">
        <button
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-600 hover:text-indigo-700"
        >
          <ArrowLeft className="h-4 w-4" /> Back to Students
        </button>
        <div className="bg-rose-50 border border-rose-200 rounded-xl p-4 text-sm text-rose-700">
          {error || 'Student not found.'}
        </div>
      </div>
    );
  }

  const s = data.student;
  const payments = data.payments || [];
  const contactSync = data.contact_sync;
  const waOutbox = data.whatsapp_outbox || [];
  const feeVerification = data.fee_verification || [];
  const batchGroup = data.batch_group;

  const receiptPdfHref = s.documind_document_id
    ? `/api/v1/receipts/documents/${encodeURIComponent(s.documind_document_id)}/pdf`
    : s.receipt_pdf_url || `/api/v1/receipts/${encodeURIComponent(s.ia_number)}/mock-pdf`;

  return (
    <div className="space-y-6">
      <button
        onClick={onBack}
        className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:text-indigo-700"
      >
        <ArrowLeft className="h-4 w-4" /> Back to Students
      </button>

      {/* Profile Header */}
      <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-bold text-slate-900">{s.student_name}</h2>
            <span className="font-mono text-xs font-semibold px-2.5 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200">
              {s.ia_number}
            </span>
            <span
              className={`text-xs font-semibold px-2.5 py-0.5 rounded-full ${
                s.is_historical_student
                  ? 'bg-slate-100 text-slate-700'
                  : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
              }`}
            >
              {s.eligibility_label || (s.is_historical_student ? 'Historical Student' : 'New Eligible Admission')}
            </span>
            <span
              className={`text-xs font-semibold px-2.5 py-0.5 rounded-full ${
                s.balance_fee <= 0
                  ? 'bg-emerald-100 text-emerald-700'
                  : 'bg-amber-100 text-amber-800'
              }`}
            >
              {s.payment_status}
            </span>
          </div>
          <div className="mt-1.5 text-xs sm:text-sm text-slate-600 space-y-0.5">
            <div>
              {s.board} · Class {s.class_grade}
              {s.subjects ? ` · Subjects: ${s.subjects}` : ''}
              {s.academic_year ? ` · Academic Year: ${s.academic_year}` : ''}
            </div>
            <div>
              Parent: {s.parent_name} ({s.parent_phone_masked}) · Onboarding: {s.onboarding_status}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          {s.documind_receipt_no && (
            <button
              onClick={() => openAuthorizedPdf(receiptPdfHref, user.token, true, `${s.documind_receipt_no}.pdf`).catch((e) => setError(e.message))}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold"
            >
              <Download className="h-4 w-4" />
              Receipt PDF ({s.documind_receipt_no})
            </button>
          )}
        </div>
      </div>

      {/* Fee Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <div className="text-xs text-slate-500">Total Agreed Fee</div>
          <div className="text-xl font-bold text-slate-900 mt-1">{formatINR(s.agreed_fee)}</div>
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <div className="text-xs text-slate-500">Total Paid</div>
          <div className="text-xl font-bold text-emerald-700 mt-1">{formatINR(s.paid_amount)}</div>
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <div className="text-xs text-slate-500">Pending Balance</div>
          <div className="text-xl font-bold text-amber-700 mt-1">{formatINR(s.balance_fee)}</div>
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <div className="text-xs text-slate-500">Next Payment Due Date</div>
          <div className="text-xl font-bold text-slate-900 mt-1">
            {s.balance_fee <= 0 ? 'Paid in Full' : formatDateIN(s.next_due_date)}
          </div>
        </div>
      </div>

      {/* Pending / Alert Verification Banner */}
      {feeVerification.some((f: any) => f.last_verified_status !== 'verified') && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl p-4 space-y-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            Fee Verification Status
          </div>
          {feeVerification.map((f: any) => (
            <div key={String(f.fee_id)} className="text-xs text-amber-800">
              Fee ID {f.fee_id}: Previously {formatINR(f.previous_fee_paid)} → Current{' '}
              {formatINR(f.last_seen_fee_paid)} · Status:{' '}
              <span className="font-semibold">{f.last_verified_status}</span>
            </div>
          ))}
        </div>
      )}

      {/* Integration Status Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-1.5">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-700">
            <FileText className="h-4 w-4 text-indigo-600" />
            DocuMind Receipt
          </div>
          {s.documind_receipt_no ? (
            <div className="text-xs text-emerald-700 flex items-center gap-1.5">
              <CheckCircle2 className="h-3.5 w-3.5" />
              {s.documind_receipt_no}
            </div>
          ) : (
            <div className="text-xs text-amber-700">Payment recorded — receipt pending verification</div>
          )}
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-1.5">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-700">
            <Contact className="h-4 w-4 text-sky-600" />
            Google Contact Sync
          </div>
          <div className="text-xs text-slate-800 font-medium">
            {contactSync?.contact_display_name || (s.is_historical_student ? 'Not Applicable (Historical)' : 'Contact Pending')}
          </div>
          <div className="text-[11px] text-slate-500">
            Status: {contactSync?.sync_status || (s.is_historical_student ? 'Not Applicable (Historical)' : 'Contact Pending')}
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-1.5">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-700">
            <MessageSquare className="h-4 w-4 text-emerald-600" />
            WhatsApp Group Invite
          </div>
          <div className="text-xs text-slate-800 font-medium">
            {batchGroup ? `${batchGroup.board} Class ${batchGroup.class_grade} (${batchGroup.batch || '26-27'})` : 'No batch group matched'}
          </div>
          <div className="text-[11px] text-slate-500">
            {waOutbox[0] ? `Outbox: ${waOutbox[0].status}` : 'Not queued (held / pending authorization)'}
          </div>
        </div>
      </div>

      {/* Payment History Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100">
          <h3 className="text-sm font-semibold text-slate-900">Installment & Payment History</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold uppercase text-slate-500">
                <th className="px-4 py-2.5">Inst #</th>
                <th className="px-4 py-2.5">Transaction Ref</th>
                <th className="px-4 py-2.5">Amount</th>
                <th className="px-4 py-2.5">Method</th>
                <th className="px-4 py-2.5">Date</th>
                <th className="px-4 py-2.5">Receipt</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs sm:text-sm">
              {payments.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-6 text-center text-xs text-slate-500">
                    No individual transaction rows verified yet.
                  </td>
                </tr>
              ) : (
                payments.map((p: any) => (
                  <tr key={p.id}>
                    <td className="px-4 py-3 font-medium">#{p.installment_no}</td>
                    <td className="px-4 py-3 font-mono text-xs">{p.transaction_ref}</td>
                    <td className="px-4 py-3 font-semibold text-emerald-700">{formatINR(p.amount)}</td>
                    <td className="px-4 py-3">{p.payment_method}</td>
                    <td className="px-4 py-3 text-slate-600">{formatIST(p.payment_date)}</td>
                    <td className="px-4 py-3">
                      {p.documind_receipt_no ? (
                        <a
                          href={
                            p.documind_document_id
                              ? `/api/v1/receipts/documents/${encodeURIComponent(p.documind_document_id)}/pdf`
                              : p.receipt_pdf_url || `/api/v1/receipts/${encodeURIComponent(s.ia_number)}/mock-pdf`
                          }
                          target="_blank"
                          rel="noreferrer"
                          className="text-indigo-600 hover:underline font-medium"
                        >
                          {p.documind_receipt_no}
                        </a>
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
      </div>
    </div>
  );
}
