import React, { useEffect, useState } from 'react';
import {
  Archive,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  Users,
} from 'lucide-react';
import { apiFetch, formatDateIN, formatINR } from '../api';
import { useAutoRefresh } from '../hooks/useAutoRefresh';
import { AuthUser, StudentRow } from '../types';

interface StudentsProps {
  user: AuthUser;
  onSelectStudent: (iaNumber: string) => void;
}

export default function Students({ user, onSelectStudent }: StudentsProps) {
  const [items, setItems] = useState<StudentRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(20);
  const [q, setQ] = useState('');
  const [board, setBoard] = useState('All');
  const [classGrade, setClassGrade] = useState('All');
  const [paymentStatus, setPaymentStatus] = useState('All');
  const [consentStatus, setConsentStatus] = useState('All');
  const [archivedView, setArchivedView] = useState<'active' | 'archived'>('active');
  const [archivedCount, setArchivedCount] = useState(0);
  const [academicYear, setAcademicYear] = useState('All');
  const [bulkMsg, setBulkMsg] = useState<string | null>(null);
  const [confirmTarget, setConfirmTarget] = useState<{ mode: 'remove' | 'restore'; student: StudentRow } | null>(null);
  const [archiveReason, setArchiveReason] = useState('Removed by administrator');
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [filterOpts, setFilterOpts] = useState<{ boards: string[]; classes: string[]; academic_years: string[] }>({
    boards: [],
    classes: [],
    academic_years: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const isAdmin = user.role === 'admin';

  const load = async (targetPage = page, silent = false) => {
    if (!silent) setLoading(true);
    if (!silent) setError(null);
    try {
      const params = new URLSearchParams({
        page: String(targetPage),
        page_size: String(pageSize),
        archived: archivedView,
      });
      if (q.trim()) params.set('q', q.trim());
      if (board !== 'All') params.set('board', board);
      if (classGrade !== 'All') params.set('class_grade', classGrade);
      if (paymentStatus !== 'All') params.set('payment_status', paymentStatus);
      if (consentStatus !== 'All') params.set('consent_status', consentStatus);
      if (academicYear !== 'All') params.set('academic_year', academicYear);

      const res = await apiFetch(`/students?${params.toString()}`, user.token);
      const nextItems: StudentRow[] = res.items || [];
      setItems(nextItems);
      setTotal(res.total || 0);
      setArchivedCount(res.archived_count || 0);
      if (res.filters) setFilterOpts(res.filters);
      setError(null);
    } catch (err: any) {
      if (!silent) {
        setError(err?.message || 'Failed to load students.');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    load(1, false);
    setPage(1);
  }, [board, classGrade, paymentStatus, consentStatus, academicYear, archivedView]);

  useAutoRefresh(() => load(page, true), 15000, Boolean(user?.token));

  const handleConfirmArchiveAction = async () => {
    if (!confirmTarget) return;
    setArchiveBusy(true);
    setError(null);
    setBulkMsg(null);
    try {
      const ia = confirmTarget.student.ia_number;
      if (confirmTarget.mode === 'remove') {
        await apiFetch(`/students/${encodeURIComponent(ia)}/remove`, user.token, {
          method: 'POST',
          body: JSON.stringify({ reason: archiveReason.trim() || 'Removed by administrator' }),
        });
        setBulkMsg(`Removed ${confirmTarget.student.student_name} (${ia}) from active dashboard. Payment history & audit records preserved.`);
      } else {
        await apiFetch(`/students/${encodeURIComponent(ia)}/restore`, user.token, {
          method: 'POST',
        });
        setBulkMsg(`Restored ${confirmTarget.student.student_name} (${ia}) to active students.`);
      }
      setConfirmTarget(null);
      await load(page, false);
    } catch (err: any) {
      setError(err?.message || 'Failed to update student archive status.');
    } finally {
      setArchiveBusy(false);
    }
  };

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    load(1);
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <Users className="h-5 w-5 text-indigo-600" />
            Paid & Enrolled Students
          </h2>
          <p className="text-xs text-slate-500">
            Students appear automatically after their first positive payment in GenieCampus.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setArchivedView('active')}
              className={`px-2.5 py-1 rounded-md font-medium ${
                archivedView === 'active' ? 'bg-indigo-600 text-white' : 'text-slate-600 hover:bg-slate-50'
              }`}
            >
              Active Students
            </button>
            <button
              type="button"
              onClick={() => setArchivedView('archived')}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md font-medium ${
                archivedView === 'archived' ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-50'
              }`}
            >
              <Archive className="h-3 w-3" />
              Removed ({archivedCount})
            </button>
          </div>
          <span className="text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-2 py-1 font-medium">
            Auto-refresh: 15s
          </span>
          <span className="text-xs text-slate-500 font-medium">{total} student(s)</span>
          <button
            type="button"
            onClick={() => load(page, false)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-xs font-medium text-slate-700"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Search & Filters */}
      <form
        onSubmit={handleSearch}
        className="bg-white rounded-xl border border-slate-200 p-3 sm:p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-7 gap-3"
      >
        <div className="lg:col-span-2 relative">
          <Search className="h-4 w-4 text-slate-400 absolute left-3 top-2.5" />
          <input
            type="text"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search name, roll no, parent..."
            className="w-full pl-9 pr-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>

        <select
          value={board}
          onChange={(e) => setBoard(e.target.value)}
          className="px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg bg-white"
        >
          <option value="All">All Boards</option>
          {filterOpts.boards.map((b) => (
            <option key={b} value={b}>{b}</option>
          ))}
        </select>

        <select
          value={classGrade}
          onChange={(e) => setClassGrade(e.target.value)}
          className="px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg bg-white"
        >
          <option value="All">All Classes</option>
          {filterOpts.classes.map((c) => (
            <option key={c} value={c}>Class {c}</option>
          ))}
        </select>

        <select
          value={paymentStatus}
          onChange={(e) => setPaymentStatus(e.target.value)}
          className="px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg bg-white"
        >
          <option value="All">All Payment Status</option>
          <option value="Paid">Fully Paid</option>
          <option value="Partial">Partially Paid</option>
          <option value="Unpaid">Unpaid</option>
        </select>

        <select
          value={consentStatus}
          onChange={(e) => setConsentStatus(e.target.value)}
          aria-label="Filter by WhatsApp permission"
          className="px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg bg-white"
        >
          <option value="All">All WhatsApp Status</option>
          <option value="granted">Policy Authorized</option>
          <option value="pending">Held (Policy / Phone)</option>
          <option value="opted_out">Declined / Opted Out</option>
        </select>

        <div className="flex gap-2">
          <select
            value={academicYear}
            onChange={(e) => setAcademicYear(e.target.value)}
            className="flex-1 px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg bg-white"
          >
            <option value="All">All Years</option>
            {filterOpts.academic_years.map((y) => (
              <option key={y} value={y}>{y}</option>
            ))}
          </select>
          <button
            type="submit"
            className="px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shrink-0"
          >
            Search
          </button>
        </div>
      </form>

      {bulkMsg && (
        <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-3 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
          <span>{bulkMsg}</span>
        </div>
      )}

      {error && (
        <div className="bg-rose-50 border border-rose-200 rounded-xl p-3 text-xs text-rose-700">{error}</div>
      )}

      {/* Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                <th className="px-4 py-3">Roll No</th>
                <th className="px-4 py-3">Student</th>
                <th className="px-4 py-3">Board / Class / Subjects</th>
                <th className="px-4 py-3 text-right">Paid / Total</th>
                <th className="px-4 py-3 text-right">Pending</th>
                <th className="px-4 py-3">Next Due</th>
                <th className="px-4 py-3">Receipt & WhatsApp</th>
                {isAdmin && <th className="px-4 py-3 text-right">Actions</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {loading ? (
                <tr>
                  <td colSpan={isAdmin ? 8 : 7} className="px-4 py-10 text-center text-xs text-slate-500">
                    Loading students...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={isAdmin ? 8 : 7} className="px-4 py-10 text-center text-xs text-slate-500">
                    {archivedView === 'archived' ? 'No removed students found.' : 'No matching students found.'}
                  </td>
                </tr>
              ) : (
                items.map((s) => (
                  <tr
                    key={s.ia_number}
                    onClick={() => onSelectStudent(s.ia_number)}
                    className="hover:bg-indigo-50/40 cursor-pointer transition-colors"
                  >
                    <td className="px-4 py-3 font-mono text-xs font-semibold text-indigo-700 whitespace-nowrap">
                      <div>{s.ia_number}</div>
                      <span
                        className={`mt-1 inline-block px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                          s.is_historical_student
                            ? 'bg-slate-100 text-slate-600'
                            : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                        }`}
                      >
                        {s.eligibility_label || (s.is_historical_student ? 'Historical Student' : 'New Eligible Admission')}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-900">{s.student_name}</div>
                      <div className="text-xs text-slate-500">
                        {s.parent_name} · {s.parent_phone_masked}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="text-xs font-medium text-slate-800">
                        {s.board} · Class {s.class_grade}
                      </div>
                      <div className="text-xs text-slate-500 truncate max-w-[220px]">
                        {s.subjects || '—'} {s.academic_year ? `(${s.academic_year})` : ''}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap">
                      <div className="font-semibold text-emerald-700">{formatINR(s.paid_amount)}</div>
                      <div className="text-xs text-slate-500">of {formatINR(s.agreed_fee)}</div>
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap">
                      <span
                        className={`font-semibold ${
                          s.balance_fee <= 0 ? 'text-emerald-600' : 'text-amber-700'
                        }`}
                      >
                        {formatINR(s.balance_fee)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600 whitespace-nowrap">
                      {s.balance_fee <= 0 ? (
                        <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-700 font-semibold text-[11px]">
                          Paid
                        </span>
                      ) : (
                        formatDateIN(s.next_due_date)
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1.5">
                        {s.documind_receipt_no ? (
                          <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                            {s.documind_receipt_no}
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 text-[11px] font-medium">
                            Receipt pending
                          </span>
                        )}
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                            s.contact_sync_status === 'synced' || s.contact_sync_status === 'Saved to Google Contacts'
                              ? 'bg-sky-50 text-sky-700 border border-sky-200'
                              : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          Contact: {s.contact_sync_status || 'pending'}
                        </span>
                        {s.whatsapp_opt_out ? (
                          <span className="px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200 text-[11px] font-medium">
                            WhatsApp: Opted Out
                          </span>
                        ) : s.whatsapp_consent ? (
                          <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                            PDF: {s.whatsapp_pdf_status || s.whatsapp_invite_status || 'Authorized'}
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 text-[11px] font-medium">
                            Held: Check Policy / Phone
                          </span>
                        )}
                        {s.whatsapp_group_invite_status === 'pending_group_configuration' ? (
                          <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 border border-slate-200 text-[11px] font-medium">
                            Group Link Needed
                          </span>
                        ) : s.whatsapp_group_invite_status ? (
                          <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                            Group: {s.whatsapp_group_invite_status}
                          </span>
                        ) : null}
                      </div>
                    </td>
                    {isAdmin && (
                      <td className="px-4 py-3 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                        {!s.is_historical_student && (
                          s.is_archived ? (
                            <button
                              type="button"
                              onClick={() => setConfirmTarget({ mode: 'restore', student: s })}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 text-xs font-semibold"
                            >
                              <RotateCcw className="h-3.5 w-3.5" />
                              Restore Student
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                setArchiveReason('Removed by administrator');
                                setConfirmTarget({ mode: 'remove', student: s });
                              }}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-xs font-semibold"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              Remove Student
                            </button>
                          )
                        )}
                      </td>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        <div className="px-4 py-3 border-t border-slate-100 flex items-center justify-between text-xs text-slate-600">
          <span>
            Page {page} of {totalPages}
          </span>
          <div className="flex items-center gap-2">
            <button
              disabled={page <= 1}
              onClick={() => {
                const next = page - 1;
                setPage(next);
                load(next);
              }}
              className="p-1.5 rounded-lg border border-slate-200 disabled:opacity-40 hover:bg-slate-50"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <button
              disabled={page >= totalPages}
              onClick={() => {
                const next = page + 1;
                setPage(next);
                load(next);
              }}
              className="p-1.5 rounded-lg border border-slate-200 disabled:opacity-40 hover:bg-slate-50"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      </div>

      {/* Confirmation Dialog for Remove / Restore */}
      {confirmTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-md w-full p-5 space-y-4">
            <h3 className="text-base font-bold text-slate-900">
              {confirmTarget.mode === 'remove' ? 'Confirm Remove Student' : 'Confirm Restore Student'}
            </h3>
            <p className="text-xs sm:text-sm text-slate-600">
              {confirmTarget.mode === 'remove' ? (
                <>
                  Remove <span className="font-semibold text-slate-900">{confirmTarget.student.student_name}</span> (
                  <span className="font-mono">{confirmTarget.student.ia_number}</span>) from the active dashboard? Future
                  GenieCampus polling, documents, contact sync, and pending WhatsApp jobs will stop immediately while
                  preserving payment history, generated PDFs, existing Google Contacts, and audit logs.
                </>
              ) : (
                <>
                  Restore <span className="font-semibold text-slate-900">{confirmTarget.student.student_name}</span> (
                  <span className="font-mono">{confirmTarget.student.ia_number}</span>) back to the active dashboard?
                </>
              )}
            </p>
            {confirmTarget.mode === 'remove' && (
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
                onClick={() => setConfirmTarget(null)}
                className="px-3.5 py-2 rounded-lg border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={archiveBusy}
                onClick={handleConfirmArchiveAction}
                className={`px-3.5 py-2 rounded-lg text-xs font-semibold text-white disabled:opacity-50 ${
                  confirmTarget.mode === 'remove'
                    ? 'bg-rose-600 hover:bg-rose-700'
                    : 'bg-emerald-600 hover:bg-emerald-700'
                }`}
              >
                {archiveBusy
                  ? 'Processing...'
                  : confirmTarget.mode === 'remove'
                  ? 'Confirm Remove'
                  : 'Confirm Restore'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
