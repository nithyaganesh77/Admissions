import React, { useEffect, useState } from 'react';
import { CalendarClock, Download, Bell, CheckCircle2, RefreshCw, ShieldAlert } from 'lucide-react';
import { apiFetch, formatINR, formatIST } from '../api';
import { StudentRow, UserRole } from '../types';

export const FollowUpsPage: React.FC<{ token: string }> = ({ token }) => {
  const [followups, setFollowups] = useState<any[]>([]);
  const [banner, setBanner] = useState<string | null>(null);

  const load = () => {
    apiFetch<{ followups: any[] }>('/enquiries/followups', token)
      .then((r) => setFollowups(r.followups))
      .catch(() => {});
  };
  useEffect(() => { load(); }, [token]);

  const runReminderCheck = async () => {
    const res = await apiFetch<any>('/demo/trigger-n8n', token, {
      method: 'POST',
      body: JSON.stringify({ webhook_path: 'followup-run', payload: {} }),
    });
    setBanner(`Follow-up check completed (${res.response?.processed ?? 0} pending follow-ups processed).`);
    load();
  };

  return (
    <div className="space-y-4">
      {banner && <div className="p-4 rounded-xl bg-emerald-50 text-emerald-800 text-sm">{banner}</div>}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm">
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-base font-semibold flex items-center gap-2">
            <CalendarClock className="w-5 h-5 text-indigo-600" /> Pending & Overdue Follow-ups ({followups.length})
          </h2>
          <button onClick={runReminderCheck} className="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-medium">
            Run Daily Follow-up Check
          </button>
        </div>
        {followups.length === 0 ? (
          <p className="text-sm text-slate-500 py-6 text-center">No overdue follow-ups right now.</p>
        ) : (
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {followups.map((f) => (
              <div key={f.id} className="py-3 flex justify-between items-center text-sm">
                <div>
                  <div className="font-medium">{f.student_name} (Class {f.class_grade} {f.board})</div>
                  <div className="text-xs text-slate-500">Parent: {f.parent_name} • Counselor: {f.assigned_counselor}</div>
                </div>
                <span className={`px-2.5 py-1 rounded-full text-xs ${f.is_overdue ? 'bg-rose-100 text-rose-700' : 'bg-amber-100 text-amber-700'}`}>
                  {f.is_overdue ? 'Overdue' : f.followup_status}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};

export const ReportsPage: React.FC<{ students: StudentRow[] }> = ({ students }) => {
  const downloadCsv = () => {
    const headers = ['IA_Number', 'Admission_Date', 'Student_Name', 'Parent_Name', 'Class', 'Board', 'Agreed_Fee', 'Paid_Amount', 'Balance_Fee', 'Payment_Status', 'Invoice_No'];
    const rows = students.map((s) => [
      s.ia_number, s.admission_date, s.student_name, s.parent_name, s.class_grade, s.board,
      s.agreed_fee, s.paid_amount, s.balance_fee, s.payment_status, s.gimbooks_invoice_no || '',
    ]);
    const csv = [headers, ...rows].map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'intellekt_academy_financial_report.csv';
    a.click();
  };

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
      <div className="flex justify-between items-center">
        <div>
          <h2 className="text-base font-semibold">Financial & Admission Reports</h2>
          <p className="text-xs text-slate-500">Export verified PostgreSQL admission and fee ledger data</p>
        </div>
        <button onClick={downloadCsv} className="px-4 py-2 rounded-xl bg-indigo-600 text-white text-sm font-medium inline-flex items-center gap-2">
          <Download className="w-4 h-4" /> Export CSV Report
        </button>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
        <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-950">
          <div className="text-xs text-slate-500">Total Students</div>
          <div className="text-xl font-bold mt-1">{students.length}</div>
        </div>
        <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-950">
          <div className="text-xs text-slate-500">Total Collected</div>
          <div className="text-xl font-bold text-emerald-600 mt-1">
            {formatINR(students.reduce((a, b) => a + Number(b.paid_amount), 0))}
          </div>
        </div>
        <div className="p-4 rounded-xl bg-slate-50 dark:bg-slate-950">
          <div className="text-xs text-slate-500">Total Outstanding</div>
          <div className="text-xl font-bold text-amber-600 mt-1">
            {formatINR(students.reduce((a, b) => a + Number(b.balance_fee), 0))}
          </div>
        </div>
      </div>
    </div>
  );
};

export const NotificationsPage: React.FC<{ data: any }> = ({ data }) => {
  const m = data?.metrics || {};
  const alerts: { title: string; detail: string; level: string }[] = [];
  if (m.overdue_payments > 0) alerts.push({ title: `${m.overdue_payments} Overdue Fee Payments`, detail: 'Students have passed their scheduled installment due date.', level: 'high' });
  if (m.pending_invoices > 0) alerts.push({ title: `${m.pending_invoices} Pending Manual Invoices`, detail: 'Open the Invoices tab to enter invoice numbers from GimBooks.', level: 'medium' });
  if (m.pending_followups > 0) alerts.push({ title: `${m.pending_followups} Pending Enquiry Follow-ups`, detail: 'Counselors should follow up with prospective parents.', level: 'info' });
  if (m.failed_workflows > 0) alerts.push({ title: `${m.failed_workflows} Operations Need Attention`, detail: 'An administrator can review and retry these in Settings.', level: 'high' });

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
      <h2 className="text-base font-semibold flex items-center gap-2">
        <Bell className="w-5 h-5 text-indigo-600" /> Notifications Requiring Attention
      </h2>
      {alerts.length === 0 ? (
        <div className="py-8 text-center text-sm text-slate-500 flex flex-col items-center gap-2">
          <CheckCircle2 className="w-8 h-8 text-emerald-500" />
          Everything is up to date! No pending alerts.
        </div>
      ) : (
        <div className="space-y-3">
          {alerts.map((a, i) => (
            <div key={i} className={`p-4 rounded-xl border text-sm ${a.level === 'high' ? 'bg-rose-50 border-rose-200 text-rose-900' : 'bg-amber-50 border-amber-200 text-amber-900'}`}>
              <div className="font-semibold">{a.title}</div>
              <div className="text-xs mt-0.5">{a.detail}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export const SettingsPage: React.FC<{ token: string; role: UserRole; logs: any[]; onRefresh: () => void }> = ({ token, role, logs, onRefresh }) => {
  const [integrations, setIntegrations] = useState<any[]>([]);
  const [gcStatus, setGcStatus] = useState<any | null>(null);
  const [testResult, setTestResult] = useState<string | null>(null);

  useEffect(() => {
    if (role !== 'admin') return;
    apiFetch<{ integrations: any[] }>('/integrations/status', token)
      .then((r) => setIntegrations(r.integrations))
      .catch(() => {});
    apiFetch<any>('/integrations/geniecampus/status', token)
      .then((r) => setGcStatus(r))
      .catch(() => {});
  }, [token, role]);

  if (role !== 'admin') {
    return (
      <div className="p-6 rounded-2xl bg-rose-50 text-rose-800 text-sm flex items-center gap-2">
        <ShieldAlert className="w-5 h-5" /> Administrator access is required to view integration settings.
      </div>
    );
  }

  const runTest = async (key: string) => {
    const res = await apiFetch<{ ok: boolean; detail?: string; title?: string; status?: string }>(`/integrations/${key}/test`, token, { method: 'POST' });
    setTestResult(res.detail || `${res.status || 'OK'}${res.title ? ` (${res.title})` : ''}`);
  };

  const setupSheets = async () => {
    const res = await apiFetch<{ status: string; tabs: string[] }>('/integrations/google_sheets/setup', token, { method: 'POST' });
    setTestResult(`Google Sheets tabs configured: ${res.tabs.join(', ')}`);
  };

  const retryLog = async (id: number) => {
    await apiFetch(`/logs/${id}/retry`, token, { method: 'POST' });
    setTestResult(`Execution #${id} marked for retry.`);
    onRefresh();
  };

  return (
    <div className="space-y-6">
      {testResult && <div className="p-4 rounded-xl bg-blue-50 text-blue-800 text-sm">{testResult}</div>}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {integrations.map((intg) => (
          <div key={intg.key} className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-3">
            <div className="flex justify-between items-start">
              <div className="font-semibold text-sm">{intg.name}</div>
              <span className={`px-2.5 py-0.5 rounded-full text-xs font-medium ${
                intg.status.startsWith('Connected')
                  ? 'bg-emerald-100 text-emerald-700'
                  : intg.status === 'Mock mode'
                  ? 'bg-purple-100 text-purple-700'
                  : 'bg-rose-100 text-rose-700'
              }`}>
                {intg.status}
              </span>
            </div>
            <div className="text-xs text-slate-500">Mode: {intg.mode}</div>
            {intg.missing && <div className="text-xs text-amber-700 bg-amber-50 p-2.5 rounded-lg">{intg.missing}</div>}
            <div className="flex gap-2">
              <button
                onClick={() => runTest(intg.key)}
                className="flex-1 py-2 rounded-xl border border-slate-200 dark:border-slate-700 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-800"
              >
                Test Connection
              </button>
              {intg.key === 'google_sheets' && intg.spreadsheet_url && (
                <a
                  href={intg.spreadsheet_url}
                  target="_blank"
                  rel="noreferrer"
                  className="px-3 py-2 rounded-xl bg-emerald-600 text-white text-xs font-medium"
                >
                  Open Sheet
                </a>
              )}
              {intg.key === 'google_sheets' && intg.mode !== 'mock' && (
                <button
                  onClick={setupSheets}
                  className="px-3 py-2 rounded-xl bg-indigo-600 text-white text-xs font-medium"
                >
                  Format Tabs
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      {gcStatus && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-semibold text-base">GenieCampus Read-Only Integration Status</h3>
              <p className="text-xs text-slate-500">
                GenieCampus is the authoritative source for students, enquiries, IA numbers, and payments. Outbound writes are blocked.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <span className="px-2.5 py-1 rounded-full text-xs font-medium bg-indigo-100 text-indigo-700">
                Read-Only Enforced
              </span>
              <span className="px-2.5 py-1 rounded-full text-xs font-medium bg-purple-100 text-purple-700">
                {gcStatus.connection_status}
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60">
              <div className="text-slate-500 font-medium">Last Received Enquiry</div>
              <div className="font-semibold mt-1">
                {gcStatus.last_received_enquiry
                  ? `${gcStatus.last_received_enquiry.enquiry_id || gcStatus.last_received_enquiry.event_id} (${gcStatus.last_received_enquiry.processing_status})`
                  : 'None yet'}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60">
              <div className="text-slate-500 font-medium">Last Confirmed Payment</div>
              <div className="font-semibold mt-1">
                {gcStatus.last_confirmed_payment
                  ? `${gcStatus.last_confirmed_payment.ia_number || '—'} • ${gcStatus.last_confirmed_payment.payment_id || '—'}`
                  : 'None yet'}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60">
              <div className="text-slate-500 font-medium">DocuMind / Sheets / WhatsApp</div>
              <div className="font-semibold mt-1">
                {gcStatus.last_confirmed_payment?.downstream_summary
                  ? `DocuMind: ${gcStatus.last_confirmed_payment.downstream_summary.documind?.receipt_no || gcStatus.last_confirmed_payment.downstream_summary.documind?.status || '—'} • WA: ${gcStatus.last_confirmed_payment.downstream_summary.whatsapp?.status || '—'}`
                  : 'Awaiting payment event'}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60">
              <div className="text-slate-500 font-medium">Failed Webhook Operations</div>
              <div className={`font-semibold mt-1 ${(gcStatus.failed_operations?.length || 0) > 0 ? 'text-rose-600' : 'text-emerald-600'}`}>
                {gcStatus.failed_operations?.length || 0} failed
              </div>
            </div>
          </div>

          {gcStatus.capability_note && (
            <div className="text-xs text-amber-800 bg-amber-50 dark:bg-amber-950/30 dark:text-amber-200 p-3 rounded-xl">
              {gcStatus.capability_note}
            </div>
          )}
        </div>
      )}

      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm">
        <h3 className="font-semibold text-base mb-4">Technical Automation Logs (Admin Only — PII Masked)</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="uppercase text-slate-500 border-b border-slate-200 dark:border-slate-800">
              <tr>
                <th className="py-2 pr-3">ID</th>
                <th className="py-2 pr-3">Workflow</th>
                <th className="py-2 pr-3">IA Number</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Details</th>
                <th className="py-2 pr-3">Time</th>
                <th className="py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {logs.map((l) => (
                <tr key={l.id}>
                  <td className="py-2 pr-3">#{l.id}</td>
                  <td className="py-2 pr-3 font-mono">{l.workflow_name}</td>
                  <td className="py-2 pr-3">{l.ia_number || '—'}</td>
                  <td className="py-2 pr-3">
                    <span className={`px-2 py-0.5 rounded-full ${l.status === 'error' ? 'bg-rose-100 text-rose-700' : 'bg-slate-100 text-slate-700'}`}>
                      {l.status}
                    </span>
                  </td>
                  <td className="py-2 pr-3 max-w-xs truncate">{l.error_message || 'OK'}</td>
                  <td className="py-2 pr-3">{formatIST(l.created_at)}</td>
                  <td className="py-2 text-right">
                    {l.status === 'error' && (
                      <button onClick={() => retryLog(l.id)} className="inline-flex items-center gap-1 text-indigo-600 font-medium">
                        <RefreshCw className="w-3 h-3" /> Retry
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
