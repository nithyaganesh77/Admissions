import React, { useState } from 'react';
import {
  Play, CheckCircle2, Loader2, RotateCcw, Download, GraduationCap,
  FileText, Table2, MessageCircle, Workflow, ShieldAlert, ChevronDown, ChevronUp, ExternalLink
} from 'lucide-react';
import { apiFetch, formatDateIN, formatINR, formatIST } from '../api';
import { AutomationTracker } from '../components/AutomationTracker';
import { UserRole } from '../types';

interface Props {
  token: string;
  role: UserRole;
  onOpenStudent: (ia: string) => void;
  onRefresh: () => void;
}

type DemoTab = 'admission' | 'lifecycle' | 'recovery';
type PreviewTab = 'geniecampus' | 'gimbooks' | 'sheets' | 'whatsapp' | 'automation';

export const DemoMode: React.FC<Props> = ({ token, role, onOpenStudent, onRefresh }) => {
  const [tab, setTab] = useState<DemoTab>('admission');
  const [previewTab, setPreviewTab] = useState<PreviewTab>('geniecampus');
  const [waRecipient, setWaRecipient] = useState<'parent' | 'student'>('parent');
  const [running, setRunning] = useState(false);
  const [demoResult, setDemoResult] = useState<any>(null);
  const [demoState, setDemoState] = useState<any>(null);
  const [showTech, setShowTech] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);

  const loadRunState = async (runId: string) => {
    const s = await apiFetch(`/demo/state?demo_run_id=${encodeURIComponent(runId)}`, token);
    setDemoState(s);
  };

  const runDemo = async (endpoint: string) => {
    setRunning(true);
    setBanner(null);
    try {
      const res = await apiFetch<any>(endpoint, token, { method: 'POST' });
      setDemoResult(res);
      if (res.demo_run_id) {
        await loadRunState(res.demo_run_id);
      }
      onRefresh();
    } catch (err: any) {
      setBanner(err.message);
    } finally {
      setRunning(false);
    }
  };

  const handleResetDemo = async () => {
    await apiFetch('/demo/reset', token, { method: 'POST', body: JSON.stringify({ confirm: true }) });
    setConfirmReset(false);
    setDemoResult(null);
    setDemoState(null);
    setBanner('Demonstration records cleared safely. Operational records remain untouched.');
    onRefresh();
  };

  const downloadReport = () => {
    if (!demoResult) return;
    const blob = new Blob([JSON.stringify(demoResult, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${demoResult.demo_run_id}_demo_report.json`;
    a.click();
  };

  const student = demoState?.students?.[0] || demoResult?.final_student || demoResult?.admission?.student;
  const iaNumber = demoResult?.ia_number || student?.ia_number;
  const waMsgs: any[] = demoState?.whatsapp_messages || [];
  const sheetsRows: any[] = demoState?.sheets_rows || [];

  return (
    <div className="space-y-6">
      {/* Safe Mock Banner */}
      <div className="bg-purple-50 dark:bg-purple-950/30 border border-purple-200 dark:border-purple-800 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="text-xs sm:text-sm text-purple-900 dark:text-purple-200">
          <strong>Safe Demonstration Environment:</strong> Runs real n8n workflows & database transactions in isolated mock mode. Zero real messages or invoices are sent.
        </div>
        {role === 'admin' && (
          <button
            onClick={() => setConfirmReset(true)}
            className="px-3.5 py-1.5 rounded-xl bg-white dark:bg-slate-900 border border-purple-300 text-xs font-medium inline-flex items-center gap-1.5"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Reset Demo Data
          </button>
        )}
      </div>

      {banner && <div className="p-4 rounded-xl bg-blue-50 border border-blue-200 text-blue-800 text-sm">{banner}</div>}

      {/* 3 Guided Demo Modes */}
      <div className="flex flex-wrap gap-2">
        <button onClick={() => setTab('admission')} className={`px-4 py-2.5 rounded-xl text-xs sm:text-sm font-medium ${tab === 'admission' ? 'bg-indigo-600 text-white' : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700'}`}>
          1. Complete Admission Demo
        </button>
        <button onClick={() => setTab('lifecycle')} className={`px-4 py-2.5 rounded-xl text-xs sm:text-sm font-medium ${tab === 'lifecycle' ? 'bg-indigo-600 text-white' : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700'}`}>
          2. Complete Student Lifecycle (15 Steps)
        </button>
        <button onClick={() => setTab('recovery')} className={`px-4 py-2.5 rounded-xl text-xs sm:text-sm font-medium ${tab === 'recovery' ? 'bg-indigo-600 text-white' : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700'}`}>
          3. Failure & Recovery Demo
        </button>
      </div>

      {/* Action Card */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm flex flex-wrap items-center justify-between gap-4">
        <div className="max-w-2xl">
          {tab === 'admission' && (
            <>
              <h2 className="text-base sm:text-lg font-bold">Complete Admission Demo</h2>
              <p className="text-xs sm:text-sm text-slate-500 mt-1">
                Automatically creates an enquiry, confirms admission & ₹10,000 first payment, generates a sequential IA number, prepares a mock DocuMind AI receipt, updates Google Sheets, and prepares WhatsApp onboarding.
              </p>
            </>
          )}
          {tab === 'lifecycle' && (
            <>
              <h2 className="text-base sm:text-lg font-bold">Complete Student Lifecycle Demo (15 Steps)</h2>
              <p className="text-xs sm:text-sm text-slate-500 mt-1">
                Demonstrates the entire journey: Enquiry → Duplicate Check → Sibling Enquiry → Follow-up → Admission + ₹10,000 → IA Number → Invoice → Sheets → WhatsApp → Fee Reminder → ₹10,000 2nd Payment → ₹10,000 Final Payment → ₹0 Balance & Reminders Stopped.
              </p>
            </>
          )}
          {tab === 'recovery' && (
            <>
              <h2 className="text-base sm:text-lg font-bold">Failure & Recovery Demo</h2>
              <p className="text-xs sm:text-sm text-slate-500 mt-1">
                Simulates an external DocuMind AI failure, verifies safe error logging, executes a recovery retry, and proves webhook replay never creates duplicate IA numbers or payments.
              </p>
            </>
          )}
        </div>

        <button
          disabled={running}
          onClick={() =>
            runDemo(
              tab === 'admission'
                ? '/demo/complete-run'
                : tab === 'lifecycle'
                ? '/demo/lifecycle-run'
                : '/demo/failure-recovery-run'
            )
          }
          className="px-6 py-3 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-semibold text-sm inline-flex items-center gap-2 shadow-sm disabled:opacity-50"
        >
          {running ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
          {tab === 'admission' ? 'Start Admission Demo' : tab === 'lifecycle' ? 'Start 15-Step Lifecycle Demo' : 'Start Failure & Recovery Demo'}
        </button>
      </div>

      {/* Results & Visual Application Previews */}
      {demoResult && (
        <div className="space-y-6">
          {/* Summary Banner */}
          <div className="bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800 rounded-2xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <CheckCircle2 className="w-6 h-6 text-emerald-600" />
                <div>
                  <h3 className="font-bold text-base">Demonstration Completed ({demoResult.demo_run_id})</h3>
                  <p className="text-xs text-slate-600 dark:text-slate-400">Executed in {demoResult.duration_ms} ms</p>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {iaNumber && (
                  <button onClick={() => onOpenStudent(iaNumber)} className="px-3.5 py-2 rounded-xl bg-indigo-600 text-white text-xs font-medium">
                    Open Student Profile
                  </button>
                )}
                <button onClick={downloadReport} className="px-3.5 py-2 rounded-xl bg-white dark:bg-slate-900 border text-xs font-medium inline-flex items-center gap-1">
                  <Download className="w-3.5 h-3.5" /> Download Demo Report
                </button>
              </div>
            </div>

            {student && (
              <div className="grid grid-cols-2 md:grid-cols-5 gap-3 bg-white dark:bg-slate-900 p-4 rounded-xl text-xs">
                <div><span className="text-slate-500 block">Student</span><strong>{student.student_name}</strong></div>
                <div><span className="text-slate-500 block">IA Number</span><strong className="text-indigo-600">{student.ia_number}</strong></div>
                <div><span className="text-slate-500 block">Agreed Fee</span><strong>{formatINR(student.agreed_fee)}</strong></div>
                <div><span className="text-slate-500 block">Paid Amount</span><strong className="text-emerald-600">{formatINR(student.paid_amount)}</strong></div>
                <div><span className="text-slate-500 block">Balance</span><strong className="text-amber-600">{formatINR(student.balance_fee)} ({student.payment_status})</strong></div>
              </div>
            )}
          </div>

          {/* Lifecycle / Recovery Timeline */}
          {(demoResult.timeline || demoResult.steps) && (
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm space-y-3">
              <h3 className="font-semibold text-sm">Execution Timeline</h3>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs">
                {(demoResult.timeline || demoResult.steps).map((item: any) => (
                  <div key={item.step} className="p-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-950/40">
                    <div className="flex justify-between items-center font-semibold mb-1">
                      <span>{item.step}. {item.title}</span>
                      <span className={`px-2 py-0.5 rounded-full text-[10px] ${
                        item.status === 'Failed' ? 'bg-rose-100 text-rose-700' : item.status === 'Simulated' ? 'bg-purple-100 text-purple-700' : 'bg-emerald-100 text-emerald-700'
                      }`}>{item.status}</span>
                    </div>
                    <div className="text-slate-600 dark:text-slate-400">{item.detail}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Compact Live Automation Tracker */}
          {iaNumber && <AutomationTracker iaNumber={iaNumber} token={token} durationMs={demoResult.duration_ms} />}

          {/* Realistic Application Previews (No Raw JSON!) */}
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
            <h3 className="font-semibold text-base">Visual Application Previews (Isolated to {demoResult.demo_run_id})</h3>

            <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800 pb-3">
              {[
                { id: 'geniecampus', label: 'GenieCampus', icon: GraduationCap },
                { id: 'gimbooks', label: 'DocuMind AI Receipt', icon: FileText },
                { id: 'sheets', label: 'Google Sheets', icon: Table2 },
                { id: 'whatsapp', label: 'WhatsApp Chat', icon: MessageCircle },
                { id: 'automation', label: 'n8n Workflows', icon: Workflow },
              ].map((p) => {
                const Icon = p.icon;
                return (
                  <button
                    key={p.id}
                    onClick={() => setPreviewTab(p.id as PreviewTab)}
                    className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-medium ${
                      previewTab === p.id ? 'bg-indigo-600 text-white' : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" /> {p.label}
                  </button>
                );
              })}
            </div>

            {/* 1. GenieCampus Preview */}
            {previewTab === 'geniecampus' && student && (
              <div className="p-5 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 space-y-3 text-sm">
                <div className="flex justify-between items-center">
                  <div className="font-bold text-indigo-700 dark:text-indigo-300">GenieCampus Student Portal (Simulated)</div>
                  <span className="px-2.5 py-0.5 rounded-full text-xs bg-emerald-100 text-emerald-700">{student.admission_status}</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                  <div><span className="text-slate-500 block">Student Name</span><strong>{student.student_name}</strong></div>
                  <div><span className="text-slate-500 block">Parent Name</span><strong>{student.parent_name}</strong></div>
                  <div><span className="text-slate-500 block">Class & Board</span><strong>Class {student.class_grade} • {student.board}</strong></div>
                  <div><span className="text-slate-500 block">Admission Number</span><strong className="font-mono">{student.ia_number}</strong></div>
                  <div><span className="text-slate-500 block">Activation Link</span><strong className="text-purple-700">24-hour Link Generated</strong></div>
                  <div><span className="text-slate-500 block">Account Activated</span><strong>{student.account_activated ? 'Activated' : 'Awaiting Student Click'}</strong></div>
                </div>
              </div>
            )}

            {/* 2. DocuMind AI Receipt Preview */}
            {previewTab === 'gimbooks' && student && (
              <div className="p-6 rounded-xl border-2 border-dashed border-purple-300 bg-white dark:bg-slate-950 max-w-lg space-y-4">
                <div className="flex justify-between items-start">
                  <div>
                    <div className="text-xs font-bold uppercase tracking-wider text-emerald-700">
                      {student.documind_document_id && !String(student.documind_document_id).startsWith('mock-')
                        ? 'Connected to DocuMind AI — Test Billing Mode'
                        : 'DOCUMIND AI DEMO – NOT AN OFFICIAL RECEIPT'}
                    </div>
                    <div className="text-lg font-bold mt-1">Intellekt Academy</div>
                  </div>
                  <div className="text-right text-xs">
                    <div className="font-mono font-semibold">{student.documind_receipt_no || student.gimbooks_invoice_no || 'Pending'}</div>
                    <div className="text-slate-500">{formatDateIN(student.admission_date)}</div>
                  </div>
                </div>
                <div className="border-y border-slate-200 dark:border-slate-800 py-3 text-xs space-y-1.5">
                  <div className="flex justify-between"><span className="text-slate-500">Student Name:</span><strong>{student.student_name}</strong></div>
                  <div className="flex justify-between"><span className="text-slate-500">Admission ID:</span><strong className="font-mono">{student.ia_number}</strong></div>
                  {student.documind_document_id && (
                    <div className="flex justify-between"><span className="text-slate-500">Document ID:</span><strong className="font-mono text-[11px]">{student.documind_document_id}</strong></div>
                  )}
                  <div className="flex justify-between"><span className="text-slate-500">Total Agreed Fee:</span><strong>{formatINR(student.agreed_fee)}</strong></div>
                  <div className="flex justify-between"><span className="text-slate-500">Amount Paid:</span><strong className="text-emerald-600">{formatINR(student.paid_amount)}</strong></div>
                  <div className="flex justify-between"><span className="text-slate-500">Remaining Balance:</span><strong className="text-amber-600">{formatINR(student.balance_fee)}</strong></div>
                </div>
                <a
                  href={student.receipt_pdf_url || `/api/v1/receipts/${encodeURIComponent(student.ia_number)}/mock-pdf`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-medium"
                >
                  <Download className="w-3.5 h-3.5" /> Download DocuMind PDF
                </a>
              </div>
            )}

            {/* 3. Google Sheets Editable-Style Table Preview */}
            {previewTab === 'sheets' && (
              <div className="overflow-x-auto border border-emerald-200 dark:border-emerald-900 rounded-xl">
                <div className="bg-emerald-50 dark:bg-emerald-950/40 px-4 py-2 text-xs font-semibold text-emerald-800 dark:text-emerald-200">
                  Google Sheets Simulation — Master_Admissions / Enquiries / Payment_History
                </div>
                {sheetsRows.length === 0 ? (
                  <div className="p-4 text-xs text-slate-500">No sheet rows recorded for this run.</div>
                ) : (
                  <table className="w-full text-xs text-left border-collapse">
                    <thead className="bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                      <tr>
                        <th className="p-2.5 border">#</th>
                        <th className="p-2.5 border">Tab</th>
                        <th className="p-2.5 border">Key</th>
                        <th className="p-2.5 border">Values</th>
                        <th className="p-2.5 border">Updated</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sheetsRows.map((r, i) => (
                        <tr key={i} className="bg-white dark:bg-slate-950">
                          <td className="p-2.5 border text-slate-400">{i + 1}</td>
                          <td className="p-2.5 border font-medium text-emerald-700">{r.tab_name}</td>
                          <td className="p-2.5 border font-mono">{r.row_key}</td>
                          <td className="p-2.5 border">{Array.isArray(r.row_data) ? r.row_data.filter(Boolean).slice(0, 7).join(' | ') : ''}</td>
                          <td className="p-2.5 border text-slate-500">{formatIST(r.updated_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            {/* 4. WhatsApp Mobile Chat Preview (Parent vs Student) */}
            {previewTab === 'whatsapp' && (
              <div className="space-y-3">
                <div className="flex gap-2">
                  <button onClick={() => setWaRecipient('parent')} className={`px-3 py-1.5 rounded-lg text-xs font-medium ${waRecipient === 'parent' ? 'bg-emerald-600 text-white' : 'bg-slate-100 dark:bg-slate-800'}`}>
                    Parent Conversation
                  </button>
                  <button onClick={() => setWaRecipient('student')} className={`px-3 py-1.5 rounded-lg text-xs font-medium ${waRecipient === 'student' ? 'bg-emerald-600 text-white' : 'bg-slate-100 dark:bg-slate-800'}`}>
                    Student Conversation
                  </button>
                </div>

                <div className="max-w-md bg-[#efeae2] dark:bg-slate-950 rounded-2xl p-4 space-y-3 border border-slate-200 dark:border-slate-800">
                  {waRecipient === 'parent' ? (
                    waMsgs.length === 0 ? (
                      <div className="text-xs text-slate-500 py-4 text-center">No parent WhatsApp messages prepared for this run.</div>
                    ) : (
                      waMsgs.map((m, idx) => (
                        <div key={idx} className="bg-white dark:bg-slate-900 rounded-xl p-3 text-xs shadow-sm space-y-1">
                          <div className="flex justify-between text-[11px]">
                            <span className="font-semibold text-emerald-700">Intellekt Academy → Parent ({m.recipient_phone_masked})</span>
                            <span className="px-2 py-0.5 rounded-full bg-purple-100 text-purple-700">Simulated</span>
                          </div>
                          <div className="text-slate-800 dark:text-slate-200">
                            {m.template_name === 'enquiry_acknowledgement' && `Namaste! Thank you for enquiring at Intellekt Academy for ${student?.student_name || 'your child'}.`}
                            {m.template_name === 'admission_welcome_kit' && `Welcome to Intellekt Academy! Admission ID: ${iaNumber}. Batch group invite & 24h activation link included.`}
                            {m.template_name === 'official_fee_receipt' && `Official receipt attached for ${iaNumber}.`}
                            {m.template_name.includes('reminder') && `Gentle Reminder: Fee installment due for ${iaNumber}.`}
                          </div>
                          <div className="text-[10px] text-slate-400">{formatIST(m.created_at)}</div>
                        </div>
                      ))
                    )
                  ) : (
                    <div className="bg-white dark:bg-slate-900 rounded-xl p-3 text-xs shadow-sm space-y-1">
                      <div className="flex justify-between text-[11px]">
                        <span className="font-semibold text-indigo-700">Student Portal & Batch Group</span>
                        <span className="px-2 py-0.5 rounded-full bg-purple-100 text-purple-700">Simulated</span>
                      </div>
                      <p className="text-slate-800 dark:text-slate-200">
                        Student {student?.student_name} receives the Class {student?.class_grade} {student?.board} WhatsApp group invite link and 24-hour GenieCampus activation link via parent onboarding.
                      </p>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* 5. 2-Workflow Automation Flow Preview */}
            {previewTab === 'automation' && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-2">
                  <div className="font-bold text-indigo-700">Workflow 1: Enquiry & Follow-up (`01_enquiry_and_followup`)</div>
                  <div className="text-slate-600 dark:text-slate-400">
                    Walk-in / Call / WhatsApp → Phone Normalization → Sibling-Safe Dedup → GenieCampus → Google Sheets → WhatsApp Ack
                  </div>
                </div>
                <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-2">
                  <div className="font-bold text-emerald-700">Workflow 2: Admission, Payment & Onboarding (`02_admission_payment_onboarding`)</div>
                  <div className="text-slate-600 dark:text-slate-400">
                    Payment Verified → IA Number → DocuMind AI Receipt / Billing Queue → Master_Admissions → Batch Group → Welcome Kit & PDF → Daily Reminders
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Admin-Only Collapsible Technical Details */}
          {role === 'admin' && (
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4">
              <button
                onClick={() => setShowTech(!showTech)}
                className="w-full flex items-center justify-between text-xs font-semibold text-slate-600 dark:text-slate-300"
              >
                <span className="inline-flex items-center gap-1.5"><ShieldAlert className="w-4 h-4" /> Technical Details (Admin Only)</span>
                {showTech ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
              </button>
              {showTech && (
                <pre className="mt-3 p-3 rounded-xl bg-slate-950 text-slate-100 text-[11px] overflow-x-auto">
                  {JSON.stringify(demoResult, null, 2)}
                </pre>
              )}
            </div>
          )}
        </div>
      )}

      {confirmReset && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 rounded-2xl max-w-sm w-full p-6 space-y-4 shadow-xl">
            <h3 className="font-bold text-base">Confirm Reset Demo Data</h3>
            <p className="text-sm text-slate-600 dark:text-slate-300">
              Only records tagged with a demonstration run ID will be deleted. Real operational records and production IA numbers remain untouched.
            </p>
            <div className="flex justify-end gap-2">
              <button onClick={() => setConfirmReset(false)} className="px-4 py-2 rounded-xl border text-xs font-medium">Cancel</button>
              <button onClick={handleResetDemo} className="px-4 py-2 rounded-xl bg-rose-600 text-white text-xs font-medium">Yes, Reset Demo</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
