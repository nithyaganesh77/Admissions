import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Contact,
  Download,
  FileText,
  MessageSquare,
  RotateCcw,
  Trash2,
} from 'lucide-react';
import { apiFetch, formatDateIN, formatINR, formatIST, openAuthorizedPdf } from '../api';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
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
  const [consentGranted, setConsentGranted] = useState(true);
  const [consentDate, setConsentDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [consentSource, setConsentSource] = useState('Written Admission Form');
  const [savingConsent, setSavingConsent] = useState(false);
  const [consentMsg, setConsentMsg] = useState<string | null>(null);
  const [archiveModal, setArchiveModal] = useState<'remove' | 'restore' | null>(null);
  const [archiveReason, setArchiveReason] = useState('Removed by administrator');
  const [archiveBusy, setArchiveBusy] = useState(false);
  const formInitializedForIaRef = useRef<string | null>(null);

  const loadStudent = async (silent = false) => {
    if (!silent) setLoading(true);
    if (!silent) setError(null);
    try {
      const res = await apiFetch(`/students/${encodeURIComponent(iaNumber)}`, user.token);
      setData(res);
      if (!silent || formInitializedForIaRef.current !== iaNumber) {
        formInitializedForIaRef.current = iaNumber;
        if (res?.whatsapp_consent_record) {
          setConsentGranted(Boolean(res.whatsapp_consent_record.consent_granted && !res.whatsapp_consent_record.opt_out));
          if (res.whatsapp_consent_record.consent_source) {
            setConsentSource(res.whatsapp_consent_record.consent_source);
          }
          if (res.whatsapp_consent_record.consent_timestamp) {
            setConsentDate(String(res.whatsapp_consent_record.consent_timestamp).slice(0, 10));
          }
        } else {
          setConsentGranted(Boolean(res?.student?.whatsapp_consent));
        }
      }
      setError(null);
    } catch (err: any) {
      if (!silent) {
        setError(err?.message || 'Failed to load student details.');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    formInitializedForIaRef.current = null;
    loadStudent(false);
  }, [iaNumber, user.token]);

  useAutoRefresh(() => loadStudent(true), 15000, Boolean(user?.token && iaNumber));

  const handleSaveConsent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!consentDate || !consentSource.trim()) {
      setConsentMsg('Consent date and source are required.');
      return;
    }
    setSavingConsent(true);
    setConsentMsg(null);
    try {
      await apiFetch(`/students/${encodeURIComponent(iaNumber)}/whatsapp-consent`, user.token, {
        method: 'POST',
        body: JSON.stringify({
          consent_granted: consentGranted,
          consent_date: consentDate,
          consent_source: consentSource.trim(),
        }),
      });
      setConsentMsg('WhatsApp consent recorded.');
      await loadStudent();
    } catch (err: any) {
      setConsentMsg(err?.message || 'Failed to record WhatsApp consent.');
    } finally {
      setSavingConsent(false);
    }
  };

  const handleArchiveAction = async () => {
    if (!archiveModal) return;
    setArchiveBusy(true);
    setError(null);
    try {
      if (archiveModal === 'remove') {
        await apiFetch(`/students/${encodeURIComponent(iaNumber)}/remove`, user.token, {
          method: 'POST',
          body: JSON.stringify({ reason: archiveReason.trim() || 'Removed by administrator' }),
        });
      } else {
        await apiFetch(`/students/${encodeURIComponent(iaNumber)}/restore`, user.token, {
          method: 'POST',
        });
      }
      setArchiveModal(null);
      await loadStudent(false);
    } catch (err: any) {
      setError(err?.message || 'Failed to update student status.');
    } finally {
      setArchiveBusy(false);
    }
  };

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
  const waGroupInvite = data.whatsapp_group_invite;
  const waConsentRec = data.whatsapp_consent_record;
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
          {user.role === 'admin' && !s.is_historical_student && (
            s.is_archived ? (
              <button
                type="button"
                onClick={() => setArchiveModal('restore')}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
              >
                <RotateCcw className="h-4 w-4" />
                Restore Student
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setArchiveReason('Removed by administrator');
                  setArchiveModal('remove');
                }}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-xs font-semibold"
              >
                <Trash2 className="h-4 w-4" />
                Remove Student
              </button>
            )
          )}
        </div>
      </div>

      {s.is_archived && (
        <div className="bg-slate-100 border border-slate-300 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 text-xs text-slate-800">
          <div>
            <span className="font-bold">Archived / Removed Student:</span> Automation, GenieCampus re-import, document
            generation, and WhatsApp sending are paused. Historical payments, receipts, and audit logs remain preserved.
            {s.archive_reason ? ` Reason: ${s.archive_reason}` : ''}
          </div>
          {user.role === 'admin' && (
            <button
              type="button"
              onClick={() => setArchiveModal('restore')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-semibold shrink-0"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Restore Student
            </button>
          )}
        </div>
      )}

      {archiveModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-md w-full p-5 space-y-4">
            <h3 className="text-base font-bold text-slate-900">
              {archiveModal === 'remove' ? 'Confirm Remove Student' : 'Confirm Restore Student'}
            </h3>
            <p className="text-xs sm:text-sm text-slate-600">
              {archiveModal === 'remove'
                ? `Remove ${s.student_name} (${s.ia_number}) from the active dashboard? Future automation and polling re-imports will stop while preserving payments, PDFs, existing Google Contacts, and audit trails.`
                : `Restore ${s.student_name} (${s.ia_number}) to the active dashboard?`}
            </p>
            {archiveModal === 'remove' && (
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Removal Reason</label>
                <input
                  type="text"
                  value={archiveReason}
                  onChange={(e) => setArchiveReason(e.target.value)}
                  className="w-full px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg"
                />
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={archiveBusy}
                onClick={() => setArchiveModal(null)}
                className="px-3.5 py-2 rounded-lg border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={archiveBusy}
                onClick={handleArchiveAction}
                className={`px-3.5 py-2 rounded-lg text-xs font-semibold text-white disabled:opacity-50 ${
                  archiveModal === 'remove'
                    ? 'bg-rose-600 hover:bg-rose-700'
                    : 'bg-emerald-600 hover:bg-emerald-700'
                }`}
              >
                {archiveBusy ? 'Processing...' : archiveModal === 'remove' ? 'Confirm Remove' : 'Confirm Restore'}
              </button>
            </div>
          </div>
        </div>
      )}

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

        <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-700">
              <MessageSquare className="h-4 w-4 text-emerald-600" />
              WhatsApp Consent & Delivery
            </div>
            <span
              className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                waConsentRec?.opt_out
                  ? 'bg-rose-50 text-rose-700'
                  : s.whatsapp_consent || waConsentRec?.consent_granted
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-amber-50 text-amber-800'
              }`}
            >
              {waConsentRec?.opt_out
                ? 'Opted Out'
                : s.whatsapp_consent || waConsentRec?.consent_granted
                ? 'Consent Granted'
                : 'Consent Not Granted'}
            </span>
          </div>
          <div className="text-xs text-slate-800 font-medium">
            {batchGroup ? `Group: ${batchGroup.board} Class ${batchGroup.class_grade} (${batchGroup.batch || s.academic_year || '26-27'})` : `No active batch group matched (${s.board} Class ${s.class_grade}${s.academic_year ? ` · ${s.academic_year}` : ''})`}
          </div>
          <div className="text-[11px] text-slate-500 space-y-0.5">
            <div>
              {waOutbox[0]
                ? `Payment PDF (${waOutbox[0].template_name}): ${waOutbox[0].status}`
                : 'Payment PDF: Not queued yet'}
            </div>
            {waGroupInvite && (
              <div>
                Group Invite: {waGroupInvite.status}
                {waGroupInvite.reason ? ` (${waGroupInvite.reason})` : ''}
              </div>
            )}
          </div>
          {waConsentRec && (
            <div className="text-[11px] text-slate-500">
              Source: {waConsentRec.consent_source || 'N/A'}
              {waConsentRec.consent_timestamp ? ` · ${formatDateIN(waConsentRec.consent_timestamp)}` : ''}
            </div>
          )}
          {user.role === 'admin' && !s.is_historical_student && !s.is_archived && (
            <form onSubmit={handleSaveConsent} className="pt-2 mt-2 border-t border-slate-100 space-y-2">
              <div className="text-[11px] font-semibold text-slate-700">
                Permission Exception / Opt-Out Control (Admin)
              </div>
              <div className="grid grid-cols-2 gap-2">
                <select
                  value={consentGranted ? 'granted' : 'revoked'}
                  onChange={(e) => setConsentGranted(e.target.value === 'granted')}
                  aria-label="WhatsApp permission exception"
                  className="px-2 py-1.5 text-xs border border-slate-300 rounded-lg bg-white"
                >
                  <option value="revoked">Declined / Withdraw Permission (Opt-Out)</option>
                  <option value="granted">Documented Permission Eligible (Override)</option>
                </select>
                <input
                  type="date"
                  required
                  value={consentDate}
                  onChange={(e) => setConsentDate(e.target.value)}
                  aria-label="Exception date"
                  className="px-2 py-1.5 text-xs border border-slate-300 rounded-lg bg-white"
                />
              </div>
              <div className="flex gap-2">
                <input
                  type="text"
                  required
                  value={consentSource}
                  onChange={(e) => setConsentSource(e.target.value)}
                  placeholder="Exception / admission record reason"
                  aria-label="Exception reason"
                  className="flex-1 min-w-0 px-2 py-1.5 text-xs border border-slate-300 rounded-lg bg-white"
                />
                <button
                  type="submit"
                  disabled={savingConsent}
                  className={`px-3 py-1.5 rounded-lg text-white text-xs font-semibold shrink-0 ${
                    consentGranted ? 'bg-indigo-600 hover:bg-indigo-700' : 'bg-rose-600 hover:bg-rose-700'
                  }`}
                >
                  {savingConsent ? 'Saving...' : consentGranted ? 'Apply Exception' : 'Mark Opted Out'}
                </button>
              </div>
              {consentMsg && <div className="text-[11px] text-indigo-700">{consentMsg}</div>}
            </form>
          )}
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
