import os
import uuid
import httpx
import pandas as pd
import streamlit as st

BACKEND_URL = os.getenv("BACKEND_INTERNAL_URL", "http://backend:8000")

st.set_page_config(
    page_title="Intellekt Academy | Admissions & Demo Console",
    page_icon="🎓",
    layout="wide",
)

if "token" not in st.session_state:
    st.session_state.token = None
    st.session_state.role = None
    st.session_state.username = None
if "last_demo_result" not in st.session_state:
    st.session_state.last_demo_result = None


def api_headers():
    return {"Authorization": f"Bearer {st.session_state.token}"}


def login_view():
    st.title("🎓 Intellekt Academy — Admissions & Onboarding Console")
    st.caption("Authorized staff & administrators only")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In")
        if submitted:
            try:
                resp = httpx.post(
                    f"{BACKEND_URL}/api/v1/auth/login",
                    json={"username": username, "password": password},
                    timeout=10.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    st.session_state.token = data["access_token"]
                    st.session_state.role = data["role"]
                    st.session_state.username = data["username"]
                    st.rerun()
                else:
                    st.error("Invalid username or password.")
            except Exception as exc:
                st.error(f"Connection error: {exc}")


def trigger_n8n_action(webhook_path: str, payload: dict):
    r = httpx.post(
        f"{BACKEND_URL}/api/v1/demo/trigger-n8n",
        headers=api_headers(),
        json={"webhook_path": webhook_path, "payload": payload},
        timeout=30.0,
    )
    st.session_state.last_demo_result = r.json() if r.status_code == 200 else {"error": r.text}
    return r


def render_demo_mode(overview: dict):
    st.warning("🧪 **MOCK MODE ACTIVE** — All GenieCampus, GimBooks, Google Sheets & WhatsApp actions run against safe local mock adapters. No real messages or invoices are sent.")

    demo_resp = httpx.get(f"{BACKEND_URL}/api/v1/demo/state", headers=api_headers(), timeout=15.0)
    demo_state = demo_resp.json() if demo_resp.status_code == 200 else {}
    enquiries = demo_state.get("enquiries", [])
    students = demo_state.get("students", [])
    sheets_rows = demo_state.get("sheets_rows", [])
    wa_msgs = demo_state.get("whatsapp_messages", [])
    logs = demo_state.get("automation_logs", [])

    st.subheader("1. Interactive End-to-End Demo Controls (Triggers Real n8n Workflows)")
    with st.expander("Configure Demo Student Payload", expanded=False):
        c_a, c_b, c_c = st.columns(3)
        d_student = c_a.text_input("Student Name", "Test Student", key="d_stu")
        d_parent = c_b.text_input("Parent Name", "Test Parent", key="d_par")
        d_phone = c_c.text_input("Parent Phone (Safe Test)", "9876543210", key="d_ph")
        d_class = c_a.selectbox("Class", ["9", "10", "11", "12"], index=1, key="d_cls")
        d_board = c_b.selectbox("Board", ["CBSE", "ISC", "TN_State"], index=0, key="d_brd")
        d_fee = c_c.number_input("Agreed Fee (INR)", value=30000, step=1000, key="d_fee")

    r1c1, r1c2, r1c3, r1c4 = st.columns(4)
    if r1c1.button("1️⃣ Create Sample Enquiry (Walk-In)", use_container_width=True):
        trigger_n8n_action("enquiry-walkin", {
            "student_name": d_student, "parent_name": d_parent, "parent_phone": d_phone,
            "class_grade": d_class, "board": d_board, "subjects": ["Mathematics", "Science"],
            "enquiry_source": "walk_in", "whatsapp_consent": True,
        })
        st.rerun()

    if r1c2.button("2️⃣ Submit Duplicate Enquiry", use_container_width=True):
        trigger_n8n_action("enquiry-call", {
            "student_name": d_student, "parent_name": d_parent, "parent_phone": d_phone,
            "class_grade": d_class, "board": d_board, "subjects": ["Mathematics", "Science"],
            "enquiry_source": "phone_call", "whatsapp_consent": True,
            "notes": "Duplicate check test call",
        })
        st.rerun()

    if r1c3.button("3️⃣ Create Sibling Enquiry", use_container_width=True):
        trigger_n8n_action("enquiry-msg", {
            "student_name": f"Sibling of {d_student}", "parent_name": d_parent, "parent_phone": d_phone,
            "class_grade": "9", "board": d_board, "subjects": ["Mathematics"],
            "enquiry_source": "whatsapp", "whatsapp_consent": True,
        })
        st.rerun()

    if r1c4.button("4️⃣ Trigger Follow-Up Reminders", use_container_width=True):
        trigger_n8n_action("followup-run", {})
        st.rerun()

    r2c1, r2c2, r2c3, r2c4 = st.columns(4)
    if r2c1.button("5️⃣ Confirm Admission & ₹10,000 First Payment", use_container_width=True):
        trigger_n8n_action("admission-confirmed", {
            "admission_status": "Converted", "payment_verified": True,
            "student_name": d_student, "parent_name": d_parent,
            "parent_phone": d_phone, "student_phone": "9876543211",
            "class_grade": d_class, "board": d_board, "subjects": ["Mathematics", "Science"],
            "whatsapp_consent": True, "agreed_fee": d_fee, "paid_amount": 10000,
            "total_terms": 3, "next_due_date": "2026-12-15",
            "transaction_ref": f"DEMO-1-{uuid.uuid4().hex[:8]}",
        })
        st.rerun()

    latest_ia = students[0]["ia_number"] if students else "IA-2026-0001"
    if r2c2.button(f"6️⃣ Pay ₹10,000 Installment ({latest_ia})", use_container_width=True):
        trigger_n8n_action("installment-payment", {
            "ia_number": latest_ia, "payment_verified": True,
            "amount": 10000, "transaction_ref": f"DEMO-INST-{uuid.uuid4().hex[:8]}",
        })
        st.rerun()

    if r2c3.button("7️⃣ Trigger Daily Fee Reminders", use_container_width=True):
        trigger_n8n_action("fee-reminders-run", {})
        st.rerun()

    if r2c4.button("8️⃣ Simulate GimBooks Failure (Recovery Test)", use_container_width=True):
        trigger_n8n_action("admission-confirmed", {
            "admission_status": "Converted", "payment_verified": True,
            "student_name": f"FailTest {uuid.uuid4().hex[:4]}", "parent_name": d_parent,
            "parent_phone": "9876500099", "class_grade": d_class, "board": d_board,
            "whatsapp_consent": True, "agreed_fee": 30000, "paid_amount": 10000,
            "total_terms": 3, "transaction_ref": f"FAIL-{uuid.uuid4().hex[:8]}",
            "simulate_gimbooks_failure": True,
        })
        st.rerun()

    if enquiries:
        with st.form("demo_status_form"):
            sc1, sc2, sc3 = st.columns([2, 2, 1])
            sel_enq = sc1.selectbox("Update Enquiry Status", [f"{e['student_name']} ({e['followup_status']}) | {e['id']}" for e in enquiries])
            new_st = sc2.selectbox("New Status", ["New", "Follow-up", "Interested", "Not interested", "Pending payment", "Converted", "Closed"])
            if sc3.form_submit_button("Update Status"):
                enq_id = sel_enq.split("|")[-1].strip()
                trigger_n8n_action("enquiry-status-update", {"enquiry_id": enq_id, "followup_status": new_st})
                st.rerun()

    if st.session_state.last_demo_result:
        with st.expander("Last n8n Workflow Response", expanded=True):
            st.json(st.session_state.last_demo_result)

    # 12-Step Live Automation Progress
    st.subheader("2. Live Automation Progress (Derived from PostgreSQL State)")
    latest_stu = students[0] if students else None
    steps = [
        ("1. Enquiry Received", "✅ Successful" if enquiries else "⏳ Pending"),
        ("2. Duplicate Verification", "✅ Successful" if enquiries else "⏳ Pending"),
        ("3. GenieCampus Record Created", "✅ Simulated (Mock)" if enquiries else "⏳ Pending"),
        ("4. Payment Verified", "✅ Successful" if latest_stu else "⏳ Pending"),
        ("5. IA Number Generated", f"✅ {latest_stu['ia_number']}" if latest_stu else "⏳ Pending"),
        ("6. Invoice Generated / Queued", f"✅ {latest_stu['gimbooks_invoice_no']}" if (latest_stu and latest_stu.get("gimbooks_invoice_no")) else "⏳ Pending"),
        ("7. Google Sheets Synchronized", "✅ Simulated (Upsert)" if sheets_rows else "⏳ Pending"),
        ("8. WhatsApp Batch Identified", f"✅ Class {latest_stu['class_grade']} {latest_stu['board']}" if latest_stu else "⏳ Pending"),
        ("9. Welcome Message Prepared", "✅ Simulated" if wa_msgs else "⏳ Pending"),
        ("10. Expiring Activation Link", "✅ Generated (24h)" if latest_stu else "⏳ Pending"),
        ("11. Invoice Delivery Simulated", "✅ Simulated" if (latest_stu and latest_stu.get("gimbooks_invoice_no")) else "⏳ Pending"),
        ("12. Fee Reminder Scheduled", "✅ Daily 9AM IST" if latest_stu else "⏳ Pending"),
    ]
    st.table(pd.DataFrame(steps, columns=["Automation Step", "Live Status"]))

    # Previews
    st.subheader("3. Live Simulated Output Previews")
    p1, p2 = st.columns(2)
    with p1:
        st.markdown("**Mock Student & Fee Calculation Preview**")
        if latest_stu:
            st.json(latest_stu)
        else:
            st.info("Run Step 5 above to generate a student admission.")
    with p2:
        st.markdown("**Mock Google Sheets Sync Preview (`mock_sheets_rows`)**")
        if sheets_rows:
            st.dataframe(pd.DataFrame(sheets_rows)[["tab_name", "row_key", "updated_at"]], use_container_width=True)
        else:
            st.info("No sheet rows synced yet.")

    p3, p4 = st.columns(2)
    with p3:
        st.markdown("**WhatsApp Conversation Preview (Masked PII)**")
        if wa_msgs:
            st.dataframe(pd.DataFrame(wa_msgs), use_container_width=True)
        else:
            st.info("No WhatsApp messages simulated yet.")
    with p4:
        st.markdown("**Automation Execution & Recovery Timeline**")
        if logs:
            st.dataframe(pd.DataFrame(logs), use_container_width=True)
        else:
            st.info("No errors or execution logs yet.")


def main_dashboard():
    col_title, col_user = st.columns([4, 1])
    with col_title:
        st.title("🎓 Intellekt Academy — Admissions & Onboarding")
    with col_user:
        st.write(f"**{st.session_state.username}** (`{st.session_state.role}`)")
        if st.button("Sign Out"):
            st.session_state.token = None
            st.session_state.role = None
            st.session_state.username = None
            st.rerun()

    resp = httpx.get(f"{BACKEND_URL}/api/v1/dashboard/overview", headers=api_headers(), timeout=15.0)
    if resp.status_code == 401:
        st.session_state.token = None
        st.rerun()
    resp.raise_for_status()
    data = resp.json()
    m = data["metrics"]
    modes = data.get("integration_modes", {})

    if modes.get("test_mode"):
        st.info(
            f"🛡️ **TEST / MOCK MODE** | GenieCampus: `{modes.get('geniecampus')}` | "
            f"GimBooks: `{modes.get('gimbooks')}` | Sheets: `{modes.get('google_sheets')}` | "
            f"WhatsApp: `{modes.get('whatsapp')}` | Unofficial WA: `{'ON' if modes.get('unofficial_wa_enabled') else 'DISABLED'}`"
        )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Enquiries", m["total_enquiries"], f"{m['pending_followups']} pending")
    c2.metric("Confirmed Admissions", m["confirmed_admissions"])
    c3.metric("Fees Collected (INR)", f"₹{m['total_collected']:,.0f}")
    c4.metric("Outstanding Fees (INR)", f"₹{m['total_outstanding']:,.0f}", f"{m['overdue_payments']} overdue")

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Pending Follow-Ups", m["pending_followups"])
    c6.metric("Upcoming Due (7d)", m["upcoming_payments"])
    c7.metric("Pending Invoices (Queue)", m.get("pending_invoices", 0))
    c8.metric("Failed Operations", m["failed_workflows"])

    tab_demo, tab1, tab2, tab3, tab4 = st.tabs([
        "🧪 Live Demo Mode",
        "📋 Students & Payments",
        "🧾 Billing Queue",
        "💬 WhatsApp Delivery",
        "⚙️ Automation Monitoring",
    ])

    with tab_demo:
        render_demo_mode(data)

    with tab1:
        df_stu = pd.DataFrame(data["students"])
        if df_stu.empty:
            st.info("No confirmed admissions yet.")
        else:
            f1, f2, f3 = st.columns(3)
            search = f1.text_input("Search IA Number / Student / Parent")
            board_filter = f2.selectbox("Board", ["All"] + sorted(df_stu["board"].dropna().unique().tolist()))
            status_filter = f3.selectbox("Payment Status", ["All"] + sorted(df_stu["payment_status"].dropna().unique().tolist()))

            filtered = df_stu.copy()
            if search:
                q = search.lower()
                filtered = filtered[
                    filtered["ia_number"].str.lower().str.contains(q, na=False)
                    | filtered["student_name"].str.lower().str.contains(q, na=False)
                    | filtered["parent_name"].str.lower().str.contains(q, na=False)
                ]
            if board_filter != "All":
                filtered = filtered[filtered["board"] == board_filter]
            if status_filter != "All":
                filtered = filtered[filtered["payment_status"] == status_filter]

            st.dataframe(filtered, use_container_width=True)
            st.download_button(
                "Export Filtered CSV",
                data=filtered.to_csv(index=False).encode("utf-8"),
                file_name="intellekt_admissions_export.csv",
                mime="text/csv",
            )
            st.subheader("Payment History")
            df_pay = pd.DataFrame(data.get("payments", []))
            if not df_pay.empty:
                st.dataframe(df_pay, use_container_width=True)

    with tab2:
        bq_resp = httpx.get(f"{BACKEND_URL}/api/v1/billing-queue", headers=api_headers(), timeout=10.0)
        items = bq_resp.json().get("items", []) if bq_resp.status_code == 200 else []
        if not items:
            st.info("Billing Queue is empty.")
        else:
            st.dataframe(pd.DataFrame(items), use_container_width=True)
            pending = [i for i in items if i["status"] == "Pending"]
            if pending:
                with st.form("complete_bq"):
                    sel_id = st.selectbox("Select Pending Queue Item", [i["id"] for i in pending])
                    inv_no = st.text_input("GimBooks Invoice Number")
                    pdf_url = st.text_input("Invoice PDF URL (HTTPS)")
                    notes = st.text_input("Operator Notes")
                    if st.form_submit_button("Complete & Resume Automation"):
                        r = httpx.post(
                            f"{BACKEND_URL}/api/v1/billing-queue/{sel_id}/complete",
                            headers=api_headers(),
                            json={"invoice_number": inv_no, "invoice_pdf_url": pdf_url, "operator_notes": notes},
                        )
                        if r.status_code == 200:
                            comp = r.json()
                            trigger_n8n_action("billing-queue-complete", {
                                "ia_number": comp["ia_number"],
                                "invoice_number": inv_no,
                                "invoice_pdf_url": pdf_url,
                            })
                            st.success("Billing queue completed & WhatsApp receipt resumed!")
                            st.rerun()
                        else:
                            st.error(r.text)

    with tab3:
        df_wa = pd.DataFrame(data["whatsapp_logs"])
        if df_wa.empty:
            st.info("No WhatsApp messages logged yet.")
        else:
            st.dataframe(df_wa, use_container_width=True)

    with tab4:
        st.markdown("**Active Workflows:** `01_enquiry_and_followup` & `02_admission_payment_onboarding`")
        df_logs = pd.DataFrame(data["automation_logs"])
        if df_logs.empty:
            st.info("No automation logs recorded yet.")
        else:
            st.dataframe(df_logs, use_container_width=True)
            if st.session_state.role == "admin":
                failed_ids = df_logs[df_logs["status"] == "error"]["id"].tolist()
                if failed_ids:
                    sel_log = st.selectbox("Select Failed Log ID to Retry", failed_ids)
                    if st.button("Retry Selected Execution"):
                        r = httpx.post(f"{BACKEND_URL}/api/v1/logs/{sel_log}/retry", headers=api_headers())
                        if r.status_code == 200:
                            st.success("Marked for retry.")
                            st.rerun()
                        else:
                            st.error(r.text)


if st.session_state.token:
    main_dashboard()
else:
    login_view()
