import React, { useState } from 'react';
import { GraduationCap, Lock, User } from 'lucide-react';
import { apiFetch } from './api';
import Layout from './components/Layout';
import Overview from './pages/Overview';
import Payments from './pages/Payments';
import Receipts from './pages/Receipts';
import Settings from './pages/Settings';
import StudentDetails from './pages/StudentDetails';
import Students from './pages/Students';
import { AuthUser, NavSection } from './types';

export default function App() {
  const [user, setUser] = useState<AuthUser | null>(() => {
    try {
      const saved = sessionStorage.getItem('ia_staff_user');
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });
  const [section, setSection] = useState<NavSection>('overview');
  const [selectedStudentIa, setSelectedStudentIa] = useState<string | null>(null);

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);
  const [loggingIn, setLoggingIn] = useState(false);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    setLoggingIn(true);
    try {
      const data = await apiFetch<{ access_token: string; username: string; role: AuthUser['role'] }>(
        '/auth/login',
        null,
        {
          method: 'POST',
          body: JSON.stringify({ username, password }),
        }
      );
      const nextUser: AuthUser = {
        token: data.access_token,
        username: data.username,
        role: data.role,
      };
      sessionStorage.setItem('ia_staff_user', JSON.stringify(nextUser));
      setUser(nextUser);
      setSection('overview');
    } catch (err: any) {
      setAuthError(err?.message || 'Sign in failed. Please check your username and password.');
    } finally {
      setLoggingIn(false);
    }
  };

  const handleLogout = () => {
    sessionStorage.removeItem('ia_staff_user');
    setUser(null);
    setSelectedStudentIa(null);
    setUsername('');
    setPassword('');
  };

  const navigateTo = (next: NavSection) => {
    setSection(next);
    if (next !== 'students') {
      setSelectedStudentIa(null);
    }
  };

  const openStudentDetails = (iaNumber: string) => {
    setSelectedStudentIa(iaNumber);
    setSection('students');
  };

  if (!user) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-900 via-indigo-950 to-slate-900 flex items-center justify-center p-4">
        <div className="w-full max-w-md bg-white rounded-2xl shadow-xl border border-slate-200 p-6 sm:p-8">
          <div className="flex items-center gap-3 mb-6">
            <div className="h-11 w-11 rounded-xl bg-indigo-600 flex items-center justify-center text-white shadow-sm">
              <GraduationCap className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-lg font-bold text-slate-900">Intellekt Academy</h1>
              <p className="text-xs text-slate-500">Staff Admissions & Fee Portal</p>
            </div>
          </div>

          <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Username</label>
              <div className="relative">
                <User className="h-4 w-4 text-slate-400 absolute left-3 top-2.5" />
                <input
                  type="text"
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Enter staff username"
                  className="w-full pl-9 pr-3 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Password</label>
              <div className="relative">
                <Lock className="h-4 w-4 text-slate-400 absolute left-3 top-2.5" />
                <input
                  type="password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter password"
                  className="w-full pl-9 pr-3 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            {authError && (
              <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                {authError}
              </div>
            )}

            <button
              type="submit"
              disabled={loggingIn}
              className="w-full py-2.5 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white text-sm font-semibold transition-colors"
            >
              {loggingIn ? 'Signing in...' : 'Sign In'}
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <Layout user={user} active={section} onNavigate={navigateTo} onLogout={handleLogout}>
      {section === 'overview' && <Overview user={user} onOpenStudent={openStudentDetails} onNavigate={navigateTo} />}
      {section === 'students' && !selectedStudentIa && (
        <Students user={user} onSelectStudent={openStudentDetails} />
      )}
      {section === 'students' && selectedStudentIa && (
        <StudentDetails user={user} iaNumber={selectedStudentIa} onBack={() => setSelectedStudentIa(null)} />
      )}
      {section === 'payments' && <Payments user={user} onOpenStudent={openStudentDetails} />}
      {section === 'receipts' && <Receipts user={user} onOpenStudent={openStudentDetails} />}
      {section === 'settings' && user.role === 'admin' && <Settings user={user} />}
    </Layout>
  );
}
