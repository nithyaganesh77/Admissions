import React, { useEffect, useState } from 'react';
import { Eye, EyeOff, Loader2, Lock } from 'lucide-react';
import { apiFetch } from './api';
import { Layout } from './components/Layout';
import { AdmissionsWizard } from './pages/AdmissionsWizard';
import { DemoMode } from './pages/DemoMode';
import { Enquiries } from './pages/Enquiries';
import { Invoices } from './pages/Invoices';
import { Overview } from './pages/Overview';
import { Payments } from './pages/Payments';
import { FollowUpsPage, NotificationsPage, ReportsPage, SettingsPage } from './pages/SecondaryPages';
import { Students } from './pages/Students';
import { WhatsAppPreview } from './pages/WhatsAppPreview';
import { AuthUser, EnquiryItem, NavSection } from './types';

export function App() {
  const [user, setUser] = useState<AuthUser | null>(() => {
    const saved = sessionStorage.getItem('ia_auth');
    return saved ? JSON.parse(saved) : null;
  });
  const [section, setSection] = useState<NavSection>('overview');
  const [darkMode, setDarkMode] = useState(false);
  const [overview, setOverview] = useState<any>(null);
  const [selectedIa, setSelectedIa] = useState<string | null>(null);
  const [wizardEnquiry, setWizardEnquiry] = useState<EnquiryItem | null>(null);

  const [period, setPeriod] = useState<'monthly' | 'yearly'>('monthly');
  const [showPassword, setShowPassword] = useState(false);

  // Login form state
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loginErr, setLoginErr] = useState<string | null>(null);
  const [loggingIn, setLoggingIn] = useState(false);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode);
  }, [darkMode]);

  const loadOverview = async (tok: string, p: 'monthly' | 'yearly' = period) => {
    try {
      const data = await apiFetch(`/dashboard/overview?period=${p}`, tok);
      setOverview(data);
    } catch {
      setUser(null);
      sessionStorage.removeItem('ia_auth');
    }
  };

  useEffect(() => {
    if (user?.token) {
      loadOverview(user.token, period);
    }
  }, [user?.token, period]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoggingIn(true);
    setLoginErr(null);
    try {
      const res = await apiFetch<any>('/auth/login', null, {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      });
      const auth: AuthUser = { token: res.access_token, username: res.username, role: res.role };
      sessionStorage.setItem('ia_auth', JSON.stringify(auth));
      setUser(auth);
      setSection('overview');
    } catch (err: any) {
      setLoginErr(err.message || 'Invalid username or password');
    } finally {
      setLoggingIn(false);
    }
  };

  const handleLogout = () => {
    sessionStorage.removeItem('ia_auth');
    setUser(null);
    setOverview(null);
  };

  if (!user) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 dark:bg-slate-950 p-4">
        <form
          onSubmit={handleLogin}
          className="w-full max-w-md bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-8 shadow-sm space-y-5"
        >
          <div className="flex items-center gap-3">
            <div className="h-11 w-11 rounded-xl bg-indigo-600 text-white flex items-center justify-center font-bold text-lg">
              IA
            </div>
            <div>
              <h1 className="text-lg font-bold">Intellekt Academy</h1>
              <p className="text-xs text-slate-500">Admissions & Onboarding Console</p>
            </div>
          </div>

          {loginErr && (
            <div className="p-3 rounded-xl bg-rose-50 text-rose-700 text-xs border border-rose-200">{loginErr}</div>
          )}

          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">Username</label>
            <input
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="admin / counselor / accountant"
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">Password</label>
            <div className="relative">
              <input
                type={showPassword ? 'text' : 'password'}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                className="w-full px-3.5 py-2.5 pr-10 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-sm"
              />
              <button
                type="button"
                aria-label="Toggle password visibility"
                onClick={() => setShowPassword(!showPassword)}
                className="absolute right-3 top-2.5 text-slate-400 hover:text-slate-600"
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={loggingIn}
            className="w-full py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-semibold text-sm inline-flex items-center justify-center gap-2"
          >
            {loggingIn ? <Loader2 className="w-4 h-4 animate-spin" /> : <Lock className="w-4 h-4" />}
            Sign In
          </button>
        </form>
      </div>
    );
  }

  const m = overview?.metrics || {};
  const notifCount =
    (m.overdue_payments > 0 ? 1 : 0) +
    (m.pending_invoices > 0 ? 1 : 0) +
    (m.failed_workflows > 0 ? 1 : 0);

  return (
    <Layout
      user={user}
      active={section}
      onNavigate={(s) => {
        setSection(s);
        if (s !== 'students') setSelectedIa(null);
      }}
      onLogout={handleLogout}
      testMode={Boolean(overview?.integration_modes?.test_mode)}
      darkMode={darkMode}
      onToggleDark={() => setDarkMode(!darkMode)}
      notificationCount={notifCount}
    >
      {section === 'overview' && (
        <Overview
          data={overview}
          role={user.role}
          period={period}
          onChangePeriod={setPeriod}
          onNavigate={setSection}
          onOpenStudent={(ia) => {
            setSelectedIa(ia);
            setSection('students');
          }}
        />
      )}
      {section === 'enquiries' && (
        <Enquiries
          token={user.token}
          onStartAdmission={(eq) => {
            setWizardEnquiry(eq);
            setSection('admissions');
          }}
        />
      )}
      {section === 'admissions' && (
        <AdmissionsWizard
          token={user.token}
          preselectedEnquiry={wizardEnquiry}
          onNavigate={setSection}
          onOpenStudent={(ia) => {
            setSelectedIa(ia);
            setSection('students');
          }}
        />
      )}
      {section === 'students' && (
        <Students
          token={user.token}
          role={user.role}
          students={overview?.students || []}
          selectedIa={selectedIa}
          onSelectIa={setSelectedIa}
          onRecordPayment={(ia) => {
            setSelectedIa(ia);
            setSection('payments');
          }}
        />
      )}
      {section === 'payments' && (
        <Payments
          token={user.token}
          students={overview?.students || []}
          payments={overview?.payments || []}
          preselectedIa={selectedIa}
          onRefresh={() => loadOverview(user.token)}
        />
      )}
      {section === 'invoices' && <Invoices token={user.token} />}
      {section === 'whatsapp' && <WhatsAppPreview token={user.token} />}
      {section === 'followups' && <FollowUpsPage token={user.token} />}
      {section === 'reports' && <ReportsPage students={overview?.students || []} />}
      {section === 'notifications' && <NotificationsPage data={overview} />}
      {section === 'demo' && (
        <DemoMode
          token={user.token}
          role={user.role}
          onOpenStudent={(ia) => {
            setSelectedIa(ia);
            setSection('students');
          }}
          onRefresh={() => loadOverview(user.token)}
        />
      )}
      {section === 'settings' && (
        <SettingsPage
          token={user.token}
          role={user.role}
          logs={overview?.automation_logs || []}
          onRefresh={() => loadOverview(user.token)}
        />
      )}
    </Layout>
  );
}

export default App;
