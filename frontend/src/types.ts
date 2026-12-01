export type UserRole = 'admin' | 'counselor' | 'accountant';

export type NavSection =
  | 'overview'
  | 'enquiries'
  | 'admissions'
  | 'students'
  | 'payments'
  | 'invoices'
  | 'whatsapp'
  | 'followups'
  | 'reports'
  | 'notifications'
  | 'demo'
  | 'settings';

export interface AuthUser {
  token: string;
  username: string;
  role: UserRole;
}

export interface TrackerStep {
  step: number;
  title: string;
  status: 'Pending' | 'Processing' | 'Completed' | 'Failed' | 'Requires attention' | 'Simulated';
  completed_at: string | null;
  explanation: string;
  reference: string | null;
  error?: string | null;
}

export interface EnquiryItem {
  id: string;
  student_name: string;
  parent_name: string;
  parent_phone: string;
  parent_phone_masked?: string;
  student_phone?: string | null;
  class_grade: string;
  board: string;
  subjects: string[];
  enquiry_source: string;
  enquiry_date: string;
  followup_status: string;
  next_followup_at?: string | null;
  assigned_counselor?: string;
  whatsapp_consent: boolean;
}

export interface StudentRow {
  ia_number: string;
  admission_date: string;
  student_name: string;
  parent_name: string;
  class_grade: string;
  board: string;
  agreed_fee: number;
  paid_amount: number;
  balance_fee: number;
  payment_status: string;
  onboarding_status: string;
  gimbooks_invoice_no?: string | null;
  next_due_date?: string | null;
}
