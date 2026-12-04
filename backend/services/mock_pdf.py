"""Pure-Python minimal PDF 1.4 generator for Demo Mock Invoices (no external dependencies)."""


def _escape_pdf_text(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def generate_mock_invoice_pdf(
    invoice_number: str,
    ia_number: str,
    student_name: str,
    parent_name: str,
    agreed_fee: float,
    amount_paid: float,
    balance_fee: float,
    payment_date: str,
) -> bytes:
    lines = [
        "INTELLEKT ACADEMY - MOCK / TEST RECEIPT",
        "MOCK / TEST ONLY - NOT AN OFFICIAL RECEIPT",
        "--------------------------------------------------",
        f"Receipt Number : {invoice_number}",
        f"Admission ID   : {ia_number}",
        f"Student Name   : {student_name}",
        f"Parent Name    : {parent_name}",
        f"Payment Date   : {payment_date}",
        "--------------------------------------------------",
        f"Total Agreed Fee : INR {agreed_fee:,.2f}",
        f"Amount Paid      : INR {amount_paid:,.2f}",
        f"Remaining Balance: INR {balance_fee:,.2f}",
        "--------------------------------------------------",
        "Generated via DocuMind AI Mock Mode for demo only.",
    ]

    content_ops = ["BT", "/F1 12 Tf", "50 760 Td", "18 TL"]
    for idx, line in enumerate(lines):
        esc = _escape_pdf_text(line)
        if idx == 0:
            content_ops.append(f"({esc}) Tj")
        else:
            content_ops.append(f"T* ({esc}) Tj")
    content_ops.append("ET")
    stream_bytes = "\n".join(content_ops).encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
        + stream_bytes
        + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(pdf)
