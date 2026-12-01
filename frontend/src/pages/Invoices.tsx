import React, { useEffect, useState } from 'react';
import { FileText, Search, CheckCircle2, AlertTriangle, ExternalLink } from 'lucide-react';
import { apiFetch, formatINR, formatIST } from '../api';

interface Props {
  token: string;
}

export const Invoices: React.FC<Props> = ({ token }) => {
  const [invoices, setInvoices] = useState<any[]>([]);
  const [queue, setQueue] = useState<any[]>([]);
  const [search, setSearch] = useState('');
  const [preview, setPreview] = useState<any>(null);
  const [invNo, setInvNo] = useState('');
  const [pdfUrl, setPdfUrl] = useState('');
  const [banner, setBanner] = useState<string | null>(null);

  const [documindMode, setDocumindMode] = useState('mock');

  const load = async () => {
    const res = await apiFetch<{ invoices: any[]; billing_queue: any[]; documind_mode?: string }>('/invoices', token);
    setInvoices(res.invoices);
    setQueue(res.billing_queue);
    if (res.documind_mode) setDocumindMode(res.documind_mode);
  };

  useEffect(() => {
    load().catch(() => {});
  }, [token]);

  const completeQueueItem = async (id: string, iaNumber: string) => {
    if (!invNo || !pdfUrl) return;
    await apiFetch(`/billing-queue/${id}/complete`, token, {
      method: 'POST',
      body: JSON.stringify({ invoice_number: invNo, invoice_pdf_url: pdfUrl, operator_notes: 'Completed from Invoices console' }),
    });
    await apiFetch('/demo/trigger-n8n', token, {
      method: 'POST',
      body: JSON.stringify({
        webhook_path: 'billing-queue-complete',
        payload: { ia_number: iaNumber, invoice_number: invNo, invoice_pdf_url: pdfUrl },
      }),
    });
    setBanner(`Invoice ${invNo} saved for ${iaNumber} and WhatsApp delivery resumed.`);
    setInvNo('');
    setPdfUrl('');
    await load();
  };

  const pendingQueue = queue.filter((q) => q.status === 'Pending');
  const filtered = invoices.filter((i) => {
    const q = search.toLowerCase();
    return !q || i.ia_number.toLowerCase().includes(q) || i.student_name.toLowerCase().includes(q) || (i.gimbooks_invoice_no || '').toLowerCase().includes(q);
  });

  return (
    <div className="space-y-6">
      {banner && <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">{banner}</div>}

      {pendingQueue.length > 0 && (
        <div className="bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 rounded-2xl p-6 space-y-4">
          <div className="flex items-center gap-2 text-amber-900 dark:text-amber-200">
            <AlertTriangle className="w-5 h-5" />
            <h3 className="font-semibold text-base">An invoice needs to be generated manually ({pendingQueue.length})</h3>
          </div>
          {pendingQueue.map((q) => (
            <div key={q.id} className="bg-white dark:bg-slate-900 p-4 rounded-xl border border-amber-200 dark:border-amber-900 flex flex-wrap gap-3 items-end justify-between">
              <div className="text-sm">
                <div className="font-semibold">{q.customer_name} • {q.ia_number}</div>
                <div className="text-xs text-slate-500">Paid: {formatINR(q.amount_paid)} • Balance: {formatINR(q.balance_fee)}</div>
              </div>
              <div className="flex flex-wrap gap-2">
                <input
                  placeholder="DocuMind AI Receipt Number"
                  value={invNo}
                  onChange={(e) => setInvNo(e.target.value)}
                  className="px-3 py-1.5 rounded-lg border text-xs"
                />
                <input
                  placeholder="Verified PDF URL (https://...)"
                  value={pdfUrl}
                  onChange={(e) => setPdfUrl(e.target.value)}
                  className="px-3 py-1.5 rounded-lg border text-xs w-56"
                />
                <button
                  onClick={() => completeQueueItem(q.id, q.ia_number)}
                  className="px-3.5 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-medium"
                >
                  Save & Resume
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold flex items-center gap-2">
            <FileText className="w-5 h-5 text-indigo-600" /> DocuMind AI Receipts & Billing ({filtered.length})
            {documindMode === 'remote_test' && (
              <span className="ml-2 px-2.5 py-0.5 rounded-full text-xs font-medium bg-emerald-100 text-emerald-700">
                Connected to DocuMind AI — Test Billing Mode
              </span>
            )}
          </h2>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search student or invoice..."
              className="pl-9 pr-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-500 border-b border-slate-200 dark:border-slate-800">
              <tr>
                <th className="py-3 pr-4">Invoice No</th>
                <th className="py-3 pr-4">IA Number</th>
                <th className="py-3 pr-4">Student</th>
                <th className="py-3 pr-4">Paid</th>
                <th className="py-3 pr-4">Balance</th>
                <th className="py-3 pr-4">Status</th>
                <th className="py-3 text-right">Preview</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {filtered.map((inv) => (
                <tr key={inv.ia_number}>
                  <td className="py-3 pr-4 font-mono text-xs">{inv.gimbooks_invoice_no || 'Pending'}</td>
                  <td className="py-3 pr-4 font-mono text-indigo-600">{inv.ia_number}</td>
                  <td className="py-3 pr-4">{inv.student_name}</td>
                  <td className="py-3 pr-4 text-emerald-600 font-medium">{formatINR(inv.paid_amount)}</td>
                  <td className="py-3 pr-4 text-amber-600">{formatINR(inv.balance_fee)}</td>
                  <td className="py-3 pr-4">
                    <span className={`px-2.5 py-0.5 rounded-full text-xs ${inv.documind_receipt_no || inv.gimbooks_invoice_no ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>
                      {inv.documind_receipt_no || inv.gimbooks_invoice_no ? (documindMode === 'remote_test' ? 'DocuMind Test Ledger' : 'Simulated / Ready') : 'Pending'}
                    </span>
                  </td>
                  <td className="py-3 text-right">
                    <button
                      onClick={() => setPreview(inv)}
                      className="px-3 py-1.5 rounded-lg bg-slate-100 dark:bg-slate-800 text-xs font-medium hover:bg-indigo-50"
                    >
                      {inv.gimbooks_invoice_no ? 'Preview' : 'View Status'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {preview && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 rounded-2xl max-w-md w-full p-6 space-y-4 shadow-xl border border-slate-200 dark:border-slate-800">
            <div className="flex justify-between items-start">
              <div>
                <div className="text-xs uppercase text-emerald-700 font-semibold">
                  {documindMode === 'remote_test' ? 'Connected to DocuMind AI — Test Billing Mode' : 'DocuMind AI Receipt Preview (Mock)'}
                </div>
                <h3 className="text-lg font-bold mt-1">{preview.documind_receipt_no || preview.gimbooks_invoice_no || 'Pending Receipt'}</h3>
              </div>
              <CheckCircle2 className="w-6 h-6 text-emerald-600" />
            </div>
            <div className="text-sm space-y-1.5 border-y border-slate-200 dark:border-slate-800 py-3">
              <div className="flex justify-between"><span className="text-slate-500">Student:</span><strong>{preview.student_name}</strong></div>
              <div className="flex justify-between"><span className="text-slate-500">Parent:</span><strong>{preview.parent_name}</strong></div>
              <div className="flex justify-between"><span className="text-slate-500">IA Reference:</span><strong>{preview.ia_number}</strong></div>
              <div className="flex justify-between"><span className="text-slate-500">Agreed Fee:</span><strong>{formatINR(preview.agreed_fee)}</strong></div>
              <div className="flex justify-between"><span className="text-slate-500">Amount Paid:</span><strong className="text-emerald-600">{formatINR(preview.paid_amount)}</strong></div>
              <div className="flex justify-between"><span className="text-slate-500">Balance Due:</span><strong className="text-amber-600">{formatINR(preview.balance_fee)}</strong></div>
              <div className="flex justify-between"><span className="text-slate-500">Updated:</span><span>{formatIST(preview.updated_at)}</span></div>
            </div>
            <div className="flex justify-between items-center">
              {preview.documind_receipt_no || preview.gimbooks_invoice_no ? (
                <a
                  href={preview.receipt_pdf_url || `/api/v1/receipts/${encodeURIComponent(preview.ia_number)}/mock-pdf`}
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs text-indigo-600 inline-flex items-center gap-1 underline font-medium"
                >
                  Download DocuMind PDF <ExternalLink className="w-3 h-3" />
                </a>
              ) : (
                <span className="text-xs text-amber-700">
                  Awaiting manual invoice entry in Billing Queue above.
                </span>
              )}
              <button onClick={() => setPreview(null)} className="px-4 py-2 rounded-xl bg-slate-900 text-white text-xs font-medium">
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
