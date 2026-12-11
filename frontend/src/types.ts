export type UserRole = 'admin' | 'counselor' | 'accountant';

export type NavSection =
  | 'overview'
  | 'students'
  | 'payments'
  | 'receipts'
  | 'settings';

export interface AuthUser {
  token: string;
  username: string;
  role: UserRole;
}

export interface StudentRow {
  ia_number: string;
  admission_date: string;
  student_name: string;
  parent_name: string;
  parent_phone_masked?: string;
  class_grade: string;
  board: string;
  subjects?: string | null;
  academic_year?: string | null;
  agreed_fee: number;
  paid_amount: number;
  balance_fee: number;
  next_due_date?: string | null;
  payment_status: string;
  onboarding_status: string;
  documind_document_id?: string | null;
  documind_receipt_no?: string | null;
  receipt_pdf_url?: string | null;
  whatsapp_consent?: boolean;
  whatsapp_opt_out?: boolean;
  whatsapp_consent_source?: string | null;
  whatsapp_pdf_status?: string | null;
  whatsapp_group_invite_status?: string | null;
  contact_sync_status?: string;
  contact_display_name?: string | null;
  whatsapp_invite_status?: string | null;
  fee_verification_status?: string | null;
  due_status?: string;
  payment_status_label?: string;
  is_test_record?: boolean;
  is_historical_student?: boolean;
  eligibility_label?: string;
  is_archived?: boolean;
  archived_at?: string | null;
  archive_reason?: string | null;
  updated_at?: string;
}

export interface PaymentRow {
  id: string;
  ia_number: string;
  student_name?: string;
  board?: string;
  class_grade?: string;
  transaction_ref: string;
  installment_no: number;
  amount: number;
  payment_method: string;
  payment_date: string;
  verified: boolean;
  verification_type?: string;
  documind_document_id?: string | null;
  documind_receipt_no?: string | null;
  receipt_pdf_url?: string | null;
  notes?: string | null;
}

export interface DetectedIncreaseRow {
  ia_number: string;
  student_name: string;
  fee_id: string | number;
  previous_fee_paid: number;
  last_seen_fee_paid: number;
  delta_amount: number;
  last_verified_status: string;
  updated_at: string;
  agreed_fee?: number | null;
  balance_fee?: number | null;
  next_due_date?: string | null;
}
