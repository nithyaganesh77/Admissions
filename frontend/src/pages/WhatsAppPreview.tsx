import React, { useEffect, useState } from 'react';
import { MessageCircle, Sparkles } from 'lucide-react';
import { apiFetch, formatIST } from '../api';

interface Props {
  token: string;
}

const TEMPLATE_TEXT: Record<string, (m: any) => string> = {
  enquiry_acknowledgement: (m) =>
    `Namaste! Thank you for enquiring at Intellekt Academy${m.student_name ? ` for ${m.student_name}` : ''}. Our admissions counselor will reach out shortly.`,
  admission_welcome_kit: (m) =>
    `Welcome to Intellekt Academy! Admission confirmed (${m.ia_number || 'IA-2026'}). Your batch group invite link, GenieCampus app link, 24-hour account activation link, class timings & academy rules are included.`,
  official_fee_receipt: (m) =>
    `Official Fee Receipt attached for ${m.ia_number || 'your admission'}. Thank you for your payment!`,
  fee_installment_reminder_before_due: (m) =>
    `Gentle Reminder: The next fee installment for ${m.ia_number} is due in 3 days.`,
  fee_installment_reminder_on_due: (m) =>
    `Fee Due Today: Your fee installment for ${m.ia_number} is due today.`,
  fee_installment_reminder_overdue: (m) =>
    `Overdue Fee Notice: Please complete the pending fee installment for ${m.ia_number} at the earliest.`,
};

export const WhatsAppPreview: React.FC<Props> = ({ token }) => {
  const [messages, setMessages] = useState<any[]>([]);
  const [mode, setMode] = useState('mock');

  useEffect(() => {
    apiFetch<{ messages: any[]; mode: string }>('/whatsapp/messages', token)
      .then((res) => {
        setMessages(res.messages);
        setMode(res.mode);
      })
      .catch(() => {});
  }, [token]);

  return (
    <div className="space-y-4">
      <div className="bg-purple-50 dark:bg-purple-950/30 border border-purple-200 dark:border-purple-800 rounded-2xl p-4 flex items-center gap-3 text-sm text-purple-900 dark:text-purple-200">
        <Sparkles className="w-5 h-5 shrink-0" />
        <span>
          WhatsApp Preview is running in <strong>{mode.toUpperCase()}</strong> mode. Simulated messages are never sent to real parent or student numbers.
        </span>
      </div>

      <div className="bg-[#efeae2] dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 min-h-[420px] space-y-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-100 pb-3 border-b border-slate-300/60 dark:border-slate-700">
          <MessageCircle className="w-5 h-5 text-emerald-600" />
          Intellekt Academy — Official WhatsApp Business Thread Preview
        </div>

        {messages.length === 0 ? (
          <p className="text-sm text-slate-600 dark:text-slate-400 py-10 text-center">
            No WhatsApp messages prepared yet. Register an enquiry or run Demo Mode to preview messages.
          </p>
        ) : (
          <div className="space-y-3 max-w-2xl">
            {messages.map((m) => {
              const bodyFn = TEMPLATE_TEXT[m.template_name];
              const body = bodyFn ? bodyFn(m) : `Template: ${m.template_name}`;
              return (
                <div key={m.id} className="bg-white dark:bg-slate-800 rounded-2xl rounded-tl-sm p-4 shadow-sm border border-slate-200/70 dark:border-slate-700">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                    <span className="text-xs font-semibold text-indigo-600 dark:text-indigo-300">
                      To: {m.parent_name || m.student_name || 'Parent'} ({m.recipient_phone_masked}) {m.ia_number ? `• ${m.ia_number}` : ''}
                    </span>
                    <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                      m.display_status === 'Simulated'
                        ? 'bg-purple-100 text-purple-700'
                        : m.status === 'failed'
                        ? 'bg-rose-100 text-rose-700'
                        : 'bg-emerald-100 text-emerald-700'
                    }`}>
                      {m.display_status}
                    </span>
                  </div>
                  <p className="text-sm text-slate-800 dark:text-slate-100 leading-relaxed">{body}</p>
                  <div className="text-[11px] text-slate-400 mt-2 flex justify-between">
                    <span>Template: {m.template_name}</span>
                    <span>{formatIST(m.created_at)}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
