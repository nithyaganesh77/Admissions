import React, { useEffect, useState } from 'react';
import {
  CheckCircle2, ArrowRight, ArrowLeft, Loader2, Printer, User, FileText, MessageCircle, CreditCard
} from 'lucide-react';
import { apiFetch, formatDateIN, formatINR } from '../api';
import { AutomationTracker } from '../components/AutomationTracker';
import { EnquiryItem, NavSection } from '../types';

interface Props {
  token: string;
  preselectedEnquiry?: EnquiryItem | null;
  onNavigate: (s: NavSection) => void;
  onOpenStudent: (ia: string) => void;
}

const STEPS = [
  '1. Select Student',
  '2. Course Details',
  '3. Fee Structure',
  '4. Payment',
  '5. Review',
  '6. Confirm & Track',
];

export const AdmissionsWizard: React.FC<Props> = ({ token, preselectedEnquiry, onNavigate, onOpenStudent }) => {
  const [step, setStep] = useState(preselectedEnquiry ? 1 : 0);
  const [enquiries, setEnquiries] = useState<EnquiryItem[]>([]);
  const [selected, setSelected] = useState<EnquiryItem | null>(preselectedEnquiry || null);
  const [gcReadOnlyConnected, setGcReadOnlyConnected] = useState(false);

  useEffect(() => {
    apiFetch<{ mode?: string }>('/integrations/geniecampus/status', token)
      .then((res) => setGcReadOnlyConnected(res.mode === 'remote_readonly'))
      .catch(() => {});
  }, [token]);

  const [course, setCourse] = useState({
    class_grade: preselectedEnquiry?.class_grade || '10',
    board: preselectedEnquiry?.board || 'CBSE',
    subjects: preselectedEnquiry?.subjects?.join(', ') || 'Mathematics, Science',
    academic_year: '2026-2027',
  });

  const [fees, setFees] = useState({
    gross_fee: 30000,
    discount_amount: 0,
    total_terms: 3,
    next_due_date: '2026-12-15',
  });

  const [payment, setPayment] = useState({
    paid_amount: 10000,
    payment_method: 'UPI',
    transaction_ref: `TXN-${Date.now().toString().slice(-6)}`,
    payment_date: new Date().toISOString().slice(0, 10),
  });

  const [confirmedCheck, setConfirmedCheck] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<any>(null);

  const agreedFee = Math.max(fees.gross_fee - fees.discount_amount, 0);
  const balanceFee = Math.max(agreedFee - payment.paid_amount, 0);

  useEffect(() => {
    apiFetch<{ enquiries: EnquiryItem[] }>('/enquiries', token)
      .then((res) => setEnquiries(res.enquiries.filter((e) => e.followup_status !== 'Closed')))
      .catch(() => {});
  }, [token]);

  const chooseEnquiry = (eq: EnquiryItem) => {
    setSelected(eq);
    setCourse({
      class_grade: eq.class_grade,
      board: eq.board,
      subjects: eq.subjects?.length ? eq.subjects.join(', ') : 'Mathematics, Science',
      academic_year: '2026-2027',
    });
    setStep(1);
  };

  const handleConfirmAdmission = async () => {
    if (!selected) return;
    setSubmitting(true);
    setError(null);
    try {
      const payload = {
        enquiry_id: selected.id,
        admission_status: 'Converted',
        payment_verified: true,
        student_name: selected.student_name,
        parent_name: selected.parent_name,
        parent_phone: selected.parent_phone,
        student_phone: selected.student_phone,
        class_grade: course.class_grade,
        board: course.board,
        subjects: course.subjects.split(',').map((s) => s.trim()).filter(Boolean),
        whatsapp_consent: selected.whatsapp_consent,
        gross_fee: Number(fees.gross_fee),
        discount_amount: Number(fees.discount_amount),
        agreed_fee: agreedFee,
        paid_amount: Number(payment.paid_amount),
        total_terms: Number(fees.total_terms),
        next_due_date: balanceFee > 0 ? fees.next_due_date : null,
        transaction_ref: payment.transaction_ref,
        payment_method: payment.payment_method,
      };

      const res = await apiFetch<{ status_code: number; response: any }>('/demo/trigger-n8n', token, {
        method: 'POST',
        body: JSON.stringify({ webhook_path: 'admission-confirmed', payload }),
      });

      if (res.status_code >= 400 || res.response?.error) {
        throw new Error(res.response?.message || 'Unable to confirm admission. Please verify payment details.');
      }
      setResult(res.response);
      setStep(5);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Stepper */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm overflow-x-auto">
        <div className="flex items-center justify-between min-w-[600px] gap-2">
          {STEPS.map((label, idx) => (
            <div
              key={label}
              className={`flex-1 text-center py-2 px-3 rounded-xl text-xs font-medium ${
                idx === step
                  ? 'bg-indigo-600 text-white'
                  : idx < step
                  ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300'
                  : 'bg-slate-100 text-slate-500 dark:bg-slate-800'
              }`}
            >
              {label}
            </div>
          ))}
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm">{error}</div>
      )}

      {/* Step 1: Select Student */}
      {step === 0 && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
          <h2 className="text-base font-semibold">Step 1: Select Student Enquiry</h2>
          {enquiries.length === 0 ? (
            <div className="text-sm text-slate-500 py-6">
              No enquiries found. Please register an enquiry first.
              <button onClick={() => onNavigate('enquiries')} className="ml-2 text-indigo-600 font-medium underline">
                Go to Enquiries
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {enquiries.map((eq) => (
                <button
                  key={eq.id}
                  onClick={() => chooseEnquiry(eq)}
                  className="text-left p-4 rounded-xl border border-slate-200 dark:border-slate-700 hover:border-indigo-500 hover:bg-indigo-50/40 dark:hover:bg-indigo-950/30 transition"
                >
                  <div className="font-semibold text-sm">{eq.student_name}</div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    Parent: {eq.parent_name} • Class {eq.class_grade} {eq.board}
                  </div>
                  <div className="text-xs text-indigo-600 mt-1">Status: {eq.followup_status}</div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Step 2: Course Details */}
      {step === 1 && selected && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
          <h2 className="text-base font-semibold">Step 2: Confirm Course & Batch Details</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium mb-1">Class / Grade</label>
              <select
                value={course.class_grade}
                onChange={(e) => setCourse({ ...course, class_grade: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              >
                {['9', '10', '11', '12'].map((c) => <option key={c} value={c}>Class {c}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Education Board</label>
              <select
                value={course.board}
                onChange={(e) => setCourse({ ...course, board: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              >
                <option value="CBSE">CBSE</option>
                <option value="ISC">ISC</option>
                <option value="TN_State">TN State Board</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Subjects</label>
              <input
                value={course.subjects}
                onChange={(e) => setCourse({ ...course, subjects: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Academic Year</label>
              <input
                value={course.academic_year}
                onChange={(e) => setCourse({ ...course, academic_year: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
          </div>
          <div className="flex justify-between pt-2">
            <button onClick={() => setStep(0)} className="px-4 py-2 rounded-xl border text-sm inline-flex items-center gap-1.5">
              <ArrowLeft className="w-4 h-4" /> Back
            </button>
            <button onClick={() => setStep(2)} className="px-5 py-2 rounded-xl bg-indigo-600 text-white text-sm font-medium inline-flex items-center gap-1.5">
              Next: Fee Structure <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {/* Step 3: Fee Structure */}
      {step === 2 && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
          <h2 className="text-base font-semibold">Step 3: Fee Structure & Installments</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium mb-1">Total Course Fee (INR)</label>
              <input
                type="number"
                value={fees.gross_fee}
                onChange={(e) => setFees({ ...fees, gross_fee: Number(e.target.value) })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Discount (INR)</label>
              <input
                type="number"
                value={fees.discount_amount}
                onChange={(e) => setFees({ ...fees, discount_amount: Number(e.target.value) })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Number of Installments</label>
              <select
                value={fees.total_terms}
                onChange={(e) => setFees({ ...fees, total_terms: Number(e.target.value) })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              >
                {[1, 2, 3, 4, 6].map((n) => <option key={n} value={n}>{n} Installment{n > 1 ? 's' : ''}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Next Due Date</label>
              <input
                type="date"
                value={fees.next_due_date}
                onChange={(e) => setFees({ ...fees, next_due_date: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
          </div>
          <div className="p-4 rounded-xl bg-indigo-50 dark:bg-indigo-950/40 text-sm font-medium text-indigo-800 dark:text-indigo-200">
            Net Agreed Fee: {formatINR(agreedFee)}
          </div>
          <div className="flex justify-between pt-2">
            <button onClick={() => setStep(1)} className="px-4 py-2 rounded-xl border text-sm inline-flex items-center gap-1.5">
              <ArrowLeft className="w-4 h-4" /> Back
            </button>
            <button onClick={() => setStep(3)} className="px-5 py-2 rounded-xl bg-indigo-600 text-white text-sm font-medium inline-flex items-center gap-1.5">
              Next: First Payment <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {/* Step 4: Payment */}
      {step === 3 && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
          <h2 className="text-base font-semibold">Step 4: First Installment Payment</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium mb-1">Amount Received (INR)</label>
              <input
                type="number"
                value={payment.paid_amount}
                onChange={(e) => setPayment({ ...payment, paid_amount: Number(e.target.value) })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Payment Method</label>
              <select
                value={payment.payment_method}
                onChange={(e) => setPayment({ ...payment, payment_method: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              >
                <option value="UPI">UPI</option>
                <option value="Bank Transfer">Bank Transfer / NEFT</option>
                <option value="Card">Card</option>
                <option value="Cash">Cash</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Transaction Reference</label>
              <input
                value={payment.transaction_ref}
                onChange={(e) => setPayment({ ...payment, transaction_ref: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Payment Date</label>
              <input
                type="date"
                value={payment.payment_date}
                onChange={(e) => setPayment({ ...payment, payment_date: e.target.value })}
                className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
            </div>
          </div>
          <div className="p-4 rounded-xl bg-slate-100 dark:bg-slate-800 text-sm flex justify-between">
            <span>Remaining Balance After This Payment:</span>
            <strong className="text-indigo-700 dark:text-indigo-300">{formatINR(balanceFee)}</strong>
          </div>
          <div className="flex justify-between pt-2">
            <button onClick={() => setStep(2)} className="px-4 py-2 rounded-xl border text-sm inline-flex items-center gap-1.5">
              <ArrowLeft className="w-4 h-4" /> Back
            </button>
            <button onClick={() => setStep(4)} className="px-5 py-2 rounded-xl bg-indigo-600 text-white text-sm font-medium inline-flex items-center gap-1.5">
              Next: Review Summary <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {/* Step 5: Review */}
      {step === 4 && selected && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-5">
          <h2 className="text-base font-semibold">Step 5: Review & Confirm Admission</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm bg-slate-50 dark:bg-slate-950 p-4 rounded-xl border border-slate-200 dark:border-slate-800">
            <div><span className="text-slate-500">Student:</span> <strong>{selected.student_name}</strong></div>
            <div><span className="text-slate-500">Parent:</span> <strong>{selected.parent_name}</strong></div>
            <div><span className="text-slate-500">Batch:</span> <strong>Class {course.class_grade} {course.board}</strong></div>
            <div><span className="text-slate-500">Agreed Fee:</span> <strong>{formatINR(agreedFee)}</strong></div>
            <div><span className="text-slate-500">First Payment:</span> <strong className="text-emerald-600">{formatINR(payment.paid_amount)}</strong></div>
            <div><span className="text-slate-500">Remaining Balance:</span> <strong className="text-amber-600">{formatINR(balanceFee)}</strong></div>
          </div>

          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input
              type="checkbox"
              checked={confirmedCheck}
              onChange={(e) => setConfirmedCheck(e.target.checked)}
              className="rounded border-slate-300 text-indigo-600"
            />
            I confirm that the payment of {formatINR(payment.paid_amount)} has been verified.
          </label>

          {gcReadOnlyConnected && (
            <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs">
              <strong>Managed in GenieCampus:</strong> GenieCampus is connected in read-only mode. New admissions, IA numbers, and payment confirmations must be recorded inside the GenieCampus application.
            </div>
          )}

          <div className="flex justify-between pt-2">
            <button onClick={() => setStep(3)} className="px-4 py-2 rounded-xl border text-sm inline-flex items-center gap-1.5">
              <ArrowLeft className="w-4 h-4" /> Back
            </button>
            <button
              disabled={!confirmedCheck || submitting || gcReadOnlyConnected}
              onClick={handleConfirmAdmission}
              className="px-6 py-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold inline-flex items-center gap-2 disabled:opacity-50"
            >
              {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
              Confirm Admission
            </button>
          </div>
        </div>
      )}

      {/* Step 6: Live Tracker + Admission Success Page */}
      {step === 5 && result?.student && (
        <div className="space-y-6">
          <div className="bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 rounded-2xl p-6 shadow-sm">
            <div className="flex items-center gap-3 mb-4">
              <CheckCircle2 className="w-7 h-7 text-emerald-600" />
              <div>
                <h2 className="text-xl font-bold text-emerald-900 dark:text-emerald-200">Admission Confirmed!</h2>
                <p className="text-xs text-emerald-700 dark:text-emerald-300">
                  All downstream admission, invoicing, and onboarding steps are tracked below.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm bg-white dark:bg-slate-900 p-4 rounded-xl border border-emerald-100 dark:border-emerald-900">
              <div><div className="text-xs text-slate-500">Student</div><div className="font-semibold">{result.student.student_name}</div></div>
              <div><div className="text-xs text-slate-500">Admission ID</div><div className="font-semibold text-indigo-600">{result.student.ia_number}</div></div>
              <div><div className="text-xs text-slate-500">Class</div><div className="font-semibold">{result.student.class_grade} {result.student.board}</div></div>
              <div><div className="text-xs text-slate-500">Receipt Number (DocuMind AI)</div><div className="font-semibold">{result.invoice?.receipt_number || result.invoice?.invoice_number || 'Queued'}</div></div>
              <div><div className="text-xs text-slate-500">Total Fee</div><div className="font-semibold">{formatINR(result.student.agreed_fee)}</div></div>
              <div><div className="text-xs text-slate-500">Paid Amount</div><div className="font-semibold text-emerald-600">{formatINR(result.student.paid_amount)}</div></div>
              <div><div className="text-xs text-slate-500">Remaining Balance</div><div className="font-semibold text-amber-600">{formatINR(result.student.balance_fee)}</div></div>
              <div><div className="text-xs text-slate-500">Next Due Date</div><div className="font-semibold">{formatDateIN(result.student.next_due_date)}</div></div>
            </div>

            <div className="flex flex-wrap gap-2.5 mt-5">
              <button onClick={() => onOpenStudent(result.student.ia_number)} className="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-medium inline-flex items-center gap-1.5">
                <User className="w-3.5 h-3.5" /> View Student Profile
              </button>
              <button onClick={() => onNavigate('invoices')} className="px-4 py-2 rounded-xl bg-white dark:bg-slate-900 border text-xs font-medium inline-flex items-center gap-1.5">
                <FileText className="w-3.5 h-3.5" /> View Invoice
              </button>
              <button onClick={() => onNavigate('payments')} className="px-4 py-2 rounded-xl bg-white dark:bg-slate-900 border text-xs font-medium inline-flex items-center gap-1.5">
                <CreditCard className="w-3.5 h-3.5" /> View Payment History
              </button>
              <button onClick={() => onNavigate('whatsapp')} className="px-4 py-2 rounded-xl bg-white dark:bg-slate-900 border text-xs font-medium inline-flex items-center gap-1.5">
                <MessageCircle className="w-3.5 h-3.5" /> View WhatsApp Messages
              </button>
              <button onClick={() => window.print()} className="px-4 py-2 rounded-xl bg-white dark:bg-slate-900 border text-xs font-medium inline-flex items-center gap-1.5">
                <Printer className="w-3.5 h-3.5" /> Print Admission Summary
              </button>
              <button onClick={() => onNavigate('overview')} className="px-4 py-2 rounded-xl bg-slate-900 text-white text-xs font-medium">
                Return to Dashboard
              </button>
            </div>
          </div>

          <AutomationTracker iaNumber={result.student.ia_number} token={token} />
        </div>
      )}
    </div>
  );
};
