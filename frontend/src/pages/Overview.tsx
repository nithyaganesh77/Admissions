import React, { useEffect, useState } from 'react';
import {
  UserPlus, GraduationCap, CreditCard, AlertCircle, CalendarClock,
  TrendingUp, IndianRupee, Users, FileWarning, ArrowRight, CheckSquare, HelpCircle
} from 'lucide-react';
import {
  ResponsiveContainer, BarChart, Bar, XAxis, YAxis, Tooltip, CartesianGrid, LabelList
} from 'recharts';
import { apiFetch, formatDateIN, formatINR } from '../api';
import { NavSection, StudentRow, UserRole } from '../types';

interface OverviewProps {
  data: any;
  role: UserRole;
  period: 'monthly' | 'yearly';
  onChangePeriod: (p: 'monthly' | 'yearly') => void;
  onNavigate: (s: NavSection) => void;
  onOpenStudent: (ia: string) => void;
}

export const Overview: React.FC<OverviewProps> = ({ data, role, period, onChangePeriod, onNavigate, onOpenStudent }) => {
  const [showGuide, setShowGuide] = useState(false);
  const [gcStatus, setGcStatus] = useState<any | null>(null);
  const m = data?.metrics || {};
  const tasks = data?.todays_tasks || {};
  const charts = data?.charts || { monthly: [], funnel: [] };
  const students: StudentRow[] = data?.students || [];

  useEffect(() => {
    const token = localStorage.getItem('ia_token') || '';
    if (!token) return;
    apiFetch<any>('/integrations/geniecampus/status', token)
      .then((res) => setGcStatus(res))
      .catch(() => {});
  }, []);

  const kpis: { label: string; value: any; sub: string; icon: any; color: string; target: NavSection }[] = [
    { label: 'Total Enquiries', value: m.total_enquiries ?? 0, sub: `${m.todays_enquiries ?? 0} today`, icon: UserPlus, color: 'text-indigo-600 bg-indigo-50 dark:bg-indigo-950/60', target: 'enquiries' },
    { label: 'Confirmed Admissions', value: m.confirmed_admissions ?? 0, sub: `${m.pending_admissions ?? 0} pending payment`, icon: GraduationCap, color: 'text-emerald-600 bg-emerald-50 dark:bg-emerald-950/60', target: 'students' },
    { label: 'Fees Collected', value: formatINR(m.total_collected), sub: `${m.total_students ?? 0} total students`, icon: IndianRupee, color: 'text-blue-600 bg-blue-50 dark:bg-blue-950/60', target: role === 'counselor' ? 'students' : 'payments' },
    { label: 'Outstanding Fees', value: formatINR(m.total_outstanding), sub: `${m.overdue_payments ?? 0} overdue • ${m.upcoming_payments ?? 0} upcoming (30d)`, icon: AlertCircle, color: 'text-amber-600 bg-amber-50 dark:bg-amber-950/60', target: role === 'counselor' ? 'students' : 'payments' },
    { label: 'Pending Follow-ups', value: m.pending_followups ?? 0, sub: 'Enquiries awaiting action', icon: CalendarClock, color: 'text-purple-600 bg-purple-50 dark:bg-purple-950/60', target: 'followups' },
    { label: 'Pending Invoices', value: m.pending_invoices ?? 0, sub: 'Awaiting invoice number', icon: FileWarning, color: 'text-rose-600 bg-rose-50 dark:bg-rose-950/60', target: role === 'counselor' ? 'students' : 'invoices' },
  ];

  const upcomingPayments = students.filter((s) => Number(s.balance_fee) > 0).slice(0, 5);

  return (
    <div className="space-y-5">
      {/* Staff Quick Walkthrough */}
      <div className="bg-indigo-50/70 dark:bg-indigo-950/30 border border-indigo-200/70 dark:border-indigo-900 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs sm:text-sm text-indigo-900 dark:text-indigo-200 flex items-center gap-2">
          <HelpCircle className="w-4 h-4 shrink-0" />
          <span><strong>Staff Workflow:</strong> 1. Register Enquiry → 2. Follow Up → 3. Confirm Admission → 4. Record Payment</span>
        </div>
        <button onClick={() => setShowGuide(!showGuide)} className="text-xs font-medium text-indigo-700 dark:text-indigo-300 underline">
          {showGuide ? 'Hide Guide' : 'Show Quick Guide'}
        </button>
        {showGuide && (
          <p className="w-full text-xs text-slate-600 dark:text-slate-300 pt-1">
            All IA numbers, invoices, Google Sheets updates, WhatsApp onboarding messages, and fee reminders run automatically after you confirm an admission or record a payment.
          </p>
        )}
      </div>

      {/* Quick Actions */}
      <div className="flex flex-wrap gap-2.5">
        {(role === 'admin' || role === 'counselor') && (
          <>
            <button onClick={() => onNavigate('enquiries')} className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs sm:text-sm font-medium shadow-sm">
              <UserPlus className="w-4 h-4" /> Add New Enquiry
            </button>
            <button
              disabled={gcStatus?.mode === 'remote_readonly'}
              title={gcStatus?.mode === 'remote_readonly' ? 'Confirm admissions inside GenieCampus' : ''}
              onClick={() => onNavigate('admissions')}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-medium shadow-sm disabled:opacity-50"
            >
              <GraduationCap className="w-4 h-4" /> Confirm Admission
            </button>
          </>
        )}
        {(role === 'admin' || role === 'accountant') && (
          <button
            disabled={gcStatus?.mode === 'remote_readonly'}
            title={gcStatus?.mode === 'remote_readonly' ? 'Record payments inside GenieCampus' : ''}
            onClick={() => onNavigate('payments')}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-xs sm:text-sm font-medium disabled:opacity-50"
          >
            <CreditCard className="w-4 h-4 text-indigo-600" /> Record Payment
          </button>
        )}
        <button onClick={() => onNavigate(role === 'counselor' ? 'students' : 'invoices')} className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-xs sm:text-sm font-medium">
          <Users className="w-4 h-4 text-amber-600" /> View Pending Fees
        </button>
      </div>

      {gcStatus && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className="px-2.5 py-1 rounded-full font-semibold bg-indigo-100 text-indigo-700">
              GenieCampus: {gcStatus.connection_status}
            </span>
            <span className="text-slate-600 dark:text-slate-300">
              Last Enquiry: <strong>{gcStatus.last_received_enquiry?.enquiry_id || '—'}</strong>
            </span>
            <span className="text-slate-600 dark:text-slate-300">
              Last Payment: <strong>{gcStatus.last_confirmed_payment?.ia_number || '—'}</strong> ({gcStatus.last_confirmed_payment?.payment_id || 'none'})
            </span>
            <span className="text-slate-600 dark:text-slate-300">
              DocuMind: <strong>{gcStatus.last_confirmed_payment?.downstream_summary?.documind?.receipt_no || '—'}</strong>
            </span>
            <span className={`font-semibold ${(gcStatus.failed_operations?.length || 0) > 0 ? 'text-rose-600' : 'text-emerald-600'}`}>
              Failed Ops: {gcStatus.failed_operations?.length || 0}
            </span>
          </div>
          {gcStatus.mode === 'remote_readonly' && (
            <span className="text-amber-700 font-medium">
              Student records, IA numbers, and payments are managed in GenieCampus.
            </span>
          )}
        </div>
      )}

      {/* Clickable 2-Column Mobile / 3-Column Desktop KPI Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3 sm:gap-4">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <button
              key={k.label}
              onClick={() => onNavigate(k.target)}
              className="text-left bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 sm:p-5 shadow-sm hover:border-indigo-400 transition flex items-start justify-between gap-2"
            >
              <div className="min-w-0">
                <div className="text-[11px] sm:text-xs font-medium text-slate-500 dark:text-slate-400 truncate">{k.label}</div>
                <div className="text-lg sm:text-2xl font-bold text-slate-900 dark:text-white mt-1 truncate">{k.value}</div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1 line-clamp-1">{k.sub}</div>
              </div>
              <div className={`p-2 sm:p-3 rounded-xl shrink-0 ${k.color}`}>
                <Icon className="w-4 h-4 sm:w-5 sm:h-5" />
              </div>
            </button>
          );
        })}
      </div>

      {/* Today's Tasks */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
        <h3 className="font-semibold text-sm flex items-center gap-2 mb-3">
          <CheckSquare className="w-4 h-4 text-indigo-600" /> Today's Tasks Requiring Attention
        </h3>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
          <button onClick={() => onNavigate('followups')} className="p-3 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 text-left hover:border-indigo-400">
            <div className="text-slate-500">Pending Follow-ups</div>
            <div className="text-lg font-bold mt-0.5">{tasks.pending_followups ?? 0}</div>
          </button>
          <button onClick={() => onNavigate(role === 'counselor' ? 'students' : 'payments')} className="p-3 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 text-left hover:border-indigo-400">
            <div className="text-slate-500">Pending Payments</div>
            <div className="text-lg font-bold mt-0.5">{tasks.pending_payments ?? 0}</div>
          </button>
          <button onClick={() => onNavigate(role === 'counselor' ? 'students' : 'invoices')} className="p-3 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 text-left hover:border-indigo-400">
            <div className="text-slate-500">Pending Invoices</div>
            <div className="text-lg font-bold mt-0.5">{tasks.pending_invoices ?? 0}</div>
          </button>
          <button onClick={() => onNavigate('students')} className="p-3 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 text-left hover:border-indigo-400">
            <div className="text-slate-500">Onboarding Attention</div>
            <div className="text-lg font-bold mt-0.5">{tasks.admissions_attention ?? 0}</div>
          </button>
          <button onClick={() => onNavigate(role === 'admin' ? 'settings' : 'notifications')} className="p-3 rounded-xl bg-slate-50 dark:bg-slate-950 border border-slate-200 dark:border-slate-800 text-left hover:border-indigo-400">
            <div className="text-slate-500">Failed Operations</div>
            <div className="text-lg font-bold text-rose-600 mt-0.5">{tasks.failed_operations ?? 0}</div>
          </button>
        </div>
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
          <div className="flex items-center justify-between gap-2 mb-4">
            <div className="flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-indigo-600" />
              <h3 className="font-semibold text-sm">Fee Collection (INR)</h3>
            </div>
            <div className="flex gap-1 bg-slate-100 dark:bg-slate-800 p-1 rounded-lg text-xs">
              <button
                onClick={() => onChangePeriod('monthly')}
                className={`px-2.5 py-1 rounded-md ${period === 'monthly' ? 'bg-white dark:bg-slate-900 font-semibold shadow-sm' : 'text-slate-500'}`}
              >
                Monthly
              </button>
              <button
                onClick={() => onChangePeriod('yearly')}
                className={`px-2.5 py-1 rounded-md ${period === 'yearly' ? 'bg-white dark:bg-slate-900 font-semibold shadow-sm' : 'text-slate-500'}`}
              >
                Yearly
              </button>
            </div>
          </div>
          {charts.monthly?.length ? (
            <div className="h-60">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={charts.monthly} margin={{ top: 20, right: 16, left: 8, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                  <XAxis dataKey="month" tick={{ fontSize: 12 }} />
                  <YAxis tick={{ fontSize: 11 }} tickFormatter={(v) => `₹${(v / 1000).toFixed(0)}k`} />
                  <Tooltip cursor={{ fill: 'rgba(79,70,229,0.06)' }} formatter={(v: any) => [formatINR(v), 'Collected']} />
                  <Bar dataKey="collected" fill="#4f46e5" barSize={48} radius={[8, 8, 0, 0]} isAnimationActive={false}>
                    <LabelList dataKey="collected" position="top" formatter={(v: any) => formatINR(v)} style={{ fontSize: 11, fill: '#4f46e5' }} />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-60 flex items-center justify-center text-sm text-slate-400">
              No operational fee collections yet. Register an admission or open Demo & Testing.
            </div>
          )}
        </div>

        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
          <h3 className="font-semibold text-sm mb-4">Enquiry Conversion Funnel</h3>
          {(charts.funnel || []).some((f: any) => f.count > 0) ? (
            <div className="h-60">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={charts.funnel} layout="vertical" margin={{ top: 8, right: 32, left: 8, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" horizontal={false} />
                  <XAxis type="number" allowDecimals={false} tick={{ fontSize: 12 }} />
                  <YAxis dataKey="stage" type="category" width={110} tick={{ fontSize: 12 }} />
                  <Tooltip cursor={{ fill: 'rgba(16,185,129,0.06)' }} />
                  <Bar dataKey="count" fill="#10b981" barSize={24} radius={[0, 8, 8, 0]} isAnimationActive={false}>
                    <LabelList dataKey="count" position="right" style={{ fontSize: 12, fill: '#047857' }} />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-60 flex items-center justify-center text-sm text-slate-400">
              No operational enquiries yet. Add a new enquiry to see conversion metrics.
            </div>
          )}
        </div>
      </div>

      {/* Recent Admissions & Upcoming Payments */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
          <div className="flex items-center justify-between mb-4">
            <h3 className="font-semibold text-sm">Recent Admissions</h3>
            <button onClick={() => onNavigate('students')} className="text-xs text-indigo-600 font-medium inline-flex items-center gap-1">
              View all <ArrowRight className="w-3 h-3" />
            </button>
          </div>
          {students.length === 0 ? (
            <p className="text-sm text-slate-500">No operational admissions yet. Use Confirm Admission or Demo Mode to try the flow.</p>
          ) : (
            <div className="divide-y divide-slate-100 dark:divide-slate-800">
              {students.slice(0, 5).map((s) => (
                <div key={s.ia_number} className="py-3 flex items-center justify-between">
                  <div>
                    <button onClick={() => onOpenStudent(s.ia_number)} className="text-sm font-medium text-indigo-600 hover:underline text-left">
                      {s.student_name} ({s.ia_number})
                    </button>
                    <div className="text-xs text-slate-500">Class {s.class_grade} • {s.board}</div>
                  </div>
                  <div className="text-right">
                    <div className="text-sm font-semibold">{formatINR(s.paid_amount)}</div>
                    <div className="text-xs text-slate-500">Bal: {formatINR(s.balance_fee)}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-sm">
          <h3 className="font-semibold text-sm mb-4">Upcoming & Pending Fee Balances</h3>
          {upcomingPayments.length === 0 ? (
            <p className="text-sm text-slate-500">No pending student fee balances.</p>
          ) : (
            <div className="divide-y divide-slate-100 dark:divide-slate-800">
              {upcomingPayments.map((s) => (
                <div key={s.ia_number} className="py-3 flex items-center justify-between">
                  <div>
                    <div className="text-sm font-medium">{s.student_name}</div>
                    <div className="text-xs text-slate-500">Due: {formatDateIN(s.next_due_date)}</div>
                  </div>
                  <div className="text-right">
                    <div className="text-sm font-semibold text-amber-600">{formatINR(s.balance_fee)}</div>
                    <div className="text-xs text-slate-500">{s.payment_status}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
