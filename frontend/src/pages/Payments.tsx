import React, { useState } from 'react';
import { CreditCard, CheckCircle2, Loader2, AlertCircle } from 'lucide-react';
import { apiFetch, formatDateIN, formatINR, formatIST } from '../api';
import { StudentRow } from '../types';

interface Props {
  token: string;
  students: StudentRow[];
  payments: any[];
  preselectedIa?: string | null;
  onRefresh: () => void;
}

export const Payments: React.FC<Props> = ({ token, students, payments, preselectedIa, onRefresh }) => {
  const pendingStudents = students.filter((s) => Number(s.balance_fee) > 0);
  const [ia, setIa] = useState(preselectedIa || pendingStudents[0]?.ia_number || '');
  const [amount, setAmount] = useState(10000);
  const [method, setMethod] = useState('UPI');
  const [txRef, setTxRef] = useState(`INST-${Date.now().toString().slice(-6)}`);
  const [submitting, setSubmitting] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const sel = students.find((s) => s.ia_number === ia);
  const newTotalPaid = sel ? Number(sel.paid_amount) + Number(amount || 0) : 0;
  const newBalance = sel ? Math.max(Number(sel.agreed_fee) - newTotalPaid, 0) : 0;

  const handlePay = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sel) return;
    setSubmitting(true);
    setMsg(null);
    try {
      const res = await apiFetch<{ status_code: number; response: any }>('/demo/trigger-n8n', token, {
        method: 'POST',
        body: JSON.stringify({
          webhook_path: 'installment-payment',
          payload: {
            ia_number: sel.ia_number,
            payment_verified: true,
            amount: Number(amount),
            transaction_ref: txRef,
            payment_method: method,
          },
        }),
      });
      if (res.status_code >= 400 || res.response?.error) {
        throw new Error(res.response?.message || 'Payment could not be recorded.');
      }
      setMsg({
        ok: true,
        text: `Installment of ${formatINR(amount)} recorded for ${sel.student_name} (${sel.ia_number}). Remaining balance: ${formatINR(res.response.student?.balance_fee)}.`,
      });
      setTxRef(`INST-${Date.now().toString().slice(-6)}`);
      onRefresh();
    } catch (err: any) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      {msg && (
        <div className={`p-4 rounded-xl text-sm flex items-center gap-2 ${msg.ok ? 'bg-emerald-50 text-emerald-800 border border-emerald-200' : 'bg-rose-50 text-rose-800 border border-rose-200'}`}>
          {msg.ok ? <CheckCircle2 className="w-5 h-5" /> : <AlertCircle className="w-5 h-5" />}
          <span>{msg.text}</span>
        </div>
      )}

      <form onSubmit={handlePay} className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
        <div className="flex items-center gap-2">
          <CreditCard className="w-5 h-5 text-indigo-600" />
          <h2 className="text-base font-semibold">Record Subsequent Installment</h2>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
          <div className="md:col-span-2">
            <label className="block text-xs font-medium mb-1">Select Student</label>
            <select
              value={ia}
              onChange={(e) => setIa(e.target.value)}
              className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
            >
              {pendingStudents.length === 0 && <option value="">No pending balances</option>}
              {pendingStudents.map((s) => (
                <option key={s.ia_number} value={s.ia_number}>
                  {s.student_name} ({s.ia_number}) — Bal: {formatINR(s.balance_fee)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Payment Amount (INR)</label>
            <input
              type="number"
              required
              min={1}
              value={amount}
              onChange={(e) => setAmount(Number(e.target.value))}
              className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Transaction Reference</label>
            <input
              required
              value={txRef}
              onChange={(e) => setTxRef(e.target.value)}
              className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
            />
          </div>
        </div>

        {sel && (
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 p-4 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 text-xs">
            <div><span className="text-slate-500 block">Total Fee</span><strong>{formatINR(sel.agreed_fee)}</strong></div>
            <div><span className="text-slate-500 block">Previously Paid</span><strong>{formatINR(sel.paid_amount)}</strong></div>
            <div><span className="text-slate-500 block">New Payment</span><strong className="text-indigo-600">{formatINR(amount)}</strong></div>
            <div><span className="text-slate-500 block">Updated Total Paid</span><strong className="text-emerald-600">{formatINR(newTotalPaid)}</strong></div>
            <div><span className="text-slate-500 block">Remaining Balance</span><strong className="text-amber-600">{formatINR(newBalance)}</strong></div>
          </div>
        )}

        <div className="flex justify-between items-center pt-1">
          <span className="text-xs text-slate-500">
            Next Due Date: {sel ? formatDateIN(sel.next_due_date) : '—'} • Does not repeat onboarding
          </span>
          <button
            type="submit"
            disabled={!sel || submitting}
            className="px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium inline-flex items-center gap-2 disabled:opacity-50"
          >
            {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
            Record Installment
          </button>
        </div>
      </form>

      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm">
        <h3 className="font-semibold text-base mb-4">Payment History ({payments.length})</h3>
        {payments.length === 0 ? (
          <p className="text-sm text-slate-500">No payments recorded yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="text-xs uppercase text-slate-500 border-b border-slate-200 dark:border-slate-800">
                <tr>
                  <th className="py-3 pr-4">IA Number</th>
                  <th className="py-3 pr-4">Installment</th>
                  <th className="py-3 pr-4">Amount</th>
                  <th className="py-3 pr-4">Method</th>
                  <th className="py-3 pr-4">Reference</th>
                  <th className="py-3 pr-4">Invoice</th>
                  <th className="py-3">Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {payments.map((p: any, idx: number) => (
                  <tr key={idx}>
                    <td className="py-3 pr-4 font-mono text-indigo-600">{p.ia_number}</td>
                    <td className="py-3 pr-4">#{p.installment_no}</td>
                    <td className="py-3 pr-4 font-semibold text-emerald-600">{formatINR(p.amount)}</td>
                    <td className="py-3 pr-4">{p.payment_method}</td>
                    <td className="py-3 pr-4 font-mono text-xs">{p.transaction_ref}</td>
                    <td className="py-3 pr-4 text-xs">{p.gimbooks_invoice_no || '—'}</td>
                    <td className="py-3 text-xs text-slate-500">{formatIST(p.payment_date)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
