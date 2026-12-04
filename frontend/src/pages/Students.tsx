import React, { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Search, Users } from 'lucide-react';
import { apiFetch, formatDateIN, formatINR } from '../api';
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
  const [academicYear, setAcademicYear] = useState('All');
  const [filterOpts, setFilterOpts] = useState<{ boards: string[]; classes: string[]; academic_years: string[] }>({
    boards: [],
    classes: [],
    academic_years: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = async (targetPage = page) => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        page: String(targetPage),
        page_size: String(pageSize),
      });
      if (q.trim()) params.set('q', q.trim());
      if (board !== 'All') params.set('board', board);
      if (classGrade !== 'All') params.set('class_grade', classGrade);
      if (paymentStatus !== 'All') params.set('payment_status', paymentStatus);
      if (academicYear !== 'All') params.set('academic_year', academicYear);

      const res = await apiFetch(`/students?${params.toString()}`, user.token);
      setItems(res.items || []);
      setTotal(res.total || 0);
      if (res.filters) setFilterOpts(res.filters);
    } catch (err: any) {
      setError(err?.message || 'Failed to load students.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load(1);
    setPage(1);
  }, [board, classGrade, paymentStatus, academicYear]);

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
        <div className="text-xs text-slate-500 font-medium">{total} student(s)</div>
      </div>

      {/* Search & Filters */}
      <form
        onSubmit={handleSearch}
        className="bg-white rounded-xl border border-slate-200 p-3 sm:p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3"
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
                <th className="px-4 py-3">Receipt & Sync</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {loading ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-xs text-slate-500">
                    Loading students...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-xs text-slate-500">
                    No matching students found.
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
                            s.contact_sync_status === 'synced'
                              ? 'bg-sky-50 text-sky-700 border border-sky-200'
                              : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          Contact: {s.contact_sync_status || 'pending'}
                        </span>
                      </div>
                    </td>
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
    </div>
  );
}
