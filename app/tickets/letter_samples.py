"""Starting wording for the HR letters. These are samples only: the HR team edits them under
Employee records, Letter templates, and the wording must be approved by HR or your lawyer before use."""

APPOINTMENT = """Dear {{name_with_title}},

With reference to your application and the discussions we had with you, we are pleased to appoint you as **{{position}}** in the **{{department}}** department at our **{{work_location}}** centre, on the terms and conditions below.

# 1. Date of joining
Your appointment is effective from **{{date_of_joining}}**. Your employee ID is **{{employee_id}}**.

# 2. Reporting
You will report to {{reporting_to}} or to any other person the management may name from time to time.

# 3. Remuneration
Your annual salary is **{{annual_ctc}}** ({{annual_ctc_words}}), broken up as in the annexure below. Statutory deductions and contributions that apply will be made as required by law.

# 4. Probation
You will be on probation for **{{probation_months}} months** from the date of joining. The probation may be extended, and your confirmation will be communicated to you in writing.

# 5. Working hours
Your normal working hours are {{working_hours}}. You may be asked to work in shifts or at other centres when the work requires it.

# 6. Notice period
Either side may end this employment by giving **{{notice_days}} days'** written notice, or salary in lieu of the notice period.

# 7. Conduct and confidentiality
You will follow the policies and code of conduct of {{org_name}} and keep patient, business and other confidential information secret, during and after your employment.

# 8. Acceptance
Please sign and return the copy of this letter as your acceptance.

We welcome you to {{org_name}} and wish you a successful career with us.

{{signature}}

# Annexure: salary breakup
{{breakup_table}}

{{acceptance}}"""

APPOINTMENT_CONTRACT = """Dear {{name_with_title}},

We are pleased to engage you as **{{position}}** in the **{{department}}** department at our **{{work_location}}** centre on a contract basis, on the terms below.

# 1. Term
The contract starts on **{{date_of_joining}}**. It will end on the date stated in the contract agreement unless it is ended earlier as described below or extended in writing. Your employee ID is **{{employee_id}}**.

# 2. Reporting
You will report to {{reporting_to}}.

# 3. Fees
You will be paid a consolidated annual amount of **{{annual_ctc}}** ({{annual_ctc_words}}), which is **{{monthly_ctc}}** a month, less tax deducted at source and other deductions required by law. No other allowance or benefit is payable unless it is stated in writing.

# 4. Working hours
{{working_hours}}.

# 5. Ending the contract
Either side may end the contract by giving **{{notice_days}} days'** written notice.

# 6. Confidentiality
You will keep patient, business and other confidential information secret, during and after the contract.

This engagement does not create a permanent employment. Please sign and return the copy of this letter as your acceptance.

{{acceptance}}"""

APPOINTMENT_INTERN = """Dear {{name_with_title}},

We are pleased to offer you an internship as **{{position}}** in the **{{department}}** department at our **{{work_location}}** centre.

# 1. Period
The internship starts on **{{date_of_joining}}** and runs for the period agreed with you. Your ID is **{{employee_id}}**.

# 2. Reporting
You will work under {{reporting_to}}.

# 3. Stipend
You will receive a stipend of **{{monthly_ctc}}** a month, less deductions required by law.

# 4. Working hours
{{working_hours}}.

# 5. Conduct and confidentiality
You will follow the policies of {{org_name}} and keep patient and business information confidential, during and after the internship.

This internship does not guarantee employment. Please sign and return the copy of this letter as your acceptance.

{{acceptance}}"""

CONFIRMATION = """Dear {{name_with_title}},

We are pleased to inform you that, on a review of your performance during your probation as **{{position}}** in the **{{department}}** department at the **{{work_location}}** centre, you are confirmed in the service of {{org_name}} with effect from **{{confirmation_date}}**.

All other terms and conditions of your appointment remain the same.

We thank you for your contribution and wish you continued success."""

INCREMENT = """Dear {{name_with_title}},

We are pleased to inform you that, in recognition of your performance, your annual salary is revised to **{{annual_ctc}}** ({{annual_ctc_words}}) with effect from **{{effective_date}}**. Your previous annual salary was {{previous_ctc}}.

Your revised salary breakup is below.

{{breakup_table}}

All other terms and conditions of your employment remain the same. We thank you for your efforts and look forward to your continued contribution."""

EXPERIENCE = """TO WHOMSOEVER IT MAY CONCERN

This is to certify that **{{name_with_title}}** (employee ID {{employee_id}}) worked with {{org_name}} as **{{position}}** in the **{{department}}** department at our **{{work_location}}** centre from **{{date_of_joining}}** to **{{last_working_day}}**.

During this period, we found the conduct and work of {{name}} to be satisfactory.

We wish {{first_name}} every success in the future."""

RELIEVING = """Dear {{name_with_title}},

With reference to your resignation dated **{{resignation_date}}**, your resignation has been accepted and you are relieved from the services of {{org_name}} at the close of working hours on **{{last_working_day}}**.

You held the position of **{{position}}** in the **{{department}}** department at the **{{work_location}}** centre. Your employee ID was **{{employee_id}}**.

Your full and final settlement will be made as per the company's policy and applicable law. Please return all company property, identity cards and documents in your possession, and continue to keep confidential information secret.

We thank you for your services and wish you every success."""

SAMPLES = [
    # key, kind, name, employee type, statuses, include inactive, subject, body, salary breakup
    ("appointment", "appointment", "Appointment: general", "", ["Probation", "Confirmed", "Contract"], False,
     "Letter of appointment", APPOINTMENT, "Basic | 50\nHouse Rent Allowance | 20\nSpecial Allowance |"),
    ("appointment_contract", "appointment", "Appointment: contract", "Contract", ["Contract", "Probation"], False,
     "Letter of engagement (contract)", APPOINTMENT_CONTRACT, ""),
    ("appointment_intern", "appointment", "Appointment: intern", "Intern", ["Probation", "Contract"], False,
     "Letter of internship", APPOINTMENT_INTERN, ""),
    ("confirmation", "confirmation", "Confirmation: general", "", ["Probation"], False,
     "Confirmation of employment", CONFIRMATION, ""),
    ("increment", "increment", "Increment: general", "", ["Confirmed", "Contract"], False,
     "Revision of salary", INCREMENT, "Basic | 50\nHouse Rent Allowance | 20\nSpecial Allowance |"),
    ("experience", "experience", "Experience: general", "", ["Notice period"], True,
     "Experience certificate", EXPERIENCE, ""),
    ("relieving", "relieving", "Relieving: general", "", ["Notice period"], True,
     "Relieving letter", RELIEVING, ""),
]
