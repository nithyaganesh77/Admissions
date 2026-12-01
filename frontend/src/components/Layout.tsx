import React, { useState } from 'react';
import {
  LayoutDashboard, UserPlus, GraduationCap, Users, CreditCard, FileText,
  MessageCircle, CalendarClock, BarChart3, Bell, FlaskConical, Settings,
  LogOut, Sun, Moon, Menu, X, ShieldCheck
} from 'lucide-react';
import { AuthUser, NavSection } from '../types';

interface LayoutProps {
  user: AuthUser;
  active: NavSection;
  onNavigate: (s: NavSection) => void;
  onLogout: () => void;
  testMode: boolean;
  darkMode: boolean;
  onToggleDark: () => void;
  notificationCount: number;
  children: React.ReactNode;
}

const NAV_ITEMS: { id: NavSection; label: string; icon: any; roles: string[] }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'enquiries', label: 'Enquiries', icon: UserPlus, roles: ['admin', 'counselor'] },
  { id: 'admissions', label: 'Admissions', icon: GraduationCap, roles: ['admin', 'counselor'] },
  { id: 'students', label: 'Students', icon: Users, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'payments', label: 'Payments', icon: CreditCard, roles: ['admin', 'accountant'] },
  { id: 'invoices', label: 'Invoices', icon: FileText, roles: ['admin', 'accountant'] },
  { id: 'whatsapp', label: 'WhatsApp', icon: MessageCircle, roles: ['admin', 'counselor'] },
  { id: 'followups', label: 'Follow-ups', icon: CalendarClock, roles: ['admin', 'counselor'] },
  { id: 'reports', label: 'Reports', icon: BarChart3, roles: ['admin', 'accountant'] },
  { id: 'notifications', label: 'Notifications', icon: Bell, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'demo', label: 'Demo & Testing', icon: FlaskConical, roles: ['admin', 'counselor'] },
  { id: 'settings', label: 'Settings', icon: Settings, roles: ['admin'] },
];

export const Layout: React.FC<LayoutProps> = ({
  user, active, onNavigate, onLogout, testMode, darkMode, onToggleDark, notificationCount, children
}) => {
  const [mobileOpen, setMobileOpen] = useState(false);

  const visibleItems = NAV_ITEMS.filter((item) => item.roles.includes(user.role));

  const roleLabel =
    user.role === 'admin' ? 'Academy Owner' : user.role === 'counselor' ? 'Admission Staff' : 'Accountant';

  const SidebarContent = (
    <div className="flex flex-col h-full bg-white dark:bg-slate-900 border-r border-slate-200 dark:border-slate-800 w-64">
      <div className="px-5 py-5 border-b border-slate-200 dark:border-slate-800 flex items-center gap-3">
        <div className="h-10 w-10 rounded-xl bg-indigo-600 text-white flex items-center justify-center font-bold text-lg shadow-sm">
          IA
        </div>
        <div>
          <div className="font-semibold text-slate-900 dark:text-white leading-tight">Intellekt Academy</div>
          <div className="text-xs text-slate-500 dark:text-slate-400">Admissions Console</div>
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-1">
        {visibleItems.map((item) => {
          const Icon = item.icon;
          const isActive = active === item.id;
          return (
            <button
              key={item.id}
              onClick={() => {
                onNavigate(item.id);
                setMobileOpen(false);
              }}
              className={`w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-sm font-medium transition ${
                isActive
                  ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300'
                  : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
              }`}
            >
              <span className="flex items-center gap-3">
                <Icon className="w-4 h-4" />
                {item.label}
              </span>
              {item.id === 'notifications' && notificationCount > 0 && (
                <span className="px-2 py-0.5 text-xs rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-300">
                  {notificationCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="p-4 border-t border-slate-200 dark:border-slate-800 space-y-3">
        <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400 px-1">
          <span>Signed in as</span>
          <span className="font-medium text-slate-700 dark:text-slate-200">{roleLabel}</span>
        </div>
        <div className="flex gap-2">
          <button
            onClick={onToggleDark}
            aria-label="Toggle theme"
            className="flex-1 flex items-center justify-center gap-2 px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 text-xs font-medium hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            {darkMode ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            {darkMode ? 'Light' : 'Dark'}
          </button>
          <button
            onClick={onLogout}
            className="flex-1 flex items-center justify-center gap-2 px-3 py-2 rounded-xl bg-slate-100 dark:bg-slate-800 text-xs font-medium hover:bg-rose-50 hover:text-rose-700 dark:hover:bg-rose-950/40"
          >
            <LogOut className="w-3.5 h-3.5" />
            Sign Out
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen flex bg-slate-50 dark:bg-slate-950">
      <div className="hidden lg:block">{SidebarContent}</div>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="fixed inset-0 bg-slate-900/50" onClick={() => setMobileOpen(false)} />
          <div className="relative z-10">{SidebarContent}</div>
        </div>
      )}

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-16 bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-4 lg:px-8 flex items-center justify-between sticky top-0 z-20">
          <div className="flex items-center gap-3">
            <button
              onClick={() => setMobileOpen(!mobileOpen)}
              className="lg:hidden p-2 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Open menu"
            >
              {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
            </button>
            <h1 className="text-lg font-semibold capitalize text-slate-900 dark:text-white">
              {NAV_ITEMS.find((i) => i.id === active)?.label || 'Dashboard'}
            </h1>
          </div>

          <div className="flex items-center gap-3">
            {testMode && (
              <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-200">
                <ShieldCheck className="w-3.5 h-3.5" />
                Safe Demo / Mock Mode
              </span>
            )}
            <span className="hidden sm:inline text-sm text-slate-600 dark:text-slate-300">
              {user.username}
            </span>
          </div>
        </header>

        <main className="flex-1 p-4 lg:p-8 max-w-7xl w-full mx-auto">{children}</main>
      </div>
    </div>
  );
};
