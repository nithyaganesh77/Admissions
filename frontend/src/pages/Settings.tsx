import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Pencil, Plus, RefreshCw, RotateCcw, Settings as SettingsIcon, Trash2, X } from 'lucide-react';
import { apiFetch, formatIST } from '../api';
import { AuthUser } from '../types';

interface SettingsProps {
  user: AuthUser;
}

export default function Settings({ user }: SettingsProps) {
  const [integrations, setIntegrations] = useState<any[]>([]);
  const [failedLogs, setFailedLogs] = useState<any[]>([]);
  const [failedJobs, setFailedJobs] = useState<any[]>([]);
  const [historicalProt, setHistoricalProt] = useState<any>(null);
  const [approvalStatus, setApprovalStatus] = useState<any>(null);
  const [testMode, setTestMode] = useState(true);
  const [groups, setGroups] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [board, setBoard] = useState('CBSE');
  const [classGrade, setClassGrade] = useState('10');
  const [subject, setSubject] = useState('All');
  const [batch, setBatch] = useState('26-27');
  const [groupName, setGroupName] = useState('');
  const [inviteLink, setInviteLink] = useState('');
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null);
  const [savingGroup, setSavingGroup] = useState(false);

  const [consentPolicy, setConsentPolicy] = useState<any>(null);
  const [inPersonPolicyEnabled, setInPersonPolicyEnabled] = useState(false);
  const [policyNote, setPolicyNote] = useState('In-person parent WhatsApp permission collected prior to first payment entry');
  const [savingPolicy, setSavingPolicy] = useState(false);
  const [policyMsg, setPolicyMsg] = useState<string | null>(null);

  const [exceptions, setExceptions] = useState<any[]>([]);
  const [exceptionPhone, setExceptionPhone] = useState('');
  const [exceptionReason, setExceptionReason] = useState('Parent declined WhatsApp permission prior to first payment entry');
  const [savingException, setSavingException] = useState(false);
  const [exceptionMsg, setExceptionMsg] = useState<string | null>(null);

  const WHATSAPP_INVITE_RE = /^https:\/\/chat\.whatsapp\.com\/[A-Za-z0-9_-]{6,}(?:\?.*)?$/;

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [intRes, grpRes, polRes, excRes] = await Promise.all([
        apiFetch('/integrations/status', user.token),
        apiFetch('/groups', user.token),
        apiFetch('/whatsapp/consent-policy', user.token).catch(() => ({ policy: null })),
        apiFetch('/whatsapp/consent-exceptions', user.token).catch(() => ({ items: [] })),
      ]);
      setIntegrations(intRes.integrations || []);
      setFailedLogs(intRes.failed_logs || []);
      setFailedJobs(intRes.failed_jobs || []);
      setHistoricalProt(intRes.historical_protection || null);
      setApprovalStatus(intRes.approval_status || null);
      setTestMode(Boolean(intRes.test_mode));
      setGroups(grpRes.groups || []);
      const pol = polRes?.policy || null;
      setConsentPolicy(pol);
      if (pol) {
        setInPersonPolicyEnabled(Boolean(pol.in_person_policy_enabled));
        if (pol.policy_note) setPolicyNote(pol.policy_note);
      }
      setExceptions(excRes?.items || []);
    } catch (err: any) {
      setError(err?.message || 'Failed to load settings.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [user.token]);

  const resetGroupForm = () => {
    setEditingGroupId(null);
    setBoard('CBSE');
    setClassGrade('10');
    setSubject('All');
    setBatch('26-27');
    setGroupName('');
    setInviteLink('');
  };

  const handleEditGroup = (g: any) => {
    setError(null);
    setEditingGroupId(String(g.id));
    setBoard(g.board || '');
    setClassGrade(g.class_grade || '');
    setSubject(g.subject || 'All');
    setBatch(g.batch || '26-27');
    setGroupName(g.group_name || '');
    setInviteLink(g.group_invite_link || '');
  };

  const handleSaveGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanBoard = board.trim();
    const cleanClass = classGrade.trim();
    const cleanSubject = subject.trim();
    const cleanBatch = batch.trim();
    const cleanGroupName = groupName.trim();
    const cleanInviteLink = inviteLink.trim();

    if (!cleanBoard || !cleanClass || !cleanSubject || !cleanBatch || !cleanGroupName || !cleanInviteLink) {
      setError('Board, Class, Subject, Batch, Group Name, and Invite Link are all required.');
      return;
    }
    if (!WHATSAPP_INVITE_RE.test(cleanInviteLink)) {
      setError('Invite Link must be a valid WhatsApp group invitation URL (https://chat.whatsapp.com/...).');
      return;
    }

    setSavingGroup(true);
    setError(null);
    try {
      const endpoint = editingGroupId ? `/groups/${encodeURIComponent(editingGroupId)}` : '/groups';
      const method = editingGroupId ? 'PUT' : 'POST';
      await apiFetch(endpoint, user.token, {
        method,
        body: JSON.stringify({
          board: cleanBoard,
          class_grade: cleanClass,
          subject: cleanSubject,
          batch: cleanBatch,
          group_name: cleanGroupName,
          group_invite_link: cleanInviteLink,
          is_active: true,
        }),
      });
      resetGroupForm();
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to save WhatsApp batch group.');
    } finally {
      setSavingGroup(false);
    }
  };

  const handleDeleteGroup = async (groupId: string) => {
    try {
      await apiFetch(`/groups/${encodeURIComponent(groupId)}`, user.token, { method: 'DELETE' });
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to delete group.');
    }
  };

  const handleRetryLog = async (logId: number) => {
    try {
      await apiFetch(`/logs/${logId}/retry`, user.token, { method: 'POST' });
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to retry log.');
    }
  };

  const handleRetryJob = async (jobId: number) => {
    try {
      await apiFetch(`/automation/jobs/${jobId}/retry`, user.token, { method: 'POST' });
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to retry automation job.');
    }
  };

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingPolicy(true);
    setPolicyMsg(null);
    setError(null);
    try {
      await apiFetch('/whatsapp/consent-policy', user.token, {
        method: 'PUT',
        body: JSON.stringify({
          in_person_policy_enabled: inPersonPolicyEnabled,
          policy_note: policyNote.trim() || 'In-person parent WhatsApp permission collected prior to first payment entry',
          dispatch_held_messages: true,
        }),
      });
      setPolicyMsg(
        inPersonPolicyEnabled
          ? 'Admin-approved in-person admission consent policy saved and active.'
          : 'In-person admission policy paused. New messages require explicit consent records.'
      );
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to update consent policy.');
    } finally {
      setSavingPolicy(false);
    }
  };

  const handleAddException = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!exceptionPhone.trim()) {
      setError('Parent phone number is required to record a declined permission exception.');
      return;
    }
    setSavingException(true);
    setExceptionMsg(null);
    setError(null);
    try {
      const res = await apiFetch('/whatsapp/consent-exceptions', user.token, {
        method: 'POST',
        body: JSON.stringify({
          phone: exceptionPhone.trim(),
          consent_source: 'pre_payment_parent_declined',
          reason: exceptionReason.trim() || 'Parent declined WhatsApp permission prior to first payment entry',
        }),
      });
      setExceptionPhone('');
      setExceptionMsg(`Recorded declined/opt-out exception for ${res.masked_phone}. Outbound WhatsApp will be blocked for this number.`);
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to record declined permission exception.');
    } finally {
      setSavingException(false);
    }
  };

  const handleRemoveException = async (phoneHash: string, maskedPhone: string) => {
    if (!window.confirm(`Remove opt-out exception for ${maskedPhone}?`)) return;
    setError(null);
    try {
      await apiFetch(`/whatsapp/consent-exceptions?phone_hash=${encodeURIComponent(phoneHash)}`, user.token, {
        method: 'DELETE',
      });
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to remove exception.');
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <SettingsIcon className="h-5 w-5 text-indigo-600" />
            Admin Settings & Integrations
            <span
              className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-full ${
                testMode
                  ? 'bg-amber-100 text-amber-800 border border-amber-200'
                  : 'bg-emerald-100 text-emerald-800 border border-emerald-200'
              }`}
            >
              {testMode ? 'Controlled Test Mode' : 'Production Mode'}
            </span>
          </h2>
          <p className="text-xs text-slate-500">
            Read-only synchronization status, WhatsApp batch group directory, and failure recovery. Credentials are hidden.
          </p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-xs font-medium text-slate-700 self-start sm:self-auto"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="bg-rose-50 border border-rose-200 rounded-xl p-3 text-xs text-rose-700">{error}</div>
      )}

      {/* Historical Protection & Approval Status */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-1.5">
          <div className="text-sm font-semibold text-slate-900">Production Activation Baseline & Historical Protection</div>
          <div className="text-xs text-emerald-700 font-semibold">
            {historicalProt?.baseline_captured
              ? `Active — ${historicalProt.baseline_count} historical students protected`
              : 'Historical protection active (baseline pending capture)'}
          </div>
          <div className="text-[11px] text-slate-500">
            Activation Timestamp: {historicalProt?.production_activation_at ? formatIST(historicalProt.production_activation_at) : 'Pending production activation'}
          </div>
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-1.5">
          <div className="text-sm font-semibold text-slate-900">Academy Approval & Safety Status</div>
          <div className="flex flex-wrap gap-1.5 text-[11px] font-semibold">
            <span className={`px-2 py-0.5 rounded-full ${approvalStatus?.documind_production_approved ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
              DocuMind Live: {approvalStatus?.documind_production_approved ? 'Approved' : 'Mock/Pending'}
            </span>
            <span className={`px-2 py-0.5 rounded-full ${approvalStatus?.google_contacts_real_approved ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
              Real Contacts: {approvalStatus?.google_contacts_real_approved ? 'Enabled' : 'Test-Only'}
            </span>
            <span className={`px-2 py-0.5 rounded-full ${approvalStatus?.whatsapp_sending_approved ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
              WhatsApp Send: {approvalStatus?.whatsapp_sending_approved ? 'Enabled' : 'Disabled'}
            </span>
          </div>
        </div>
      </div>

      {/* Integration Status Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {integrations.map((item) => (
          <div key={item.key} className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-2">
            <div className="flex items-center justify-between">
              <div className="font-semibold text-sm text-slate-900">{item.name}</div>
              <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
            </div>
            <div className="text-xs font-medium text-indigo-700">{item.status}</div>
            <div className="text-[11px] text-slate-500">Mode: {item.mode}</div>
            {item.allowlist && (
              <div className="text-[11px] text-slate-600 font-mono">Allowlist: {item.allowlist}</div>
            )}
            {item.last_poll_at && (
              <div className="text-[11px] text-slate-500">Last sync: {formatIST(item.last_poll_at)}</div>
            )}
            {item.next_sync_at && (
              <div className="text-[11px] text-slate-500">Next sync: {formatIST(item.next_sync_at)}</div>
            )}
            {(typeof item.pending_jobs === 'number' || typeof item.failed_jobs === 'number') && (
              <div className="text-[11px] text-slate-600 font-medium">
                Pending jobs: {item.pending_jobs ?? 0} · Failed/Reconcile: {item.failed_jobs ?? 0}
              </div>
            )}
            {item.missing && (
              <div className="text-[11px] text-amber-700 bg-amber-50 rounded px-2 py-1">{item.missing}</div>
            )}
          </div>
        ))}
      </div>

      {/* Pending Automation Failures & Job Retries */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-600" />
          <h3 className="text-sm font-semibold text-slate-900">
            Pending Automation Failures & Queue Retries ({failedJobs.length + failedLogs.length})
          </h3>
        </div>
        {failedJobs.length === 0 && failedLogs.length === 0 ? (
          <div className="p-4 text-xs text-slate-500">No active automation failures or queued retries.</div>
        ) : (
          <div className="divide-y divide-slate-100">
            {failedJobs.map((job) => (
              <div
                key={`job-${job.id}`}
                className="px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs"
              >
                <div>
                  <span className="font-semibold text-slate-900">Job: {job.job_type}</span>
                  {job.ia_number && <span className="ml-2 font-mono text-indigo-700">{job.ia_number}</span>}
                  <span className="ml-2 px-1.5 py-0.5 rounded bg-amber-50 text-amber-800 text-[10px] font-semibold">
                    {job.status}
                  </span>
                  <div className="text-slate-600 mt-0.5">{job.ambiguous_reason || job.last_error || 'Job requires retry/reconciliation'}</div>
                  <div className="text-[11px] text-slate-400">
                    Attempts: {job.attempts}/{job.max_attempts} · {formatIST(job.updated_at)}
                  </div>
                </div>
                <button
                  onClick={() => handleRetryJob(job.id)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold self-start sm:self-auto"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Retry Job
                </button>
              </div>
            ))}
            {failedLogs.map((log) => (
              <div
                key={log.id}
                className="px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs"
              >
                <div>
                  <span className="font-semibold text-slate-900">{log.workflow_name}</span>
                  {log.ia_number && <span className="ml-2 font-mono text-indigo-700">{log.ia_number}</span>}
                  <div className="text-slate-600 mt-0.5">{log.error_message || 'Operation error'}</div>
                  <div className="text-[11px] text-slate-400">
                    Retries: {log.retry_count} · {formatIST(log.created_at)}
                  </div>
                </div>
                <button
                  onClick={() => handleRetryLog(log.id)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold self-start sm:self-auto"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Retry
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* In-Person Admission Consent Policy & Pre-Payment Exceptions */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              In-Person Admission WhatsApp Consent Policy & Exceptions
            </h3>
            <p className="text-xs text-slate-500">
              Administrator-approved admission SOP establishes WhatsApp permission when staff collect permission in person prior to recording payment. No per-student dashboard confirmation is needed.
            </p>
          </div>
          <span
            className={`px-2.5 py-1 rounded-full text-[11px] font-semibold shrink-0 self-start sm:self-auto ${
              consentPolicy?.in_person_policy_enabled && consentPolicy?.approved_by
                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                : 'bg-amber-50 text-amber-800 border border-amber-200'
            }`}
          >
            {consentPolicy?.in_person_policy_enabled && consentPolicy?.approved_by
              ? `Approved (${consentPolicy.policy_mode})`
              : 'Explicit Record Only (Held)'}
          </span>
        </div>

        <div className="p-4 space-y-4">
          {consentPolicy?.approved_by && (
            <div className="text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
              Approved by <span className="font-semibold text-slate-800">{consentPolicy.approved_by}</span>
              {consentPolicy.approved_at ? ` at ${formatIST(consentPolicy.approved_at)}` : ''} ·{' '}
              {consentPolicy.policy_note}
            </div>
          )}

          {user.role === 'admin' && (
            <form onSubmit={handleSavePolicy} className="space-y-3 border border-slate-200 rounded-lg p-3 bg-slate-50/50">
              <label className="flex items-center gap-2 text-xs font-semibold text-slate-800 cursor-pointer">
                <input
                  type="checkbox"
                  checked={inPersonPolicyEnabled}
                  onChange={(e) => setInPersonPolicyEnabled(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600"
                />
                Approve documented in-person admission procedure as authoritative WhatsApp permission
              </label>
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  type="text"
                  required={inPersonPolicyEnabled}
                  value={policyNote}
                  onChange={(e) => setPolicyNote(e.target.value)}
                  placeholder="Policy basis / SOP description"
                  aria-label="Policy basis description"
                  className="flex-1 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
                />
                <button
                  type="submit"
                  disabled={savingPolicy}
                  className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shrink-0"
                >
                  {savingPolicy ? 'Saving...' : 'Save Consent Policy'}
                </button>
              </div>
              {policyMsg && <div className="text-xs text-emerald-700 font-medium">{policyMsg}</div>}
            </form>
          )}

          <div className="pt-2 border-t border-slate-100 space-y-3">
            <div>
              <h4 className="text-xs font-semibold text-slate-900">
                Pre-Payment Parent Declines & WhatsApp Opt-Outs ({exceptions.length})
              </h4>
              <p className="text-[11px] text-slate-500">
                If a parent declines WhatsApp messages before first payment is entered, record their mobile number here so PDFs and group invites are held even when policy is active.
              </p>
            </div>
            {(user.role === 'admin' || user.role === 'counselor') && (
              <form onSubmit={handleAddException} className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                <input
                  type="text"
                  required
                  value={exceptionPhone}
                  onChange={(e) => setExceptionPhone(e.target.value)}
                  placeholder="Parent phone (10 digits or +91...)"
                  aria-label="Declined parent phone"
                  className="sm:col-span-4 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
                />
                <input
                  type="text"
                  value={exceptionReason}
                  onChange={(e) => setExceptionReason(e.target.value)}
                  placeholder="Exception note (optional)"
                  aria-label="Declined exception note"
                  className="sm:col-span-6 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
                />
                <button
                  type="submit"
                  disabled={savingException}
                  className="sm:col-span-2 px-3 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold"
                >
                  {savingException ? 'Saving...' : 'Record Decline'}
                </button>
              </form>
            )}
            {exceptionMsg && <div className="text-xs text-rose-700 font-medium">{exceptionMsg}</div>}
            {exceptions.length > 0 && (
              <div className="overflow-x-auto border border-slate-200 rounded-lg">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold uppercase text-slate-500">
                      <th className="px-3 py-2">Masked Phone</th>
                      <th className="px-3 py-2">Source</th>
                      <th className="px-3 py-2">Matched Students</th>
                      <th className="px-3 py-2">Recorded At</th>
                      {user.role === 'admin' && <th className="px-3 py-2 text-right">Action</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {exceptions.map((ex) => (
                      <tr key={ex.phone_hash}>
                        <td className="px-3 py-2 font-mono">{ex.masked_phone}</td>
                        <td className="px-3 py-2">
                          <span className="px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 font-semibold text-[11px]">
                            {ex.consent_source}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-slate-600">
                          {(ex.matched_students || []).length > 0 ? ex.matched_students.join(', ') : 'Pre-payment / pending'}
                        </td>
                        <td className="px-3 py-2 text-slate-500">{formatIST(ex.updated_at || ex.consent_timestamp)}</td>
                        {user.role === 'admin' && (
                          <td className="px-3 py-2 text-right">
                            {ex.is_whatsapp_stop ? (
                              <span className="text-[11px] text-slate-400">WhatsApp STOP</span>
                            ) : (
                              <button
                                type="button"
                                onClick={() => handleRemoveException(ex.phone_hash, ex.masked_phone)}
                                className="text-xs text-indigo-600 hover:text-indigo-800 font-semibold"
                              >
                                Clear
                              </button>
                            )}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* WhatsApp Batch Group Directory */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100">
          <h3 className="text-sm font-semibold text-slate-900">WhatsApp Batch Group Directory</h3>
          <p className="text-xs text-slate-500">
            Configure group invite links mapped by Board, Class, Subject, Batch, and Group Name.
          </p>
        </div>

        <form onSubmit={handleSaveGroup} className="p-4 border-b border-slate-100 bg-slate-50/50 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-12 gap-3">
          <input
            type="text"
            required
            value={board}
            onChange={(e) => setBoard(e.target.value)}
            placeholder="Board (CBSE)"
            aria-label="Board"
            className="lg:col-span-2 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            required
            value={classGrade}
            onChange={(e) => setClassGrade(e.target.value)}
            placeholder="Class (10)"
            aria-label="Class"
            className="lg:col-span-2 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            required
            list="subject-options"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            placeholder="Subject (All/Physics/Mathematics/Both)"
            aria-label="Subject"
            className="lg:col-span-2 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <datalist id="subject-options">
            <option value="All" />
            <option value="Physics" />
            <option value="Mathematics" />
            <option value="Both" />
          </datalist>
          <input
            type="text"
            required
            list="batch-options"
            value={batch}
            onChange={(e) => setBatch(e.target.value)}
            placeholder="Batch (26-27)"
            aria-label="Batch"
            className="lg:col-span-2 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <datalist id="batch-options">
            <option value="26-27" />
            <option value="27-28" />
          </datalist>
          <input
            type="text"
            required
            value={groupName}
            onChange={(e) => setGroupName(e.target.value)}
            placeholder="Group Name"
            aria-label="Group Name"
            className="sm:col-span-2 lg:col-span-4 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="url"
            required
            value={inviteLink}
            onChange={(e) => setInviteLink(e.target.value)}
            placeholder="WhatsApp Invite Link (https://chat.whatsapp.com/...)"
            aria-label="WhatsApp Invite Link"
            className="sm:col-span-2 lg:col-span-9 w-full px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white font-mono"
          />
          <div className="sm:col-span-2 lg:col-span-3 flex items-center justify-end gap-2">
            {editingGroupId && (
              <button
                type="button"
                onClick={resetGroupForm}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold shrink-0"
              >
                <X className="h-3.5 w-3.5" /> Cancel
              </button>
            )}
            <button
              type="submit"
              disabled={savingGroup}
              className="inline-flex items-center gap-1 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shrink-0"
            >
              {editingGroupId ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
              {editingGroupId ? 'Update' : 'Save'}
            </button>
          </div>
        </form>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-xs sm:text-sm">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold uppercase text-slate-500">
                <th className="px-4 py-2.5">Board</th>
                <th className="px-4 py-2.5">Class</th>
                <th className="px-4 py-2.5">Subject</th>
                <th className="px-4 py-2.5">Batch</th>
                <th className="px-4 py-2.5">Group Name</th>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5">Invite Link</th>
                <th className="px-4 py-2.5 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {groups.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-6 text-center text-xs text-slate-500">
                    No WhatsApp batch groups configured.
                  </td>
                </tr>
              ) : (
                groups.map((g) => (
                  <tr key={g.id}>
                    <td className="px-4 py-2.5 font-medium">{g.board}</td>
                    <td className="px-4 py-2.5">Class {g.class_grade}</td>
                    <td className="px-4 py-2.5">{g.subject || 'All'}</td>
                    <td className="px-4 py-2.5">{g.batch || '26-27'}</td>
                    <td className="px-4 py-2.5">{g.group_name || `${g.board} Class ${g.class_grade}`}</td>
                    <td className="px-4 py-2.5">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                          g.is_active !== false ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {g.is_active !== false ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs text-indigo-600 truncate min-w-[260px] max-w-[420px]">
                      {g.group_invite_link}
                    </td>
                    <td className="px-4 py-2.5 text-right whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => handleEditGroup(g)}
                        className="p-1.5 rounded text-slate-400 hover:text-indigo-600 hover:bg-indigo-50 mr-1"
                        title="Edit group"
                      >
                        <Pencil className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteGroup(g.id)}
                        className="p-1.5 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50"
                        title="Delete group"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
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
