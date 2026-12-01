import React, { useEffect, useState } from 'react';
import { Search, ArrowLeft, CreditCard, ExternalLink } from 'lucide-react';
import { apiFetch, formatDateIN, formatINR, formatIST } from '../api';
import { AutomationTracker } from '../components/AutomationTracker';
import { StudentRow, UserRole } from '../types';

interface Props {
  token: string;
  role: UserRole;
  students: StudentRow[];
  selectedIa: string | null;
  onSelectIa: (ia: string | null) => void;
  onRecordPayment: (ia: string) => void;
}

export const Students: React.FC<Props> = ({ token, role, students, selectedIa, onSelectIa, onRecordPayment }) => {
  const [search, setSearch] = useState('');
  const [boardFilter, setBoardFilter] = useState('All');
  const [profile, setProfile] = useState<any>(null);

  useEffect(() => {
    if (!selectedIa) {
      setProfile(null);
      return;
    }
    apiFetch(`/students/${encodeURIComponent(selectedIa)}`, token)
      .then(setProfile)
      .catch(() => setProfile(null));
  }, [selectedIa, token]);

  if (selectedIa && profile) {
    const s = profile.student;
    return (
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            onClick={() => onSelectIa(null)}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 text-sm font-medium"
          >
            <ArrowLeft className="w-4 h-4" /> Back to Students
          </button>
          {(role === 'admin' || role === 'accountant') && Number(s.balance_fee) > 0 && (
            <button
              onClick={() => onRecordPayment(s.ia_number)}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-indigo-600 text-white text-sm font-medium"
            >
              <CreditCard className="w-4 h-4" /> Record Payment
            </button>
          )}
        </div>

        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm">
          <div className="flex flex-wrap justify-between gap-4 border-b border-slate-200 dark:border-slate-800 pb-4 mb-4">
            <div>
              <h2 className="text-xl font-bold">{s.student_name}</h2>
              <p className="text-sm text-slate-500">
                Admission ID: <span className="font-semibold text-indigo-600">{s.ia_number}</span> • Class {s.class_grade} {s.board}
              </p>
            </div>
            <div className="text-right">
              <div className="text-xs text-slate-500">Onboarding Status</div>
              <span className="inline-block px-3 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-700 mt-1">
                {s.onboarding_status}
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
            <div><span className="text-slate-500">Parent Name:</span> <strong>{s.parent_name}</strong></div>
            <div><span className="text-slate-500">Parent Contact:</span> <strong>{s.parent_phone_masked}</strong></div>
            <div><span className="text-slate-500">Admission Date:</span> <strong>{formatDateIN(s.admission_date)}</strong></div>
            <div><span className="text-slate-500">Agreed Fee:</span> <strong>{formatINR(s.agreed_fee)}</strong></div>
            <div><span className="text-slate-500">Total Paid:</span> <strong className="text-emerald-600">{formatINR(s.paid_amount)}</strong></div>
            <div><span className="text-slate-500">Remaining Balance:</span> <strong className="text-amber-600">{formatINR(s.balance_fee)}</strong></div>
          </div>
          {profile.batch_group?.group_invite_link && (
            <div className="mt-4 pt-4 border-t border-slate-100 dark:border-slate-800 text-xs flex items-center gap-2 text-slate-600">
              Batch WhatsApp Group:
              <a href={profile.batch_group.group_invite_link} target="_blank" rel="noreferrer" className="text-indigo-600 inline-flex items-center gap-1 underline">
                Invite Link <ExternalLink className="w-3 h-3" />
              </a>
            </div>
          )}
        </div>

        <AutomationTracker iaNumber={s.ia_number} token={token} />

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
            <h3 className="font-semibold text-sm mb-3">Payment & Invoice History</h3>
            {profile.payments.length === 0 ? (
              <p className="text-sm text-slate-500">No payments recorded.</p>
            ) : (
              <div className="divide-y divide-slate-100 dark:divide-slate-800 text-sm">
                {profile.payments.map((p: any) => (
                  <div key={p.id} className="py-2.5 flex justify-between">
                    <div>
                      <div className="font-medium">Installment #{p.installment_no} ({p.payment_method})</div>
                      <div className="text-xs text-slate-500">Ref: {p.transaction_ref} • {formatIST(p.payment_date)}</div>
                    </div>
                    <div className="text-right">
                      <div className="font-semibold text-emerald-600">{formatINR(p.amount)}</div>
                      <div className="text-xs text-slate-500">{p.gimbooks_invoice_no || 'Pending'}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
            <h3 className="font-semibold text-sm mb-3">WhatsApp Communication History</h3>
            {profile.whatsapp_messages.length === 0 ? (
              <p className="text-sm text-slate-500">No WhatsApp messages recorded.</p>
            ) : (
              <div className="divide-y divide-slate-100 dark:divide-slate-800 text-sm">
                {profile.whatsapp_messages.map((m: any) => (
                  <div key={m.id} className="py-2.5 flex justify-between">
                    <div>
                      <div className="font-medium">{m.template_name.replace(/_/g, ' ')}</div>
                      <div className="text-xs text-slate-500">{formatIST(m.created_at)}</div>
                    </div>
                    <span className="px-2.5 py-0.5 h-fit rounded-full text-xs bg-purple-100 text-purple-700">
                      {m.status === 'sent' ? 'Simulated' : m.status}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  const filtered = students.filter((s) => {
    const q = search.toLowerCase();
    const matchSearch =
      !q ||
      s.ia_number.toLowerCase().includes(q) ||
      s.student_name.toLowerCase().includes(q) ||
      s.parent_name.toLowerCase().includes(q);
    const matchBoard = boardFilter === 'All' || s.board === boardFilter;
    return matchSearch && matchBoard;
  });

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">Confirmed Students ({filtered.length})</h2>
        <div className="flex gap-2">
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search IA number or name..."
              className="pl-9 pr-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
            />
          </div>
          <select
            value={boardFilter}
            onChange={(e) => setBoardFilter(e.target.value)}
            className="px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
          >
            <option value="All">All Boards</option>
            <option value="CBSE">CBSE</option>
            <option value="ISC">ISC</option>
            <option value="TN_State">TN State Board</option>
          </select>
        </div>
      </div>

      {filtered.length === 0 ? (
        <p className="text-sm text-slate-500 py-8 text-center">No students found.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-500 border-b border-slate-200 dark:border-slate-800">
              <tr>
                <th className="py-3 pr-4">IA Number</th>
                <th className="py-3 pr-4">Student & Parent</th>
                <th className="py-3 pr-4">Class / Board</th>
                <th className="py-3 pr-4">Agreed</th>
                <th className="py-3 pr-4">Paid</th>
                <th className="py-3 pr-4">Balance</th>
                <th className="py-3 pr-4">Status</th>
                <th className="py-3 text-right">Profile</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {filtered.map((s) => (
                <tr key={s.ia_number}>
                  <td className="py-3 pr-4 font-mono font-medium text-indigo-600">{s.ia_number}</td>
                  <td className="py-3 pr-4">
                    <div className="font-medium">{s.student_name}</div>
                    <div className="text-xs text-slate-500">{s.parent_name}</div>
                  </td>
                  <td className="py-3 pr-4">Class {s.class_grade} • {s.board}</td>
                  <td className="py-3 pr-4">{formatINR(s.agreed_fee)}</td>
                  <td className="py-3 pr-4 text-emerald-600 font-medium">{formatINR(s.paid_amount)}</td>
                  <td className="py-3 pr-4 text-amber-600 font-medium">{formatINR(s.balance_fee)}</td>
                  <td className="py-3 pr-4">{s.payment_status}</td>
                  <td className="py-3 text-right">
                    <button
                      onClick={() => onSelectIa(s.ia_number)}
                      className="px-3 py-1.5 rounded-lg bg-indigo-50 text-indigo-700 hover:bg-indigo-100 text-xs font-medium"
                    >
                      Open Profile
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
