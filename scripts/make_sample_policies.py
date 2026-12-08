"""Generate sample HR policy PDFs for a fictional company. They name no company, so they suit any
branding (APP_NAME / COMPANY_NAME in .env).

Run:  uv run python scripts/make_sample_policies.py
Replace these PDFs with your real HR documents in data/policies/ at any time.
"""

from pathlib import Path

from fpdf import FPDF

OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "policies"

# Each document: list of chapters; each chapter: (heading, [(subheading, [paragraphs])])
HANDBOOK = [
    ("1. Introduction", [
        ("1.1 Purpose of this Handbook", [
            "This handbook explains the core policies that apply to all full-time employees of "
            "the company. It is maintained by the HR team and reviewed every year. "
            "Where a local law gives an employee more favourable terms, the law prevails.",
        ]),
        ("1.2 Who to Contact", [
            "Questions about this handbook can be raised with your HR Business Partner or logged "
            "as an HR inquiry through the HR self-service portal. HR aims to respond within two "
            "working days.",
        ]),
    ]),
    ("2. Working Hours and Remote Work", [
        ("2.1 Standard Working Hours", [
            "The standard working week is 40 hours, Monday to Friday. Core collaboration hours are "
            "11:00 to 16:00 local time, during which employees are expected to be reachable.",
        ]),
        ("2.2 Hybrid and Remote Work Eligibility", [
            "Employees who have completed their probation period may work remotely up to three days "
            "per week, subject to manager approval. Employees on probation are expected to work from "
            "the office at least four days per week to support onboarding.",
            "Fully remote arrangements require approval from the department head and HR, and are "
            "reviewed every six months.",
        ]),
        ("2.3 Remote Work Equipment Allowance", [
            "Eligible remote or hybrid employees may claim a one-time home office allowance of up to "
            "Rs. 15,000 for a chair, desk or monitor. Claims must be submitted through the expense "
            "process within 60 days of the remote work approval, with original receipts.",
            "Internet charges are reimbursed up to Rs. 1,000 per month for approved hybrid or remote "
            "employees.",
        ]),
    ]),
    ("3. Leave Policy", [
        ("3.1 Annual Leave", [
            "Full-time employees are entitled to 18 days of paid annual leave per calendar year. "
            "Annual leave accrues at 1.5 days per completed month of service.",
            "Up to 10 days of unused annual leave may be carried forward to the next calendar year. "
            "Any balance above 10 days lapses on 31 December and is not encashed.",
        ]),
        ("3.2 Sick Leave", [
            "Employees are entitled to 12 days of paid sick leave per calendar year. Sick leave does "
            "not carry forward.",
            "A medical certificate from a registered practitioner is required for sick leave of more "
            "than two consecutive working days. The certificate must be uploaded to the HR portal "
            "within five working days of returning to work.",
        ]),
        ("3.3 Casual Leave", [
            "Employees receive 6 days of casual leave per calendar year for personal matters. Casual "
            "leave cannot be combined with annual leave for more than 5 consecutive days and does "
            "not carry forward.",
        ]),
        ("3.4 Parental Leave", [
            "Birthing parents are entitled to 26 weeks of paid maternity leave. Non-birthing parents "
            "are entitled to 4 weeks of paid paternity leave, to be taken within six months of the "
            "child's birth or adoption.",
        ]),
        ("3.5 How to Apply for Leave", [
            "Planned leave must be applied for in the HR portal at least 3 working days in advance "
            "and approved by the reporting manager. Unplanned sick leave must be informed to the "
            "manager before 10:00 on the day of absence and applied for in the portal on return.",
        ]),
        ("3.6 Leave During Probation", [
            "Employees on probation (the first 3 months of service) accrue annual leave but may take "
            "at most 3 days of annual leave during probation. Sick leave is available from the first "
            "day of employment.",
        ]),
    ]),
    ("4. Code of Conduct", [
        ("4.1 Professional Behaviour", [
            "Employees are expected to treat colleagues, customers and partners with respect. "
            "Harassment or discrimination of any kind is not tolerated and should be reported to HR "
            "or through the confidential ethics helpline.",
        ]),
    ]),
]

