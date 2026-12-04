import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Plus, RefreshCw, RotateCcw, Settings as SettingsIcon, Trash2 } from 'lucide-react';
import { apiFetch, formatIST } from '../api';
import { AuthUser } from '../types';

interface SettingsProps {
  user: AuthUser;
}

export default function Settings({ user }: SettingsProps) {
  const [integrations, setIntegrations] = useState<any[]>([]);
  const [failedLogs, setFailedLogs] = useState<any[]>([]);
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
  const [jid, setJid] = useState('');
  const [inviteLink, setInviteLink] = useState('');
  const [savingGroup, setSavingGroup] = useState(false);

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

  const handleSaveGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingGroup(true);
    setError(null);
    try {
      await apiFetch('/groups', user.token, {
        method: 'POST',
        body: JSON.stringify({
          board,
          class_grade: classGrade,
          subject,
          batch,
          group_name: groupName.trim() || `${board} Class ${classGrade} (${batch})`,
          whatsapp_group_jid: jid,
          group_invite_link: inviteLink,
          is_active: true,
        }),
      });
      setGroupName('');
      setJid('');
      setInviteLink('');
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
              <div className="text-[11px] text-slate-500">Last poll: {formatIST(item.last_poll_at)}</div>
            )}
            {item.missing && (
              <div className="text-[11px] text-amber-700 bg-amber-50 rounded px-2 py-1">{item.missing}</div>
            )}
          </div>
        ))}
      </div>

      {/* Pending Automation Failures */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-600" />
          <h3 className="text-sm font-semibold text-slate-900">
            Pending Automation Failures ({failedLogs.length})
          </h3>
        </div>
        {failedLogs.length === 0 ? (
          <div className="p-4 text-xs text-slate-500">No active automation failures.</div>
        ) : (
          <div className="divide-y divide-slate-100">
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

      {/* WhatsApp Batch Group Directory */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-4 py-3.5 border-b border-slate-100">
          <h3 className="text-sm font-semibold text-slate-900">WhatsApp Batch Group Directory</h3>
          <p className="text-xs text-slate-500">
            Configure group invite links mapped by Board, Class, Subject, Batch, and Group Name.
          </p>
        </div>

        <form onSubmit={handleSaveGroup} className="p-4 border-b border-slate-100 bg-slate-50/50 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-7 gap-3">
          <input
            type="text"
            required
            value={board}
            onChange={(e) => setBoard(e.target.value)}
            placeholder="Board (CBSE)"
            className="px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            required
            value={classGrade}
            onChange={(e) => setClassGrade(e.target.value)}
            placeholder="Class (10)"
            className="px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            required
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            placeholder="Subject (All/P/M/B)"
            className="px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            required
            value={batch}
            onChange={(e) => setBatch(e.target.value)}
            placeholder="Batch (26-27)"
            className="px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            value={groupName}
            onChange={(e) => setGroupName(e.target.value)}
            placeholder="Group Name"
            className="px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <input
            type="text"
            required
            value={jid}
            onChange={(e) => setJid(e.target.value)}
            placeholder="Group JID"
            className="px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
          />
          <div className="flex gap-2">
            <input
              type="url"
              required
              value={inviteLink}
              onChange={(e) => setInviteLink(e.target.value)}
              placeholder="Invite URL"
              className="flex-1 min-w-0 px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
            />
            <button
              type="submit"
              disabled={savingGroup}
              className="inline-flex items-center gap-1 px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shrink-0"
            >
              <Plus className="h-3.5 w-3.5" /> Save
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
                    <td className="px-4 py-2.5 font-mono text-xs text-indigo-600 truncate max-w-[220px]">
                      {g.group_invite_link}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <button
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
