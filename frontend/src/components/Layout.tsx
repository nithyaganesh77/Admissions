import React, { useState } from 'react';
import {
  CreditCard,
  FileText,
  GraduationCap,
  LayoutDashboard,
  LogOut,
  Menu,
  Settings,
  Sparkles,
  Users,
  X,
} from 'lucide-react';
import { AuthUser, NavSection } from '../types';

interface LayoutProps {
  user: AuthUser;
  active: NavSection;
  onNavigate: (section: NavSection) => void;
  onLogout: () => void;
  children: React.ReactNode;
}

const NAV_ITEMS: {
  id: NavSection;
  label: string;
  subtitle: string;
  icon: React.ComponentType<{ className?: string }>;
  roles: string[];
}[] = [
  { id: 'overview', label: 'Overview', subtitle: 'Payment analytics & collections', icon: LayoutDashboard, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'students', label: 'Students', subtitle: 'Enrolled admissions & status', icon: Users, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'payments', label: 'Payments', subtitle: 'Verified fees & alerts', icon: CreditCard, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'receipts', label: 'Receipts', subtitle: 'DocuMind PDFs & queue', icon: FileText, roles: ['admin', 'counselor', 'accountant'] },
  { id: 'settings', label: 'Settings', subtitle: 'Integrations & batch groups', icon: Settings, roles: ['admin'] },
];

export default function Layout({
  user,
  active,
  onNavigate,
  onLogout,
  children,
}: LayoutProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const visibleNav = NAV_ITEMS.filter((item) => item.roles.includes(user.role));
  const currentMeta = NAV_ITEMS.find((n) => n.id === active) || NAV_ITEMS[0];

  const renderSidebarContent = () => (
    <div className="flex flex-col h-full bg-gradient-to-b from-slate-950 via-slate-900 to-slate-950 text-slate-100 w-64 select-none border-r border-slate-800/80">
      <div className="px-5 py-5 border-b border-slate-800/80 flex items-center gap-3">
        <div className="h-10 w-10 rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 flex items-center justify-center shadow-lg shadow-indigo-500/20">
          <GraduationCap className="h-6 w-6 text-white" />
        </div>
        <div>
          <div className="font-bold text-sm tracking-tight text-white">Intellekt Academy</div>
          <div className="text-[11px] text-indigo-300/90 flex items-center gap-1">
            <Sparkles className="h-3 w-3" /> Admissions Portal
          </div>
        </div>
      </div>

      <nav className="flex-1 px-3 py-4 space-y-1.5 overflow-y-auto">
        {visibleNav.map((item) => {
          const Icon = item.icon;
          const isActive = active === item.id;
          return (
            <button
              key={item.id}
              onClick={() => {
                onNavigate(item.id);
                setMobileOpen(false);
              }}
              className={`group w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all duration-150 ${
                isActive
                  ? 'bg-gradient-to-r from-indigo-600 to-indigo-500 text-white shadow-md shadow-indigo-900/40'
                  : 'text-slate-300 hover:bg-slate-800/80 hover:text-white hover:translate-x-0.5'
              }`}
            >
              <Icon className={`h-4 w-4 shrink-0 transition-transform duration-150 ${isActive ? '' : 'group-hover:scale-110'}`} />
              <span className="truncate">{item.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="p-4 border-t border-slate-800/80 bg-slate-950/70">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-8 w-8 rounded-lg bg-indigo-500/20 border border-indigo-400/30 flex items-center justify-center text-xs font-bold text-indigo-200 uppercase shrink-0">
              {(user.username || 'A').slice(0, 2)}
            </div>
            <div className="min-w-0">
              <div className="text-xs font-semibold text-white truncate">{user.username}</div>
              <div className="text-[10px] uppercase tracking-wider text-indigo-300">{user.role}</div>
            </div>
          </div>
          <button
            onClick={onLogout}
            title="Sign out"
            className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      <aside className="hidden lg:block shrink-0">{renderSidebarContent()}</aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="fixed inset-0 bg-slate-950/60 backdrop-blur-xs" onClick={() => setMobileOpen(false)} />
          <div className="relative z-10 flex">
            {renderSidebarContent()}
            <button
              onClick={() => setMobileOpen(false)}
              className="m-3 p-2 h-9 w-9 rounded-full bg-slate-900 text-white flex items-center justify-center"
              aria-label="Close navigation"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      <div className="flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-30 bg-white/90 backdrop-blur-md border-b border-slate-200/80 px-4 sm:px-6 h-14 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setMobileOpen(true)}
              className="lg:hidden p-2 rounded-lg text-slate-600 hover:bg-slate-100"
              aria-label="Open navigation"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="min-w-0">
              <h1 className="text-sm sm:text-base font-bold text-slate-900 capitalize truncate">
                {currentMeta.label}
              </h1>
              <p className="hidden sm:block text-[11px] text-slate-500 truncate">{currentMeta.subtitle}</p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <div className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-[11px] font-medium text-emerald-700">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
              Live Cloud Sync
            </div>
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 max-w-7xl w-full mx-auto animate-fade-in">{children}</main>
      </div>
    </div>
  );
}
