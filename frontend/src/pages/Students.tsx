import React, { useEffect, useState } from 'react';
import { CheckCircle2, ChevronLeft, ChevronRight, MessageSquare, RefreshCw, Search, Users } from 'lucide-react';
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
  const [academicYear, setAcademicYear] = useState('All');
  const [pendingConsentCount, setPendingConsentCount] = useState(0);
  const [selectedIas, setSelectedIas] = useState<string[]>([]);
  const [bulkSource, setBulkSource] = useState('Written Admission Form');
  const [bulkDate, setBulkDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [bulkSaving, setBulkSaving] = useState(false);
  const [bulkMsg, setBulkMsg] = useState<string | null>(null);
  const [filterOpts, setFilterOpts] = useState<{ boards: string[]; classes: string[]; academic_years: string[] }>({
    boards: [],
    classes: [],
    academic_years: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const canManageConsent = user.role === 'admin' || user.role === 'counselor';

  const load = async (targetPage = page, silent = false) => {
    if (!silent) setLoading(true);
    if (!silent) setError(null);
    try {
      const params = new URLSearchParams({
        page: String(targetPage),
        page_size: String(pageSize),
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
      setPendingConsentCount(res.pending_consent_count || 0);
      if (silent) {
        const selectableSet = new Set(
          nextItems
            .filter((s) => !s.is_historical_student && !s.whatsapp_opt_out && !s.whatsapp_consent)
            .map((s) => s.ia_number)
        );
        setSelectedIas((prev) => prev.filter((id) => selectableSet.has(id)));
      } else {
        setSelectedIas([]);
      }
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
  }, [board, classGrade, paymentStatus, consentStatus, academicYear]);

  useAutoRefresh(() => load(page, true), 15000, Boolean(user?.token));

  const selectablePending = items.filter(
    (s) => !s.is_historical_student && !s.whatsapp_opt_out && !s.whatsapp_consent
  );

  const toggleSelect = (iaNumber: string) => {
    setSelectedIas((prev) =>
      prev.includes(iaNumber) ? prev.filter((id) => id !== iaNumber) : [...prev, iaNumber]
    );
  };

  const toggleSelectAllPending = () => {
    const pendingIds = selectablePending.map((s) => s.ia_number);
    const allSelected = pendingIds.length > 0 && pendingIds.every((id) => selectedIas.includes(id));
    setSelectedIas(allSelected ? [] : pendingIds);
  };

  const runBulkConsent = async (targetIds: string[]) => {
    if (!targetIds.length || !bulkSource.trim() || !bulkDate) return;
    setBulkSaving(true);
    setBulkMsg(null);
    setError(null);
    try {
      const res = await apiFetch('/students/bulk-whatsapp-consent', user.token, {
        method: 'POST',
        body: JSON.stringify({
          ia_numbers: targetIds,
          consent_granted: true,
          consent_date: bulkDate,
          consent_source: bulkSource.trim(),
        }),
      });
      const parts = [
        `Confirmed ${res.confirmed || 0} student(s)`,
        `dispatched ${res.dispatched || 0} pending payment PDF(s)`,
      ];
      if (res.skipped_opted_out > 0) parts.push(`skipped ${res.skipped_opted_out} opted-out`);
      if (res.blocked_historical > 0) parts.push(`blocked ${res.blocked_historical} historical`);
      setBulkMsg(parts.join(' · '));
      await load(page);
    } catch (err: any) {
      setError(err?.message || 'Failed to confirm WhatsApp consent.');
    } finally {
      setBulkSaving(false);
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
        <div className="flex items-center gap-2">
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
          aria-label="Filter by WhatsApp consent"
          className="px-3 py-2 text-xs sm:text-sm border border-slate-300 rounded-lg bg-white"
        >
          <option value="All">All Consent Status</option>
          <option value="pending">Pending Consent</option>
          <option value="granted">Consent Granted</option>
          <option value="opted_out">Opted Out</option>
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

      {canManageConsent && (pendingConsentCount > 0 || selectedIas.length > 0) && (
        <div className="bg-indigo-50 border border-indigo-200 rounded-xl p-3 sm:p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div className="space-y-0.5">
            <div className="text-xs sm:text-sm font-semibold text-indigo-950 flex items-center gap-1.5">
              <MessageSquare className="h-4 w-4 text-indigo-600" />
              {pendingConsentCount} paid student(s) awaiting WhatsApp consent confirmation
            </div>
            <div className="text-xs text-indigo-800">
              Confirm in-person parent consent once here to immediately send held payment PDFs without opening individual profiles.
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {pendingConsentCount > 0 && consentStatus !== 'pending' && (
              <button
                type="button"
                onClick={() => setConsentStatus('pending')}
                className="px-2.5 py-1.5 rounded-lg bg-white border border-indigo-300 text-indigo-700 hover:bg-indigo-100 text-xs font-semibold"
              >
                Show Pending ({pendingConsentCount})
              </button>
            )}
            {selectablePending.length > 0 && (
              <button
                type="button"
                onClick={toggleSelectAllPending}
                className="px-2.5 py-1.5 rounded-lg bg-white border border-indigo-300 text-indigo-700 hover:bg-indigo-100 text-xs font-semibold"
              >
                {selectablePending.every((s) => selectedIas.includes(s.ia_number))
                  ? 'Clear Selection'
                  : `Select All Pending (${selectablePending.length})`}
              </button>
            )}
            <input
              type="text"
              value={bulkSource}
              onChange={(e) => setBulkSource(e.target.value)}
              aria-label="Bulk consent source"
              placeholder="Consent source"
              className="px-2.5 py-1.5 text-xs border border-indigo-200 rounded-lg bg-white w-44"
            />
            <input
              type="date"
              value={bulkDate}
              onChange={(e) => setBulkDate(e.target.value)}
              aria-label="Bulk consent date"
              className="px-2.5 py-1.5 text-xs border border-indigo-200 rounded-lg bg-white"
            />
            <button
              type="button"
              disabled={bulkSaving || selectedIas.length === 0}
              onClick={() => runBulkConsent(selectedIas)}
              className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-xs font-semibold"
            >
              {bulkSaving
                ? 'Confirming...'
                : `Confirm Consent & Send PDFs (${selectedIas.length})`}
            </button>
          </div>
        </div>
      )}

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
                {canManageConsent && (
                  <th className="pl-4 pr-2 py-3 w-8">
                    <input
                      type="checkbox"
                      aria-label="Select all pending consent students"
                      checked={
                        selectablePending.length > 0 &&
                        selectablePending.every((s) => selectedIas.includes(s.ia_number))
                      }
                      disabled={selectablePending.length === 0}
                      onChange={toggleSelectAllPending}
                      className="rounded border-slate-300 text-indigo-600"
                    />
                  </th>
                )}
                <th className="px-4 py-3">Roll No</th>
                <th className="px-4 py-3">Student</th>
                <th className="px-4 py-3">Board / Class / Subjects</th>
                <th className="px-4 py-3 text-right">Paid / Total</th>
                <th className="px-4 py-3 text-right">Pending</th>
                <th className="px-4 py-3">Next Due</th>
                <th className="px-4 py-3">Receipt & WhatsApp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {loading ? (
                <tr>
                  <td colSpan={canManageConsent ? 8 : 7} className="px-4 py-10 text-center text-xs text-slate-500">
                    Loading students...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={canManageConsent ? 8 : 7} className="px-4 py-10 text-center text-xs text-slate-500">
                    No matching students found.
                  </td>
                </tr>
              ) : (
                items.map((s) => {
                  const isEligibleForConsentConfirm =
                    !s.is_historical_student && !s.whatsapp_opt_out && !s.whatsapp_consent;
                  return (
                  <tr
                    key={s.ia_number}
                    onClick={() => onSelectStudent(s.ia_number)}
                    className="hover:bg-indigo-50/40 cursor-pointer transition-colors"
                  >
                    {canManageConsent && (
                      <td className="pl-4 pr-2 py-3" onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          aria-label={`Select ${s.student_name}`}
                          disabled={!isEligibleForConsentConfirm}
                          checked={selectedIas.includes(s.ia_number)}
                          onChange={() => toggleSelect(s.ia_number)}
                          className="rounded border-slate-300 text-indigo-600 disabled:opacity-30"
                        />
                      </td>
                    )}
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
                            PDF: {s.whatsapp_pdf_status || s.whatsapp_invite_status || 'Consented'}
                          </span>
                        ) : (
                          <>
                            <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 text-[11px] font-medium">
                              Consent Pending
                            </span>
                            {canManageConsent && !s.is_historical_student && (
                              <button
                                type="button"
                                disabled={bulkSaving}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  runBulkConsent([s.ia_number]);
                                }}
                                className="px-2 py-0.5 rounded-full bg-indigo-600 hover:bg-indigo-700 text-white text-[11px] font-semibold"
                              >
                                Confirm & Send PDF
                              </button>
                            )}
                          </>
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
                  </tr>
                  );
                })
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
    </div>
  );
}