BENEFITS = [
    ("1. Medical Insurance", [
        ("1.1 Coverage", [
            "All full-time employees are covered under the group medical insurance policy from their "
            "date of joining. The policy is a family floater with a sum insured of Rs. 5,00,000 per "
            "year, covering the employee, spouse and up to two children.",
            "Dependent parents or parents-in-law can be added as an optional top-up at the "
            "employee's cost, deducted from monthly salary.",
        ]),
        ("1.2 Enrolment Window", [
            "New employees must add dependents in the HR portal within 30 days of joining. After "
            "this window, dependents can only be added at the annual renewal in April, or within "
            "30 days of a life event such as marriage or the birth of a child.",
        ]),
        ("1.3 Cashless Hospitalisation and Claims", [
            "Cashless treatment is available at network hospitals by showing the insurance e-card. "
            "For planned hospitalisation, pre-authorisation must be requested at least 48 hours in "
            "advance. Reimbursement claims for non-network hospitals must be filed within 30 days "
            "of discharge.",
        ]),
        ("1.4 Exclusions", [
            "Cosmetic procedures, non-prescribed supplements and treatment outside India are not "
            "covered. Pre-existing conditions are covered from day one under the group policy.",
        ]),
    ]),
    ("2. Expense Reimbursement", [
        ("2.1 Eligible Expenses", [
            "Employees are reimbursed for reasonable expenses incurred for approved business "
            "purposes, including travel, accommodation, client meals and pre-approved training.",
        ]),
        ("2.2 Expense Limits", [
            "Domestic air travel is booked in economy class. Hotel stays are reimbursed up to "
            "Rs. 6,000 per night in metro cities and Rs. 4,000 per night elsewhere. Meals during "
            "business travel are reimbursed up to Rs. 1,500 per day. Local cab travel for business "
            "is reimbursed at actuals with receipts.",
        ]),
        ("2.3 Submission Deadline and Receipts", [
            "Expense claims must be submitted in the expense portal within 30 days of the expense "
            "date. Original itemised receipts are required for every expense above Rs. 500. Claims "
            "submitted after 30 days require written approval from the department head and may be "
            "rejected.",
        ]),
        ("2.4 Approval Workflow", [
            "Claims are approved first by the reporting manager and then verified by Finance. "
            "Approved claims are paid with the next monthly salary cycle.",
        ]),
        ("2.5 Non-Reimbursable Expenses", [
            "Alcohol, personal entertainment, traffic fines, upgrades to business class without "
            "approval and expenses without valid receipts are not reimbursed.",
        ]),
    ]),
    ("3. New Joiner Onboarding", [
        ("3.1 First Week Checklist", [
            "In the first week, new joiners should collect their laptop and ID card, complete the "
            "mandatory security and code of conduct training, add insurance dependents and set up "
            "their bank details in the HR portal.",
        ]),
    ]),
]


class PolicyPDF(FPDF):
    def __init__(self, title: str):
        super().__init__()
        self.doc_title = title
        self.set_auto_page_break(auto=True, margin=18)

    def header(self):
        self.set_font("Helvetica", "I", 8)
        self.cell(0, 8, f"Sample HR policy (fictional) - {self.doc_title}", align="R")
        self.ln(10)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.cell(0, 8, f"Page {self.page_no()}", align="C")


def build(filename: str, title: str, chapters) -> Path:
    pdf = PolicyPDF(title)
    for chapter, sections in chapters:
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 15)
        pdf.multi_cell(0, 9, chapter, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        for heading, paragraphs in sections:
            pdf.set_font("Helvetica", "B", 12)
            pdf.multi_cell(0, 8, heading, new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", "", 11)
            for para in paragraphs:
                pdf.multi_cell(0, 6, para, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
            pdf.ln(3)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / filename
    pdf.output(str(path))
    return path


if __name__ == "__main__":
    for p in (
        build("Employee_Handbook.pdf", "Employee Handbook", HANDBOOK),
        build("Benefits_and_Expense_Policy.pdf", "Benefits and Expense Policy", BENEFITS),
    ):
        print("Created", p)
