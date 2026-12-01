import React, { useEffect, useState } from 'react';
import { Search, UserPlus, CheckCircle2, AlertCircle, Loader2, ChevronLeft, ChevronRight } from 'lucide-react';
import { apiFetch, formatDateIN } from '../api';
import { EnquiryItem } from '../types';

interface Props {
  token: string;
  onStartAdmission: (enquiry: EnquiryItem) => void;
}

const STATUSES = ['New', 'Follow-up', 'Interested', 'Not interested', 'Pending payment', 'Converted', 'Closed'];
const SUBJECT_OPTIONS = ['Mathematics', 'Science', 'Physics', 'Chemistry', 'Biology', 'English', 'Computer Science'];

export const Enquiries: React.FC<Props> = ({ token, onStartAdmission }) => {
  const [activeTab, setActiveTab] = useState<'form' | 'list'>('form');
  const [enquiries, setEnquiries] = useState<EnquiryItem[]>([]);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('All');
  const [sortBy, setSortBy] = useState<'newest' | 'oldest' | 'name'>('newest');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [submitting, setSubmitting] = useState(false);
  const [banner, setBanner] = useState<{ type: 'success' | 'info' | 'error'; text: string } | null>(null);

  const [form, setForm] = useState({
    student_name: '',
    parent_name: '',
    parent_phone: '',
    student_phone: '',
    class_grade: '10',
    board: 'CBSE',
    subjects: ['Mathematics', 'Science'],
    enquiry_source: 'walk_in',
    assigned_counselor: 'Admissions Desk',
    next_followup_at: new Date(Date.now() + 86400000).toISOString().slice(0, 10),
    notes: '',
    whatsapp_consent: false,
  });

  const load = async () => {
    const res = await apiFetch<{ enquiries: EnquiryItem[] }>(
      `/enquiries?status=${encodeURIComponent(statusFilter)}&q=${encodeURIComponent(search)}`,
      token
    );
    setEnquiries(res.enquiries);
  };

  useEffect(() => {
    load().catch(() => {});
  }, [statusFilter]);

  const toggleSubject = (sub: string) => {
    setForm((prev) => ({
      ...prev,
      subjects: prev.subjects.includes(sub)
        ? prev.subjects.filter((s) => s !== sub)
        : [...prev.subjects, sub],
    }));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setBanner(null);
    try {
      const webhookPath =
        form.enquiry_source === 'phone_call'
          ? 'enquiry-call'
          : form.enquiry_source === 'whatsapp'
          ? 'enquiry-msg'
          : 'enquiry-walkin';

      const res = await apiFetch<{ status_code: number; response: any }>('/demo/trigger-n8n', token, {
        method: 'POST',
        body: JSON.stringify({ webhook_path: webhookPath, payload: form }),
      });

      const out = res.response || {};
      if (res.status_code >= 400 || out.error) {
        throw new Error(out.message || 'Please check the student details and 10-digit Indian mobile number.');
      }
      if (out.duplicate) {
        setBanner({
          type: 'info',
          text: `Existing enquiry found for ${form.student_name}. Interaction history has been updated without creating a duplicate.`,
        });
      } else {
        setBanner({
          type: 'success',
          text: 'Enquiry registered successfully. The student has been added and a follow-up has been scheduled.',
        });
      }
      setForm({ ...form, student_name: '', parent_name: '', parent_phone: '', student_phone: '', notes: '', whatsapp_consent: false });
      await load();
    } catch (err: any) {
      setBanner({ type: 'error', text: err.message });
    } finally {
      setSubmitting(false);
    }
  };

  const handleStatusChange = async (id: string, newStatus: string) => {
    try {
      const res = await apiFetch<any>(`/enquiries/${id}/status`, token, {
        method: 'PATCH',
        body: JSON.stringify({ followup_status: newStatus }),
      });
      setBanner({ type: 'info', text: `Status updated to ${newStatus}. ${res.note || ''}` });
      await load();
    } catch (err: any) {
      setBanner({ type: 'error', text: err.message });
    }
  };

  const sorted = [...enquiries].sort((a, b) => {
    if (sortBy === 'name') return a.student_name.localeCompare(b.student_name);
    if (sortBy === 'oldest') return new Date(a.enquiry_date).getTime() - new Date(b.enquiry_date).getTime();
    return new Date(b.enquiry_date).getTime() - new Date(a.enquiry_date).getTime();
  });
  const totalPages = Math.max(1, Math.ceil(sorted.length / pageSize));
  const paged = sorted.slice((page - 1) * pageSize, page * pageSize);

  return (
    <div className="space-y-5">
      <div className="flex gap-2">
        <button
          onClick={() => setActiveTab('form')}
          className={`px-4 py-2 rounded-xl text-sm font-medium ${activeTab === 'form' ? 'bg-indigo-600 text-white' : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700'}`}
        >
          Register New Enquiry
        </button>
        <button
          onClick={() => setActiveTab('list')}
          className={`px-4 py-2 rounded-xl text-sm font-medium ${activeTab === 'list' ? 'bg-indigo-600 text-white' : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700'}`}
        >
          Enquiry Directory ({enquiries.length})
        </button>
      </div>

      {banner && (
        <div
          className={`p-4 rounded-xl flex items-start gap-3 text-sm ${
            banner.type === 'success'
              ? 'bg-emerald-50 text-emerald-800 border border-emerald-200'
              : banner.type === 'error'
              ? 'bg-rose-50 text-rose-800 border border-rose-200'
              : 'bg-blue-50 text-blue-800 border border-blue-200'
          }`}
        >
          {banner.type === 'error' ? <AlertCircle className="w-5 h-5 shrink-0" /> : <CheckCircle2 className="w-5 h-5 shrink-0" />}
          <span>{banner.text}</span>
        </div>
      )}

      {activeTab === 'form' && (
        <form
          onSubmit={handleSave}
          className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4"
        >
          <div className="flex items-center gap-2">
            <UserPlus className="w-5 h-5 text-indigo-600" />
            <h2 className="text-base font-semibold">Register New Student Enquiry</h2>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div>
              <label className="block text-xs font-medium mb-1">Student Name *</label>
              <input required value={form.student_name} onChange={(e) => setForm({ ...form, student_name: e.target.value })} placeholder="e.g. Aarav Kumar" className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Parent Name *</label>
              <input required value={form.parent_name} onChange={(e) => setForm({ ...form, parent_name: e.target.value })} placeholder="e.g. Rajesh Kumar" className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Parent Mobile (+91) *</label>
              <input required value={form.parent_phone} onChange={(e) => setForm({ ...form, parent_phone: e.target.value })} placeholder="10-digit mobile e.g. 9876543210" className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
            </div>

            <div>
              <label className="block text-xs font-medium mb-1">Class / Grade</label>
              <select value={form.class_grade} onChange={(e) => setForm({ ...form, class_grade: e.target.value })} className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm">
                {['9', '10', '11', '12'].map((c) => <option key={c} value={c}>Class {c}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Education Board</label>
              <select value={form.board} onChange={(e) => setForm({ ...form, board: e.target.value })} className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm">
                <option value="CBSE">CBSE</option>
                <option value="ISC">ISC</option>
                <option value="TN_State">TN State Board</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Enquiry Source</label>
              <select value={form.enquiry_source} onChange={(e) => setForm({ ...form, enquiry_source: e.target.value })} className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm">
                <option value="walk_in">Walk-In</option>
                <option value="phone_call">Phone Call</option>
                <option value="whatsapp">WhatsApp Message</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium mb-1">Student Mobile (Optional)</label>
              <input value={form.student_phone} onChange={(e) => setForm({ ...form, student_phone: e.target.value })} placeholder="Optional 10-digit mobile" className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Assigned Counselor</label>
              <select value={form.assigned_counselor} onChange={(e) => setForm({ ...form, assigned_counselor: e.target.value })} className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm">
                <option value="Admissions Desk">Admissions Desk</option>
                <option value="Senior Counselor">Senior Counselor</option>
                <option value="Academic Advisor">Academic Advisor</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Follow-up Date</label>
              <input type="date" value={form.next_followup_at} onChange={(e) => setForm({ ...form, next_followup_at: e.target.value })} className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium mb-1.5">Subjects</label>
            <div className="flex flex-wrap gap-2">
              {SUBJECT_OPTIONS.map((sub) => {
                const active = form.subjects.includes(sub);
                return (
                  <button
                    key={sub}
                    type="button"
                    onClick={() => toggleSubject(sub)}
                    className={`px-3 py-1 rounded-full text-xs border ${active ? 'bg-indigo-600 text-white border-indigo-600' : 'border-slate-200 dark:border-slate-700'}`}
                  >
                    {sub}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium mb-1">Notes</label>
            <input value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} placeholder="Optional counselor notes" className="w-full px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 pt-2">
            <label className="inline-flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300 cursor-pointer">
              <input type="checkbox" checked={form.whatsapp_consent} onChange={(e) => setForm({ ...form, whatsapp_consent: e.target.checked })} className="rounded border-slate-300 text-indigo-600" />
              Parent explicitly consented to WhatsApp updates
            </label>
            <button type="submit" disabled={submitting} className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium shadow-sm disabled:opacity-50">
              {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
              Save Enquiry
            </button>
          </div>
        </form>
      )}

      {activeTab === 'list' && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-semibold text-base">Operational Enquiries ({sorted.length})</h3>
            <div className="flex flex-wrap gap-2">
              <div className="relative">
                <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                <input value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder="Search student or parent..." className="pl-9 pr-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm" />
              </div>
              <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} className="px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm">
                <option value="All">All Statuses</option>
                {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
              <select value={sortBy} onChange={(e) => setSortBy(e.target.value as any)} className="px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm">
                <option value="newest">Newest First</option>
                <option value="oldest">Oldest First</option>
                <option value="name">Student Name</option>
              </select>
            </div>
          </div>

          {paged.length === 0 ? (
            <p className="text-sm text-slate-500 py-8 text-center">No operational enquiries yet.</p>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-sm text-left">
                  <thead className="text-xs uppercase text-slate-500 border-b border-slate-200 dark:border-slate-800">
                    <tr>
                      <th className="py-3 pr-4">Student</th>
                      <th className="py-3 pr-4">Parent & Contact</th>
                      <th className="py-3 pr-4">Class / Board</th>
                      <th className="py-3 pr-4">Status</th>
                      <th className="py-3 pr-4">Date</th>
                      <th className="py-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {paged.map((eq) => (
                      <tr key={eq.id}>
                        <td className="py-3 pr-4 font-medium">{eq.student_name}</td>
                        <td className="py-3 pr-4">
                          <div>{eq.parent_name}</div>
                          <div className="text-xs text-slate-500">{eq.parent_phone_masked || eq.parent_phone}</div>
                        </td>
                        <td className="py-3 pr-4">Class {eq.class_grade} • {eq.board}</td>
                        <td className="py-3 pr-4">
                          <select value={eq.followup_status} onChange={(e) => handleStatusChange(eq.id, e.target.value)} className="px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-xs font-medium">
                            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                          </select>
                        </td>
                        <td className="py-3 pr-4 text-xs text-slate-500">{formatDateIN(eq.enquiry_date)}</td>
                        <td className="py-3 text-right">
                          {eq.followup_status !== 'Converted' && (
                            <button onClick={() => onStartAdmission(eq)} className="px-3 py-1.5 rounded-lg bg-indigo-50 text-indigo-700 hover:bg-indigo-100 text-xs font-medium">
                              Confirm Admission
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex items-center justify-between pt-2 text-xs text-slate-500">
                <span>Page {page} of {totalPages}</span>
                <div className="flex gap-2">
                  <button disabled={page <= 1} onClick={() => setPage(page - 1)} className="p-1.5 rounded-lg border disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
                  <button disabled={page >= totalPages} onClick={() => setPage(page + 1)} className="p-1.5 rounded-lg border disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
};
