import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings as SettingsIcon,
  Trash2,
  X,
} from 'lucide-react';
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
  const [groupFilter, setGroupFilter] = useState('');
  const [copiedId, setCopiedId] = useState<string | null>(null);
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

  const WHATSAPP_INVITE_RE = /^https:\/\/chat\.whatsapp\.com\/[A-Za-z0-9_-]{6,}(?:\?.*)?$/;

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [intRes, grpRes] = await Promise.all([
        apiFetch('/integrations/status', user.token),
        apiFetch('/groups', user.token),
      ]);
      setIntegrations(intRes.integrations || []);
      setFailedLogs(intRes.failed_logs || []);
      setFailedJobs(intRes.failed_jobs || []);
      setHistoricalProt(intRes.historical_protection || null);
      setApprovalStatus(intRes.approval_status || null);
      setTestMode(Boolean(intRes.test_mode));
      setGroups(grpRes.groups || []);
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
    if (!window.confirm('Delete this WhatsApp group configuration?')) return;
    try {
      await apiFetch(`/groups/${encodeURIComponent(groupId)}`, user.token, { method: 'DELETE' });
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to delete group.');
    }
  };

  const handleCopyInvite = async (id: string, link: string) => {
    try {
      await navigator.clipboard.writeText(link);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1800);
    } catch {
      // Clipboard fallback ignored silently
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

  const filteredGroups = groups.filter((g) => {
    const q = groupFilter.trim().toLowerCase();
    if (!q) return true;
    return [g.board, g.class_grade, g.subject, g.batch, g.group_name]
      .filter(Boolean)
      .some((v) => String(v).toLowerCase().includes(q));
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h2 className="text-xl font-bold text-slate-900 flex items-center gap-2 tracking-tight">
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
            Live integration telemetry, WhatsApp batch group links, and failure recovery. Credentials remain masked.
          </p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-200 hover:border-indigo-300 hover:bg-indigo-50/40 text-xs font-semibold text-slate-700 self-start sm:self-auto transition-all"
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
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-1.5">
          <div className="text-sm font-bold text-slate-900">Production Activation Baseline & Historical Protection</div>
          <div className="text-xs text-emerald-700 font-semibold">
            {historicalProt?.baseline_captured
              ? `Active — ${historicalProt.baseline_count} historical students protected`
              : 'Historical protection active (baseline pending capture)'}
          </div>
          <div className="text-[11px] text-slate-500">
            Activation Timestamp: {historicalProt?.production_activation_at ? formatIST(historicalProt.production_activation_at) : 'Pending production activation'}
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-2">
          <div className="text-sm font-bold text-slate-900">Academy Approval & Safety Status</div>
          <div className="flex flex-wrap gap-1.5 text-[11px] font-semibold">
            <span className={`px-2.5 py-0.5 rounded-full ${approvalStatus?.documind_production_approved ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' : 'bg-amber-50 text-amber-800 border border-amber-200'}`}>
              DocuMind Live: {approvalStatus?.documind_production_approved ? 'Approved' : 'Mock/Pending'}
            </span>
            <span className={`px-2.5 py-0.5 rounded-full ${approvalStatus?.google_contacts_real_approved ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' : 'bg-amber-50 text-amber-800 border border-amber-200'}`}>
              Real Contacts: {approvalStatus?.google_contacts_real_approved ? 'Enabled' : 'Test-Only'}
            </span>
            <span className={`px-2.5 py-0.5 rounded-full ${approvalStatus?.whatsapp_sending_approved ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' : 'bg-amber-50 text-amber-800 border border-amber-200'}`}>
              WhatsApp Send: {approvalStatus?.whatsapp_sending_approved ? 'Enabled' : 'Disabled'}
            </span>
          </div>
        </div>
      </div>

      {/* Integration Status Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {integrations.map((item) => (
          <div key={item.key} className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm hover:border-indigo-200 transition-colors space-y-2">
            <div className="flex items-center justify-between">
              <div className="font-bold text-sm text-slate-900">{item.name}</div>
              <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
            </div>
            <div className="text-xs font-semibold text-indigo-700">{item.status}</div>
            <div className="text-[11px] text-slate-500">Mode: {item.mode}</div>
            {item.allowlist && (
              <div className="text-[11px] text-slate-600 font-mono">Allowlist: {item.allowlist}</div>
            )}
            {typeof item.pending_jobs === 'number' && (
              <div className="text-[11px] text-slate-600">
                Pending jobs: {item.pending_jobs ?? 0} · Failed/Reconcile: {item.failed_jobs ?? 0}
              </div>
            )}
            {item.missing && (
              <div className="text-[11px] text-amber-700 bg-amber-50 rounded-lg px-2 py-1">{item.missing}</div>
            )}
          </div>
        ))}
      </div>

      {/* Pending Automation Failures & Job Retries */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-600" />
          <h3 className="text-sm font-bold text-slate-900">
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
                className="px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs hover:bg-slate-50"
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
                className="px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs hover:bg-slate-50"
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

      {/* WhatsApp Batch Group Directory */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold text-slate-900">WhatsApp Batch Group Directory ({groups.length})</h3>
            <p className="text-xs text-slate-500">
              Configure group invite links mapped by Board, Class, Subject, Batch, and Group Name.
            </p>
          </div>
          <input
            type="text"
            value={groupFilter}
            onChange={(e) => setGroupFilter(e.target.value)}
            placeholder="Filter groups..."
            aria-label="Filter WhatsApp groups"
            className="px-3 py-1.5 text-xs border border-slate-300 rounded-lg bg-white sm:w-52"
          />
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
              {filteredGroups.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-6 text-center text-xs text-slate-500">
                    No WhatsApp batch groups matched.
                  </td>
                </tr>
              ) : (
                filteredGroups.map((g) => (
                  <tr key={g.id} className="hover:bg-slate-50/70 transition-colors">
                    <td className="px-4 py-2.5 font-medium">{g.board}</td>
                    <td className="px-4 py-2.5">Class {g.class_grade}</td>
                    <td className="px-4 py-2.5">{g.subject || 'All'}</td>
                    <td className="px-4 py-2.5">{g.batch || '26-27'}</td>
                    <td className="px-4 py-2.5 font-medium text-slate-800">{g.group_name || `${g.board} Class ${g.class_grade}`}</td>
                    <td className="px-4 py-2.5">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                          g.is_active !== false ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {g.is_active !== false ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs text-indigo-600 truncate min-w-[240px] max-w-[380px]">
                      {g.group_invite_link}
                    </td>
                    <td className="px-4 py-2.5 text-right whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => handleCopyInvite(String(g.id), g.group_invite_link)}
                        className="p-1.5 rounded text-slate-400 hover:text-emerald-600 hover:bg-emerald-50 mr-1"
                        title="Copy invite link"
                      >
                        {copiedId === String(g.id) ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
                      </button>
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
