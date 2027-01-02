# Administrator guide

For the person who sets DiagTrack up for the organisation and keeps its lists up to date. Everything here is done on
screen in the browser; no programming is needed.

Sign in as an administrator. The side menu then shows extra items under **Administer**:

- **Masters and rules**: the unified native management hub with dedicated multi-line pill tabs for all 13 administrative entities: Centres, Departments, Categories & questions, SLA policies, Escalation rules, Users & access, Sign-in locks, Vendors, Equipment register, Preventive maintenance schedules, Sent alerts, Ticket history audit trail, and Vendor calls. Features native tables, instant auto-submitting filters, multi-column sorting, search, pagination, and modal quick-add dialogs in one cohesive interface.
- **Insurance** (under **Oversee**, only for administrators and people you give Insurance access): every insurance policy with its dates and documents. See section 7a.
- **Employee records** (under **Oversee**, only for administrators and people you give Employee records access): every employee's details and documents. See section 7b.
- **Daily consumption** (under **Oversee**, only for administrators and people you give its permissions): each centre's daily entry, reports and the stock of contrast and films. See section 7c.
- **Import from Excel**: add or change centres, vendors, departments, people, equipment and insurance policies from one workbook.
- **Backups**: backup folders, schedules, retention, Back up now, restores and moving to another server.
- **Message templates**: the wording of email, SMS, WhatsApp and Telegram alerts, and which alerts go out on each channel.
- **Settings and health**: alerts, mail server, Telegram bot, scheduled reports, branding, and a check that the system is healthy.

## 1. First-day setup

Do these in order. Departments, categories, SLA times and escalation rules are already filled in with sensible
starting values, so most of the work is centres, people and equipment. With more than a handful of each, steps 2 to
5 are quickest with **Import from Excel** (section 14): one workbook for all of them.

1. **Settings and health:** check the organisation name, fill in "address of this system", and save.
2. **Centres:** add every centre (section 2).
3. **Users:** add the department heads, agents, managers and staff (section 4). Tick the right centres and
   departments on each.
4. **Departments:** set the head of each department (section 3).
5. **Vendors and Equipment:** add the service vendors, then each machine with its AMC expiry date (section 6).
6. **Mail server:** fill it in and send yourself a test email, then switch on email alerts (section 7).
7. **Backups:** check that the backup folder shows "Up to date", press **Check folder**, and tick who else should
   be alerted about backups (section 13).
8. Ask one person at one centre to raise a test ticket and follow it through to closed.

## 2. Centres

*Masters and rules, Centres*

| Field | What to enter |
| --- | --- |
| Name | The centre's name, for example Kukatpally |
| Short code | 2 to 5 capital letters, for example KKP. It starts every ticket number of that centre: KKP-000123. It cannot be changed once the centre has tickets |
| City | Optional |
| Active | Untick when a centre closes. Its old tickets stay and can still be reported on |

**When a new centre opens:** add the centre, add its machines (section 6), then open each person who works there or
looks after it (section 4) and tick the new centre.

## 3. Departments and categories

*Masters and rules, Departments*

| Field | Meaning |
| --- | --- |
| Name | IT, Biomedical, Facilities and so on |
| Head | Receives tickets nobody has been assigned, and escalations. Set this for every department |
| How tickets are assigned | **Round robin:** each agent in turn. **Least loaded:** the agent with the fewest open tickets. **Manual:** the head assigns every ticket |
| Receives equipment tickets | Tick for Biomedical only. Any ticket where a machine is chosen goes here, whatever the category |
| Active | Untick to stop new tickets going to this department |

The starting departments are IT, Biomedical, Facilities, Stores and purchase, HR and admin, Finance and billing, and
Quality.

*Masters and rules, Categories*: a category is what staff pick under "What is it about?" when they raise a ticket.
The category decides which department gets the ticket.

| Field | Meaning |
| --- | --- |
| Name | For example "Computer or printer" |
| Department | Tickets in this category go to this department |
| Default priority | The priority a new ticket starts with, P1 to P4 |
| Ask which equipment | Tick to show the machine list for this category |
| Extra questions | Further boxes shown for this category, for example "Error code" or "Room number". Each can be text, a number or a pick list, and can be made compulsory |

**Adding a new department:** add the department and its head, add its categories, then tick the department on each
of its agents (section 4).

## 4. Users and what each role can do

*Masters and rules, Users.* Give each person a user name and a first password. They can change the password and add a
photo themselves, under their name at the top right.

| Role | Can do | Sees |
| --- | --- | --- |
| Requester | Raise tickets (only for the departments assigned to them, when any are), reply, raise the priority once, confirm a fix or reopen, cancel before work starts | Own tickets |
| Agent | Everything a requester can, plus start work, hold, resolve, transfer, log vendor calls, write internal notes, bulk ticket actions | Tickets of their departments at their centres |
| Department head | Everything an agent can, plus assign and reassign, change priority, cancel, bulk reassign/status | All tickets of their departments |
| Centre manager | Raise, reply, internal notes, dashboards, centres, reports, equipment | All tickets of their centres |
| Area manager | Same as centre manager, plus transfer tickets between departments | All tickets of their centres |
| Management | View only: dashboards, centres, reports, equipment, every ticket | Everything |
| Administrator | Everything, plus Masters and rules and Settings | Everything |

For each person:

- **Centres:** where they work (requesters, managers) or which centres they cover (agents). An agent with no centre
  ticked covers every centre.
- **Departments:** for agents and department heads, the teams they work in. For a requester, optional: when departments
  are ticked, the person can raise tickets only for the categories of those departments, and the list on Raise a ticket
  shows only those. With none ticked a requester sees every category. Centres limit which centres they can raise for.
- **Employee records access and Daily consumption permissions:** extra settings that sit on top of the role. See
  sections 7b and 7c.
- **Email, mobile, and Telegram Chat ID:** needed for email, SMS, WhatsApp and Telegram alerts. Write the mobile number with the country code (e.g. 919876543210).
- **When someone leaves:** untick **Active**. Do not delete people; their name stays on the tickets they handled.
- **Forgotten password:** open the person and use the link in the password line to set a new one. Changing a password automatically invalidates all existing active sessions on other devices.
- **Sign out other sessions:** users can click "Sign out other sessions" on My Profile to revoke all other active sign-in sessions immediately.
- **Password rules:** a new password must be at least **12 characters**, not a common password (such as `password1234`),
  not only digits, and not too like the person's name or user name. This applies when you add a person, when you set a
  new password for one, when people change their own, and in the user import. Existing passwords keep working until
  they are changed. To change the minimum, set `PASSWORD_MIN_LENGTH` in the settings file (Docker: `.env`; Windows:
  `diagtrack.conf`) and restart.
- **Signed out when unused:** a person who has not used DiagTrack for **60 minutes** is signed out and sees a note on the
  sign-in page, so a page left open on a shared or unlocked computer cannot be used by someone else. The page's own
  automatic refreshes do not count as use. Everyone is signed out after 8 hours in any case. Set
  `IDLE_TIMEOUT_MINUTES` to another number of minutes, or to `0` to turn this off, and restart.
- **Too many wrong passwords:** after 5 wrong passwords in 15 minutes, sign-in for that user name pauses for 15
  minutes, and administrators get an alert. 20 wrong passwords from one computer pause that computer too. The
  **Sign-in** column on the Users list shows who is paused. To let someone in sooner: tick them, choose **Unlock
  sign-in for the selected people** and press **Go**. Setting a new password through **Forgot your password** also
  lifts the pause. **Masters and rules, Sign-in locks** lists every current pause and count.

## 5. SLA times and escalation

*Masters and rules, SLA times.* Times are in minutes on a 24-hour, 7-day clock and can be changed directly in the
list.

| Priority | First response within | Resolve within |
| --- | --- | --- |
| P1 Critical | 15 minutes | 240 minutes (4 hours) |
| P2 High | 30 minutes | 480 minutes (8 hours) |
| P3 Medium | 120 minutes (2 hours) | 1,440 minutes (24 hours) |
| P4 Low | 240 minutes (4 hours) | 4,320 minutes (3 days) |

The four rows with no department are the default for everyone. To give one department its own times, add a row and
choose that department. Changes apply to tickets raised afterwards.

How the clock behaves:

- It runs day and night, and pauses while a ticket is on hold.
- A transfer to another department starts a new clock for that department.
- The background worker evaluates SLA response and resolution deadlines at the database level on every round.
- If nobody starts work within the response time, the ticket moves to the department head.
- A ticket marked "Patient services are stopped" becomes P1 and alerts the department head, centre manager and area
  manager at once.

*Masters and rules, Escalation rules.* Each rule says: when this much of the response or resolution time has been
used, alert these people. The starting rules:

| Rule | When | Who is alerted |
| --- | --- | --- |
| Resolution deadline close | 75% of the resolution time used | Owner and department head |
| Response time missed | 100% of the response time, and nobody has started | Department head |
| Resolution time missed | 100% of the resolution time | Department head and centre manager |
| Still open well past the deadline | 150% of the resolution time | Department head, centre manager and area manager |

Untick **Active** to switch a rule off. Put P1,P2 in "Priorities" to make a rule apply only to those.

## 6. Equipment, vendors, AMC, PM calendar and CAMC guarantees

*Masters and rules, Vendors:* the service companies, with contact person and phone.

*Masters and rules, Equipment:* one row per machine per centre, with name, make, model, serial number, vendor,
**AMC expiry date**, **Uptime guarantee %**, **Penalty rate per day**, and **Annual CAMC cost**.

What DiagTrack does with them:

| Feature | Where | What it does |
| --- | --- | --- |
| Downtime | Equipment, Machines | When staff tick "It is not working at all right now", the downtime clock starts. It stops when the ticket is resolved. Uptime is shown for 30 and 90 days |
| Preventive Maintenance (PM) | Equipment, Preventive maintenance | Recurring maintenance calendar (monthly, quarterly, half-yearly, annual). Auto-generates tickets before deadlines and advances schedule upon resolution |
| CAMC Uptime & Penalties | Equipment, CAMC uptime & penalties | Calculates contractual uptime guarantees (e.g. 95% or 98%), permissible downtime vs actual outage, and automatic penalty deduction summaries |
| Vendor calls | Equipment ticket page | The team logs when they called the vendor and when the engineer arrived |
| Vendor response | Equipment, Vendor response | Each vendor's calls and average time to arrive, last 90 days |
| AMC renewals | Equipment, AMC renewals | Contracts ending soon. The equipment department head and administrators are alerted 60, 30 and 7 days before, and on the day it ends |
| Repeat faults | Equipment, Repeat faults | Machines with 3 or more tickets in 90 days, worth a root-cause review |
| QR labels | Equipment, Print QR labels | A printable sheet, one label per machine. Scanning a label with a phone opens Raise a ticket with the centre and machine already chosen |

### Preventive Maintenance (PM) Calendar & Auto-Tickets
1. **Adding a PM Schedule:** Open any machine's detail page under *Equipment*, scroll to *Preventive maintenance schedules*, and click *+ Add new PM schedule*.
2. **Parameters:**
   - **Title:** e.g., "Quarterly RF & Calibration Check" or "Monthly Helium Monitoring".
   - **Frequency:** Monthly (1 mo), Quarterly (3 mo), Half-yearly (6 mo), or Annual (12 mo).
   - **Target Due Date:** The initial target deadline.
   - **Advance Notice:** Days prior to the due date when DiagTrack should automatically raise the ticket (default: 7 days).
   - **Assigned Engineer / Agent:** Optional designated biomedical engineer. If left unassigned, routes according to the equipment team head / department rules.
   - **Checklist / Service SOP:** Manufacturer checklist or calibration guidelines automatically included in the generated ticket body.
3. **Automated Lifecycle:**
   - The background worker evaluates active PM schedules daily and generates an automated ticket under category `Preventive Maintenance` (Priority P3, or P2 if already overdue).
   - When the ticket is resolved, DiagTrack automatically sets `last_performed_at` to the resolution date and advances `next_due_date` by the schedule's frequency months.

### Vendor CAMC Uptime Guarantees & Penalty Calculator
1. **Contract Parameters on Equipment:**
   - In *Masters and rules, Equipment*, configure:
     - **Uptime guarantee %:** Contractual uptime SLA (default: 95.00%).
     - **Penalty per day (₹):** Fixed deduction rate per 24 hours of excess downtime beyond allowable limits.
     - **Annual CAMC cost (₹):** Contract value used for pro-rata penalty calculation if a daily rate is not specified.
2. **Penalty Formula:**
   - Total Available Hours: Total days × 24 hours.
   - Permissible Downtime: Total hours × (1 - Guarantee % / 100).
   - Excess Downtime Hours: max(0, Actual Outage Hours - Permissible Downtime).
   - Excess Downtime Days: Excess Hours / 24.
   - Penalty Amount:
     - When daily penalty rate is set: Excess Days × Daily Penalty Rate.
     - When annual CAMC cost is set: (Excess Hours / 8760) × Annual CAMC Cost.
3. **Audit Screen:** Navigate to *Equipment → CAMC uptime & penalties* to inspect compliance across 30, 90, 180, or 365 days with instant deduction summaries for vendor invoices.

For the QR labels, first fill in "address of this system" in Settings, then choose a centre on the Machines tab and
press **Print QR labels**. Print on A4, cut along the dashed lines and stick one on each machine. Each machine's own
page also shows its QR code, the address it opens, a **Print label** button and **Download PNG** for a sticker
printer.

## 7. Alerts

*Settings and health, Alert channels.* Switches for each:

| Switch | What it does |
| --- | --- |
| In-app alerts (bell) | The bell at the top of every screen |
| Email alerts | Emails for every alert. Needs the mail server below |
| SMS alerts | Instant SMS text alerts. Needs an SMS provider and internet |
| WhatsApp alerts | Instant WhatsApp alerts. Needs a WhatsApp Business provider and internet |
| Telegram alerts | Instant messages sent via Telegram bot to individual users or default group |

These switches turn a whole channel on or off. By default, all enabled communication channels send alerts for every ticket update (configured under Message templates in section 8).
| Alert the area manager on every new ticket | When off, area managers hear only about P1 tickets and escalations |
| Alert centre and area managers when a ticket is closed | Managers see each closure at their centres |
| Pop-up messages on screen | New tickets, closures, escalations, mentions and AMC warnings slide in at the bottom right of the screen |

Who gets which alert:

| Event | Who is alerted |
| --- | --- |
| New ticket | The owner, or the department head if nobody is assigned yet; the area manager. For P1 also the department head and centre manager |
| Assigned / Reassigned | The newly assigned owner and the ticket requester |
| Work started / resumed | The ticket requester |
| On hold | The ticket requester |
| Reply (public comment) | The requester, the owner (or the head if unassigned) |
| Internal note | The owner and the department head |
| @mention | The person mentioned, if they can see the ticket |
| Resolved | The requester (asked to confirm) and the owner |
| Closed | The owner, department head, requester, and centre and area managers |
| Reopened | The owner, department head, and requester |
| Cancelled | The owner and requester |
| Transferred | The new department head / new owner, and the requester |
| Priority changed | The owner, department head, and requester |
| Vendor call / visit | The owner and department head |
| Escalation | As set in the escalation rules |
| AMC ending | Equipment department head and administrators |

**Mail server.** Get these from whoever provides your email: server name, port, security, user name, password, and
the "send from" address. Save, then press **Send me a test email**. The test goes to the email address on your own
user record.

**SMS and WhatsApp.** DiagTrack sends through a provider you subscribe to. From the provider's API page you need three
things:

| Setting | What it is | Example shape |
| --- | --- | --- |
| Gateway address | The web address messages are sent to | `https://api.provider.example/v1/send` |
| Headers | The key that identifies your account, one per line | `Authorization: Bearer YOUR-KEY` |
| Message format | The text the provider expects, with `{to}` for the mobile number and `{message}` for the text | `{"to": "{to}", "text": "{message}", "sender": "PRMDNI"}` |

Save, then press **Send me a test SMS** or **Send me a test WhatsApp**. If it fails, the provider's reason is shown.
In India, SMS needs a registered sender ID and approved templates (DLT), and WhatsApp needs an approved Business
account; the provider guides you through both.

**Telegram.** DiagTrack sends alerts via a Telegram bot:
1. Message `@BotFather` on Telegram to create a bot and copy the bot token.
2. In Settings, paste the **Telegram bot token** (saved visibly so you can verify it anytime).
3. Enter the **Default Chat ID** (the group chat ID or default recipient chat ID; for groups this typically begins with `-100`). If an individual user doesn't have a personal Chat ID in their profile, alerts route directly to this group/channel.
4. Turn on the **Telegram alerts** switch, save, and press **Send me a test Telegram**.
5. *Note on Telegram anti-spam policy:* A Telegram bot cannot message a user or group until the user opens the bot in Telegram and clicks **Start** (or sends `/start`). For group chats, add the bot as a group member first.
6. Individual users can also specify their personal Telegram Chat ID in **My profile** and test delivery using the **Test Telegram alert** button.

## 7a. Insurance

Open **Insurance** under **Oversee**. Each row is one policy: the type of cover (Fire, Building, Equipment and so on),
where it applies, the insurer, the dates and the status: Active, Expiring soon, Expired, Renewed or Cancelled.

**Adding a policy** (administrators and people with Manage access). Choose **Add policy**. The type of cover, insurer, policy number, start date,
expiry date and at least one document are required. **Centres**, **Responsible** and **Machines covered** are lists of tick boxes
with **Select all**, **Clear** and a search box; tick none of the centres for a policy that covers every centre or the head office.
Once centres are ticked, the machine list shows only their machines. **Covers** is a free line for what the policy covers
(for example Building and contents, MRI room); it shows in the list and can be searched. **+1 year** beside the expiry date fills in
a date one year after the start. Unusual dates (a policy over three years or under a month long, one that has already ended, or a
premium date outside the policy) show a yellow note while you type and again after saving; they never stop you saving. A policy
with the same insurer, policy number and start date as one already in the register is refused, so nothing is entered twice.
Documents may be PDF, JPG, PNG or WebP, up to 20 MB each; add more later for endorsements or receipts. Every policy keeps at least one document.

**Next premium due** is for policies paid in instalments. Enter the date of the next instalment; a reminder goes out 7 days before and on
the day, to the same people as the expiry reminders (the amount is never in the message). After paying, change the date to the next
instalment and the reminders start again. If the date has passed and nobody has moved it, one more alert goes out the day after, marked overdue, and then no more; a date that was already more than 30 days old when first recorded is not announced. Leave it empty for a policy paid once a year.

**Licences and certificates.** The **Licences** tab of the Insurance page keeps the licences, registrations and
certificates that run out: AERB licence, biomedical waste authorisation, fire NOC, pollution control consent, lift or trade
licence, NABL and so on. The same people see it (administrators and anyone with Insurance access) under the same levels; it
has no money fields. **Add licence** takes the name (suggestions are offered, any name works), the authority, number, centres
(none means every centre), an optional machine, issued and valid-until dates, responsible people, an optional first reminder and
the document (required, as for policies). **Renew** continues the dates from the end of the old one for the same length and
marks the old one Renewed. Reminders go to the same people as insurance: the first one 90 days before it ends (or the licence's
own number), then 30 days, 7 days, the last day and the day after if it was not renewed, each once. A licence that is
no longer needed can be marked Closed, which stops reminders. The Home page's Insurance card also counts licences and certificates that are expired or ending soon and lists the most urgent, limited to what the person may see. Documents open in the same in-app viewer. The list has filters
and an Excel export. Each licence page has a **Change history** (who changed which date, number, centre or document, and
renewals), as policies do; money is not involved. Licences are archived and restored the same way as policies; only an administrator deletes one for good.

**Uninsured machine check.** Give a machine its **value** (Masters, Equipment; optional). On the **Coverage grid** tab, a
panel lists every active machine worth at least the amount in Settings (**Flag uninsured machines worth at least**, default
₹10,00,000; 0 switches the check off) that is not listed on any current policy. Expired or cancelled policies do not count.
A blanket policy counts when you tick **Covers every machine at these centres** on it (every centre when none is ticked); otherwise add the machines to the policy to clear the flag. The Home
card shows the number and the weekly summary lists them. Values show only to people who may see money figures.

**Weekly insurance summary.** Every Monday each administrator and each person with Insurance access gets one email listing
what needs attention in what they may see: premiums due or overdue, policies expired and not renewed or ending soon, licences
and certificates expired or ending soon, claims still open, and centres with no current expected cover. People with View own
see only their centres and the all-centre items. Nothing is sent to a person when nothing needs attention. Switch it off in
Settings (**Weekly insurance summary email on Monday**). It needs an email address on the user.

**Claims.** Each policy page has a **Claims** panel. People with Manage access (and administrators) choose **Add a claim**:
date of the incident (not in the future), what happened in a line, the machine (from the policy's machines, or the centre's
machines), the insurer's claim number, the date filed, status (Filed, Under review, Approved awaiting payment, Settled,
Rejected, Withdrawn) and, if money is shown, the amount claimed and settled. An incident outside the policy dates is saved with
a yellow warning. Edit the claim as it moves along; status changes are written to the policy's change history. Only an
administrator can remove a claim. The **Claims** tab of the register lists every claim the person may open, open ones by
default (filter by status, search, Excel), with a count of open claims on the tab. Amounts follow the same rule as other money
figures, and the history says only "amounts changed".
A claim may carry documents (the claim form, photos, estimates, the insurer's letter): choose files when adding or editing the claim, open them in the same viewer, and remove them from the claim's edit page. They are optional, follow the policy's access rules, and additions and removals appear in the policy's change history.

**Insurance on the Home page.** People with Insurance access see an Insurance card on Home: how many policies have expired
without being renewed, how many end within the reminder period, premiums due within 14 days or overdue, centres missing an
expected cover, and policies without a document, followed by the six that need attention first (premiums, then expired, then
those ending soonest). It shows only the policies that person may open, and never the money figures.

**Change history.** The policy page lists what changed, who did it and when: policy added, dates, insurer, centres, people
or machines changed, documents added or removed, renewed, cancelled, and changes made by the Excel import. Sum insured, premium
and notes are recorded as "changed" only, never with their values, so everyone who can open the policy may read the history.
The history is kept for good, also if the policy is later deleted (the lines keep the policy's name).

**Home card.** The Insurance and licences card on Home now says how many items need action in total (expired or ending
policies and licences, premiums due, claims waiting too long) and has a tile for open claims.

**Ticking policies.** People with Manage access can tick policies in the Policies list (the box in the header ticks the whole
page). A bar appears with: Add as responsible or Remove (choose the person first), Download Excel (only the ticked policies) and
Archive. Each change is written to the policy's history.

**Premiums tab.** For people who may see money. Premium by type of cover for each financial year (April to March; a policy
counts in the year it starts), a bar for each year's total with the change on the year before, a centre filter and Excel. Policies
with no premium recorded and archived policies are left out.

**Claims: progress and chasing.** Each open claim shows Filed, Review, Approved, Settled with the current step marked, and how many
days it has been in that status. The top of the Claims tab counts open claims and the longest wait (and, for people who see
money, the amount claimed and settled so far). When a claim stays in one status for the number of days set in Settings
("chase an open claim after this many days", 14 by default, 0 = off), the administrators, people with Insurance access
and the people responsible get an alert, and again each time the same number of days passes. Changing the status
starts the count again. Claims that already existed start counting from the day this was installed, so there is no burst of alerts.

**Documents on phones.** Phone and tablet browsers mostly cannot show a PDF inside a page, so on a touch screen the viewer says so
and leaves **Open in new tab** and **Download**. Photos still show in the viewer. On a computer nothing changes.

**Easier reading on the other tabs.** The Coverage grid has a colour legend and its red number says what it counts. Cover
types shows how many policies use each type. Access has a short "What the levels mean" box. History folds each cover to one
line (terms, gaps, latest status) and opens by itself when there is a gap or overlap. Activity groups entries by day.

**The policy page.** A strip of chips under the title gives what needs attention (expiry, overdue or coming premium, open
claims, no renewal quote yet). The details are grouped as Cover, Dates and Money and people. Claims sit straight under them.
Renewal quotes, Premium instalments and Change history are folded away when empty (Show opens them) and open by themselves once
they hold something. Amounts are written the Indian way, for example ₹50,00,000.

**Activity tab.** For administrators and people with Manage access. It lists every change to policies, licences, claims, premium
instalments and renewal quotes: the record, who, when and what. Filter by date range, person, centre and kind of record, or
search the text, and download the result as Excel. People with Manage access see only the records they may open; entries about
a record deleted for good are shown to administrators. Nothing is ever purged from it.

**History tab.** Insurance > History shows every term of each cover (or each licence, with the Licences switch) in date order:
dates, insurer or issuer, number and status, with the money columns only for people who may see money. Terms belong together when
one renewed the other, or when they have the same cover type, centres, "Covers" text and linked machines (licences: the same name). The Coverage grid tells items apart the same way and shows the one that runs out first. Renewed and
archived terms stay in it (archived ones only for people with Manage access). A term that starts more than a day after the one
before ends is flagged as a gap, and one that starts before the earlier one ends as an overlap. Each policy and licence page
has an "All terms" panel. Excel on the History tab downloads the whole history, archived terms included. For a policy or
licence that was not renewed through DiagTrack, edit the later one and pick the earlier one in "Earlier policy this one
continues": the two are then shown together and the earlier one is marked Renewed. Clearing the choice undoes it.

**Archive, not delete.** Anyone with Manage access chooses **Archive** on a policy or licence. It leaves the lists, the reminders,
the weekly summary and the cover checks, but it is kept with its documents, claims and history. Choose **Status: Archived** in the
list to find it, and **Restore** to bring it back. Archiving a renewal makes the policy it replaced current again; restoring it
renews that one again. Only an administrator can delete for good, only an archived record, and only by typing the policy number
(for a licence, its name). Archiving, restoring and deleting for good are all written to the history.

**Opening a document.** On the policy page, choosing a file name shows it in a viewer inside DiagTrack, so it also stays in the app
when DiagTrack is installed on a phone or desktop. The viewer has **Open in new tab** and **Download**; both are also beside each file.
Some phones cannot show a PDF inside a page: use Download or Open in new tab there.

**Who can see what.** Administrators have an **Access** tab on the Insurance pages. It lists every person with Insurance
access: their role, the level (View own, View all or Manage), which centres they see, whether they can add and edit, whether
they see money (it also follows the Settings switch), whether they will get reminder and summary emails (a person with no email
address gets none, and is flagged), and how many current policies they are responsible for. Choose **Everyone** to include
people with no access. Excel downloads the same list for a review or an audit. To change someone's access, use Masters, Users.

**Printing the register.** On the Insurance and Licences pages choose **Print or PDF**. A paper-sized page opens with the
policies (using the filters currently set on the Policies tab), the licences and certificates, claims still open, and valuable
machines with no policy, as on today's date. Choose "Save as PDF" in the print window to make a PDF for an auditor or the
bank. It shows only what the person printing may see, and the money columns only to people who see money.

**Premium instalments.** For a premium paid in parts, open the policy and use **Premium instalments**: **Create schedule**
(first due date, how often, how many, and the amount each if you see money) or add instalments one by one. Choose **Mark paid**
when a payment is made (**Not paid** undoes it). The policy's **Next premium due** then always follows the first instalment not
yet paid, so the reminders, the Home card and the weekly summary keep working without any other change, and the field on the
edit form is locked while a schedule exists. Remove all instalments to go back to a single date. Changes appear in the
change history.

**Renewal quotes.** Before a policy ends, record what each insurer offers in the **Renewal quotes** panel of the policy: insurer,
premium and sum insured (only people who see money enter and see the amounts), how long the quote is valid, and a note. Choose
**Choose** on the one you decide on; **Renew** then starts from that insurer and those amounts. DiagTrack sends one reminder
(to the same people as the expiry reminders) when a policy is within 90 days of ending and has no quote recorded; change the 90
in Settings (**Ask for renewal quotes this many days before expiry**, 0 switches it off). The weekly summary also lists policies
ending soon with no quote. Quotes are not carried into the new policy; they stay with the old one.

**Renewing.** Open the policy and choose **Renew**. The new policy starts the day after the old one ends and runs a year;
change whatever differs and add the new document. The old policy is kept and marked Renewed, so the history stays.
The form shows the policy being renewed and carries over everything else: insurer, number, broker, what is covered, centres,
machines, the blanket tick, responsible people, the first reminder and the next premium due (a year later). After saving, if
the policy number is unchanged DiagTrack reminds you to check it, and people who see money are told how much the premium moved
in percent. A policy that is already renewed or cancelled cannot be renewed again.
A policy cancelled before its end is marked with the Cancelled tick on its Edit page.

**Sum insured and premium** are optional, and are shown only to administrators, people with Manage access, and management with any access. Untick
**Show sum insured and premium on the Insurance page** under Settings, General, to hide them everywhere.

**Who sees what.** Insurance is not tied to a role. Administrators always have full access. Anyone else needs
**Insurance access**, which you set under **Masters and rules, People** when you add or edit someone (or in the
People sheet of the Excel import). It sits on top of the person's role, so one person can be, say, a centre manager and also look
after insurance. The levels are:

- **No access** (the default): no Insurance menu item, and the page, documents and export are closed. Management and
  managers lose Insurance when this release is installed until you grant it.
- **View: policies of own centres**: sees policies that include one of their centres, and also the policies that cover every centre or the head office, because those cover their centre too.
- **View: all centres**: sees every policy, read only.
- **Manage**: sees every policy and may add, edit, renew, cancel and add or remove documents. Archiving and restoring are included; deleting for good, the Cover
  types tab and the Settings switch stay with administrators.

Sum insured and premium follow the same rule as above, and the Settings switch can hide them for everyone.
Reminders go to administrators, to people with access who can see the policy, and to the people responsible if they have access.

**Machines.** On a policy's Edit page, tick the machines it covers under **Machines covered**. Each machine's page then has an
**Insurance** panel saying "Insured until ..." (and flagging cover that ends soon or has ended), visible to administrators and
anyone with Insurance access to that machine's centre. The Coverage grid has a last column, **Machines not linked**, counting the
active machines at each centre that are not listed on any current policy. A blanket equipment policy may cover machines
without listing them, so treat the column as a prompt, not a verdict.

**No document.** A policy added on screen always has a document. A policy loaded from Excel does not until you add one, and
the list marks it **No document**.

**Coverage grid.** The **Coverage grid** tab shows the centres down the side and the types of cover every centre should have
across the top. Each cell says how long the cover runs, that it ends soon, that it has expired, or that it is missing, so
a centre with no fire cover stands out at once. The number on the tab counts missing and expired cells. A policy for all
centres counts for every centre. People with view-own access see only their own centres. Which types appear as columns is set on the
**Cover types** tab with **Expected at every centre** (Fire, Building, Equipment / machinery breakdown and Contents / stock to
begin with).

**Cover types.** The list (Fire, Building, Equipment / machinery breakdown, Contents / stock, Burglary, Public liability,
Professional indemnity, Medical malpractice, Vehicle, Cyber, Other) is on the **Cover types** tab. Add your own, rename
one or switch one off; policies already recorded keep their type.

**Reminders.** Once a day DiagTrack checks every policy that is not renewed or cancelled. It sends an alert at the first
reminder (60 days before expiry to begin with), then 30 days and 7 days before, on the expiry date, and once more the
day after if the policy has not been renewed. The first number is set under Settings, General (**warn about insurance
expiry**) and can be changed for one policy with its **First reminder** box; a policy with 14 there gets 14, 7, 0 and the
day after, nothing earlier. Alerts go to the administrators, people with Insurance access who can see the policy (for a policy
covering all centres, only those who view all centres or manage) and the people responsible, if they have access. They appear in the bell and
by email, SMS, WhatsApp and Telegram as switched on under Settings; the wording is under **Message templates**
(**Insurance ending**). Each reminder is sent once. Changing the expiry date starts the reminders again, and Renew starts a
new policy with its own reminders. A policy recorded more than 30 days after it ended is not announced.

A policy shows as **Expiring soon** once it is within its first-reminder number of days of expiry. **Excel** downloads the
list as filtered on screen.

## 7b. Employee records

*Oversee, Employee records.* A register of every employee: personal details, job details, address and scanned documents.
It holds Aadhaar and PAN numbers, salaries and birth dates, so it is closed to everyone except administrators and the
people you give access.

**Who sees what.** Like Insurance, access is not tied to a role. Administrators always have full access. For anyone else
set **Employee records access** under **Masters and rules, Users** when you add or edit them:

- **No access** (the default): no menu item, and the pages, documents and export are closed.
- **View**: sees name, employee ID, photo, department, position, work location, status, type, mobile, email and hire
  date. Salary, Aadhaar, PAN, birth date, gender, religion, family and emergency contacts, address, probation dates and
  scanned documents are hidden: on screen, in the Excel export and from direct links.
- **Manage**: sees everything and may add, edit, mark inactive and active again, upload and remove documents, keep the
  drop-down lists and import from Excel.
- **Management** with View or Manage sees every detail but cannot change anything.

Use Manage for the HR team, and View or nothing for everyone else. No system role is needed.

**Adding an employee.** Press **Add employee** and fill in the form. Fields marked * are required: first and last name,
gender, Aadhaar number, department, position, date hired, employment status and work location.

- **Employee ID** is made when you save: the work location's short code, then `-E` and a running number for that
  location (for example `KKP-E0001`, `KKP-E0002`). It never changes, even if the work location is changed later.
- **Aadhaar** must be 12 digits, **PAN** must look like ABCDE1234F. The same Aadhaar or PAN cannot be recorded twice: the database itself refuses it, even if two people save at the same moment.
- **Photo**: JPG or PNG up to 2 MB. **Scanned documents**: PDF, JPG or PNG up to 5 MB each; several at a time. The
  type is checked from the file itself, not just its name.
- **Department, position, status and type** come from lists that you keep yourself (next paragraph). **Work location**
  is the list of centres.

**Drop-down lists.** *Employee records, Drop-down lists.* Add the departments, positions, employment statuses and employee
types your organisation uses. Add your departments and positions before the first employee or import: they start
empty (statuses and types come with a few common choices). **Hide** removes a choice from new records; employees who
already have it keep it. Nothing is deleted.

**Searching and the list.** Search by employee ID or by part of a name. Choose **Active**, **Inactive** or **Everyone**.
**Excel** downloads what is on screen; people with View get the limited columns, people with Manage or Management get all of
them.

**Salary history.** Every change of an employee's annual salary is kept as a line: the date it applies **from**, the new
amount, the percentage change from the line before, why it changed, and who changed it. The page shows it under **Salary
history** to people who may see salaries (Manage, administrators, and Management with access), with the amounts hidden until
**Show salary and ID numbers** is pressed, like the salary itself. People with View access do not see it. Lines are
added by:

- **Adding an employee** with a salary (*Joining salary*, from the hire date).
- **Editing the record** and changing the salary (*Changed on the record*). The form has a **Salary effective from**
  date for this; left empty it means today. Saving without changing the salary adds nothing.
- **An Excel import** that changes a salary or adds someone with one.
- **An increment letter**, when you leave the option "also change the salary on the record" ticked (next section).
  The line is linked to the letter and dated from the increment's effective date.

If a salary is removed, the history shows **Not set** for that date. The history is encrypted in the database like the
salary, is never written to the activity log, and is erased with the rest of the salary when someone's details are erased.
Existing employees start with one line from their hire date.

**Salary and ID numbers.** On an employee's page they show masked (for example `XXXX XXXX 9012`, `Hidden`). **Show salary
and ID numbers** reveals them for that visit, and the reveal is recorded. In the database, Aadhaar, PAN and salary are
stored encrypted.

**People who leave.** Records are never deleted. On the employee's page use **Mark inactive** and give a reason (it is
required). They stay on file, appear under **Inactive** or **Everyone**, and can be made active again.

**Probation.** DiagTrack never changes an employee's status by itself unless you turn the automatic switch on (below). It
does watch for probations that have ended and not been dealt with.

1. Tell DiagTrack which statuses mean probation: **Employee records, Drop-down lists**, under Employment status, press
   **Mark as probation status** next to it (the status called Probation is marked for you).
2. For employees on a probation status who have a **probation end date**:
   - People with Manage access (and Management) see **Probation overdue** next to the status in the list once the date
     has passed. The list can be filtered to **Probation overdue**. People with View access do not see this, because the
     probation dates are hidden from them.
   - On the employee's page, people with Manage access see a banner when the probation ends within the reminder days,
     today, or has passed, with a link to edit the record.
   - Administrators and people with Manage access get a reminder in the bell and by your other alert channels: **once**
     when the end date is within the reminder days (7 by default) and **once more** when it has passed without the
     status being changed. Changing the end date starts the reminders again. The reminder names the employee, position,
     centre and dates, and never salary or ID numbers. A probation recorded more than 30 days after it ended is not announced.
3. **Employee records, Probation** (or the link on the Drop-down lists page) sets the reminder days and the optional
   **automatic switch**. When it is on, on the **regularization date** DiagTrack changes the status of people still on a
   probation status to the status you choose. It only changes people who have a regularization date, writes it in their
   activity log, and tells the HR team. It is **off by default**.
4. **The confirmation letter can update the record.** When you issue a confirmation letter for someone on probation, the
   option "When the letter is issued, also set the status and the regularization date" is ticked. Choose the status (for
   example Confirmed); issuing the letter then sets it and sets the regularization date to the "confirmed with effect
   from" date, and both are written to the activity log. Untick it to issue the letter without changing the record.

**How long to keep personal data (retention).** Keep personal data only as long as it is needed. Decide the period with your HR and
legal advisers, because some records must be kept by law for a number of years (payroll and statutory records, for
example). *Employee records, Retention* (administrators only) lets you set **how many years after someone left** their
personal details are kept. Nothing is erased by itself: the page lists everyone who is **due** (left at least that long
ago and not yet erased). Tick the people, give a reason, type `ERASE` to confirm and press the button.

- **What is erased:** Aadhaar, PAN, salary and its history, birth date, marital status, religion, nationality, mobile, email, landline,
  emergency contact, address, photo and every scanned document (the files are deleted too).
- **What stays:** the employee ID, name, gender, department, position, status, type, work location, the hire, probation
  and leaving dates, the activity log, and the **letters that were issued**. Letters are your record of what you promised
  and certified, so they are kept; decide separately how long you keep those.
- **It cannot be undone.** An erased record cannot be edited or made active again (add the person as a new employee if they
  return). It shows "Details erased" in the list and a note on its page. The same Aadhaar number can be used again.
- **A request to delete one person's data** (for example from the person themselves): mark them inactive, open their page
  and use **Erase personal details** (administrators only). It asks for a reason and the typed `ERASE`.
- **Backups:** an erased person's details remain inside older backups until those backups age out of your keep-last
  schedule. Keep that in mind when you answer a deletion request, and never restore an old backup without erasing again
  whoever was erased since.
- Each erasure is written to the activity log with who did it and why, and never with the values.

**Activity across everyone.** *Employee records, Activity* (for administrators and people with Manage access) lists everything
done in Employee records, newest first: records opened, changed, revealed, exported, imported, documents and letters,
and the probation settings. Exports and Excel imports belong to no single employee, so this is where you see who
exported or imported what, and when. Narrow it with the filters: **Everything except records being opened**, **Not about
one person** (imports, exports, settings), **Salary and ID numbers shown**, documents, letters or probation; choose a
person or dates; or search the text. Automatic changes (for example the probation switch) show as *Automatic*. The log
never holds salary or ID numbers.

**Activity.** Each employee's page shows people with Manage access who opened or changed it, what changed, when it was
revealed, exported or a document opened. The log lists the names of the fields that changed but never salary or ID numbers.

**Import from Excel.** *Employee records, Import from Excel.* For loading many employees at once.

1. Press **Download the template**. It has one column per field (required ones marked *), drop-down lists taken from
   your lists, a **Lists** sheet and a **Read me** sheet.
2. Fill in one employee per row and upload the file, then press **Check the file**. Every row is checked with the same
   rules as the form. Nothing is saved yet.
3. If rows need fixing, you see each problem with its row number and nothing is saved: correct the file and upload again.
   When the page says **Ready to import**, press **Import**. Everything is saved together.

| Rule | Detail |
| --- | --- |
| New or existing | A row whose Aadhaar number is already on record **updates** that employee; any other row is **added** with a new ID |
| Empty cells | On an update, an empty cell leaves the current value. A filled cell sets it |
| Lists | Department, position, status and type must already be on the lists, spelled the same way. Otherwise the row is refused: add the name under **Drop-down lists** first |
| Work location | A centre's short code or its name |
| Dates | Day-month-year, for example 31/12/1990, or an Excel date |
| Removing | Imports never delete anyone. Mark people inactive on their page |
| Photos and documents | Cannot come from Excel. Add them on each employee's page |
| Size | At most 2,000 employees and 5 MB per file |
| The uploaded file | Kept on the server for up to one hour between the check and the import, then deleted (at once after a successful import). Delete your own copy too: it holds Aadhaar numbers and salaries |

**Annual salary.** The salary on an employee's record is the **annual** amount (the template and Excel column are headed
*Annual salary (INR)*). Letters use it as the annual salary and work out the monthly figure from it.

**HR letters.** *Employee records, Letter templates.* From an employee's page, people with Manage access can issue five
kinds of letter: **appointment**, **confirmation**, **increment**, **experience** and **relieving**. Each issued letter is
saved with a reference number and can be downloaded as a **PDF** or a **Word** file at any time, by people with Manage
access and by Management with access.

*Before the first letter:*

1. Open **Letterhead and signatory** (from the Letter templates page) and enter the address lines, the footer line (for
   example the CIN), the signatory's name and designation, and optionally a picture of the signature. There is one signatory
   for all letters. The logo and the organisation name come from **Settings**.
2. Open **Letter templates**. The wording that comes with DiagTrack is **sample wording only**. Have your HR team or lawyer
   review and rewrite it before any letter is issued.

*Templates.* There is one list per kind of letter. Each template has a name, a subject, the wording, and rules for who is
offered it: an **employee type** (for example a separate appointment wording for Contract and for Intern) and the
**statuses** that may receive it (for example confirmation letters only for people on Probation). Experience and relieving
letters can also be offered for people marked inactive. If more than one wording suits an employee, you choose between
them when you generate the letter, and the one for their own employee type is shown first. A sample can be put back with
**Restore the original wording**. In the wording:

| Write | Result |
| --- | --- |
| A blank line | New paragraph |
| `# Heading` | A heading |
| `- text` and `1. text` | A bullet and a numbered line |
| `**text**` | Bold |
| `{{name}}`, `{{position}}`, `{{annual_ctc}}` and others | Values filled in from the record and the form. The editor lists every value a kind of letter can use |
| `{{breakup_table}}` | The salary breakup table |
| `{{signature}}` | The signatory block (added before the acceptance block, or at the end, if you do not place it) |
| `{{acceptance}}` | A block where the employee signs and dates |
| `{{page_break}}` | Start a new page |

A template that uses a value that does not exist, or one that belongs to another kind of letter, is refused when you save
it. **Preview with sample details** shows the result before you save.

*Generating a letter.* Open the employee, press the kind of letter under **Letters** (only kinds that have a suitable
template show), and fill in the form: the letter date, the details that kind of letter needs (appointment: reporting to,
probation, notice period and working hours; confirmation: the confirmation date; increment: the effective date and the
previous salary; experience and relieving: the last working day, and for relieving the resignation date). For appointment
and increment letters enter the **annual salary** and the **salary breakup**. The breakup starts from the percentages in
the template, and its amounts must add up to the annual salary. Press **Preview**, then **Issue letter**. DiagTrack will not
issue a letter that is missing a value it needs (for example no signatory, or no home address when the wording uses it).

*Increment letters and the salary.* For an increment letter the **previous salary** is taken from the record and the **new annual
salary** is typed by you. With "also change the salary on the record" ticked (the default), issuing the letter sets the salary on
the record to the new amount and adds a line to the salary history, dated from the effective date and linked to the letter.
The record shows the new salary straight away, even if the effective date is later. Untick it to issue the letter alone.

*Issued letters.* The reference number is the work location's short code, the kind of letter and the year, then a running
number, for example `KKP/APT/2026/0001`. The employee's page lists every letter with PDF and Word links. A letter is kept
exactly as issued: changing the employee's salary later does not change an old letter. Letters are never deleted: a wrong
one is **voided** with a reason (it stays listed as void) and a new one is issued. Issuing, downloading and voiding are
recorded in the employee's activity log. The PDF uses Latin letters only; the Word file handles any script. The files are
kept with the employee's photos and documents and are part of the normal backups.

**Backups.** The employee tables and the uploaded photos and documents are part of the normal backups. Aadhaar, PAN and
salary can only be read with the same secret key, which is already part of the backup.

## 7c. Daily consumption and stock

*Oversee, Daily consumption.* Each centre sends one entry a day: cases by modality, contrast cases,
interventions, film sheets used and contrast used. Head Office keeps the stock of contrast agents and films, issues it
to the centres, and every daily entry uses stock up automatically.

**Getting started (once).**

1. Choose the centres that send daily entries. Open **Daily consumption, Setup**, pick a centre from the list next to
   **Add centre** and press it. The list holds your centres from **Masters and rules, Centres**, so add a centre there
   first if it is missing. A newly added centre starts with every column and row ticked: untick what it does not use.
2. Under **Masters and rules, Users**, tick **Daily consumption permissions** for each person (below). For centre staff,
   also tick their centre, so their Daily entry goes to their own centre.
3. Open **Daily consumption, Stock** and enter an **Opening balance** for every item at Head Office and at each centre.
   Until you do, daily entries take stock below zero. You get a warning, nothing is blocked.

**Permissions.** Set per person, and a person may have several. Administrators have all of them.

| Permission | What it allows |
| --- | --- |
| Daily entry | Submit the daily entry for their own centres (all centres when none is ticked on the user), see those entries, and see those centres' stock and history |
| Reports | Reports for every centre, with print |
| Export | Download reports to Excel |
| Correct entries | Unlock, edit and delete entries, and see the activity log |
| Stock view | Balances and history for Head Office and every centre, read only |
| Stock manage | Everything in Stock view, plus add stock, issue to centres, opening balances, corrections and the stock items |

Only administrators change what the form asks for (Setup, below).

**The daily entry.** *Daily consumption, Daily entry.* Choose the centre and the date (today by default; earlier dates
are allowed, future dates are not), fill in the figures and press **Save and lock**. There is one entry per centre per
date. A box left empty counts as zero. DiagTrack refuses negative numbers, impossible figures (above 100,000) and a part
that is larger than its total, for example Body cases above Total cases.

**Correcting a wrong entry.** A locked entry cannot be changed by the centre. A person with **Correct entries** (or an
administrator) presses **Unlock** on the **Entries** page. The centre then opens **Fix and save**, corrects the figures and
saves: it locks again. People with Correct entries may also edit a locked entry directly (it stays locked) and **Delete**
an entry. Every submission, edit, unlock, delete and export is in the **Activity log**.

**Dashboard.** Shows how many centres have submitted today, which are still missing, the latest entries and, for people
who can see stock, how many items are low or below zero.

**Reports.** *Daily consumption, Reports.* Choose a centre or all centres, then **Daily**, **Weekly** (Sunday to Saturday),
**Monthly** or **Custom**. Each section shows its rows by modality with a total. The headline figure of a section adds only
the rows marked *In the total* in Setup: Total cases, Total contrast cases and Procedures, and every film and contrast row.
So Body cases and Bedside, which are parts of Total cases, are not counted twice. **Print** prints the page; **Excel**
(needs Export) gives a Totals sheet and a Daily detail sheet.

**Stock.** *Daily consumption, Stock.* One table: each item against Head Office, each centre and all centres. Red is below
zero, amber is at or under the item's reorder level.

- **Add stock**: stock received at Head Office.
- **Issue to centre**: moves stock from Head Office to a centre.
- **Opening balance**: the balance you start with, at Head Office or a centre.
- **Correct a balance**: a correction after a count; it may be negative and needs a reason.
- **Items**: the list of items, their unit and optional reorder level. Hide an item instead of deleting it.
- **History**: every movement, with filters by item, kind, place and date.

A daily entry deducts the total of all columns of each contrast or film row from its centre, in the same save. Correcting
an entry replaces its deduction; deleting an entry puts the stock back. Stock below zero or at the reorder level only
gives a warning after saving, it never stops an entry or a movement. Rows that count cases (not contrast or film) use no
stock.

**Setup (administrators).** *Daily consumption, Setup.*

- **Centres**: which centres send entries, and for each one which columns (modalities) and rows its form shows, for
  example Dexa and Fluoroscopy for one centre and Mammography for another, or no Barium Suspension at a centre. Centres
  are added from the list next to **Add centre**. **Remove from Daily consumption** takes a centre off the list again, but
  only while it has no entries or stock; after that, untick **Sends daily entries** to switch it off. Removing a centre
  here does not delete it from DiagTrack.
- **Columns**: add a modality, or hide one.
- **Sections and rows**: for each section, its unit (ml, sheets), the columns it offers and its rows. Per row choose
  **Shown**, **In the total**, **Part of the first total row** and the **Stock item used up**. Add a new row at the bottom.
  Existing entries keep their figures when you change the form.

**Reminders (administrators).** *Daily consumption, Reminders.* The background service checks every minute, and each
reminder is sent once. They arrive in the bell and through your other alert channels.

- **Daily entry reminders** (off until you switch them on, so turn them on when the centres have started): from the
  **reminder hour** (18, meaning 6 pm, by default) a centre that has no entry for today has its staff reminded: people
  with Daily entry permission assigned to that centre, or to no centre at all. From the **summary hour** (20) administrators and
  people with Correct entries get one message listing the centres that are still missing. An entry that was unlocked for a fix
  counts as submitted. **No reminders on Sundays** is ticked by default. The next day starts again.
- **Stock alerts** (on by default): once a day, from the chosen hour (9), one message to administrators and people with
  Stock manage lists every item that is **at or under its reorder level** or **below zero**, at Head Office or at an
  enabled centre. An item is announced again only when it gets worse (for example from low to below zero) or when it runs
  low again after having recovered; it is not repeated every day. Items without a reorder level are announced only if they
  go below zero, and hidden items and centres that are not set up are ignored. Setting reorder levels on the stock items
  is what makes the low-stock warning work; until opening balances are entered, centres will show below zero.

**Backups.** All of this is in the database and is included in the normal backups.

## 8. Message templates

*Side menu, Message templates.* One page per event: New ticket, Assigned, Work started, On hold, Resolved, Closed,
Reopened, Cancelled, Transferred, Priority changed, New reply, Internal note, Mentioned, Escalation, AMC ending, and
Anything else. By default, every active channel (Email, Telegram, SMS, WhatsApp) is set to **Always** send for ticket events so no updates are missed.

On an event's page there is a tab for each channel:

| Item | What it does |
| --- | --- |
| Send | **Always**, **Only urgent** (P1 tickets, escalations and AMC contracts ending within 7 days) or **Never** |
| Subject | Email only |
| Message | The text. Type normally and add placeholders |
| Provider template | SMS and WhatsApp only, and only if the provider asks for one (section 7) |
| Preview | Shows the message with a sample ticket as you type. The SMS tab also counts characters |

**Placeholders** are words in curly brackets that DiagTrack fills in when it sends. Click one under the message to
put it where the cursor is.

| Placeholder | Becomes |
| --- | --- |
| `{title}` | The alert's headline, as shown on the bell |
| `{details}` | The comment, reason or resolution note |
| `{recipient}` | The name of the person receiving it |
| `{ticket}`, `{subject}` | Ticket number and title |
| `{priority}`, `{status}` | For example P1 Critical, In progress |
| `{centre}`, `{department}`, `{category}`, `{equipment}` | Where it is and what it is about |
| `{requester}`, `{owner}` | Who raised it, who is working on it |
| `{due}` | The resolution deadline |
| `{link}` | Link to the ticket (or to the machine for AMC). Needs "address of this system" in Settings |
| `{org}` | Organisation name |

A line whose placeholders all come out empty is left out. For example "Machine: {equipment}" simply disappears on
a ticket without a machine, so one template works for every ticket. A misspelt placeholder is sent as typed, and
the screen warns you when you save.

Buttons at the bottom:

- **Save**.
- **Save and send me a test**: sends this event's messages, filled with the sample ticket, to your own email and
  mobile, on every channel that is switched on. The result shows under *Masters and rules, Sent alerts*.
- **Back to built-in wording**: undoes your changes for this event.

## 9. General settings and scheduled reports

*Settings and health*

| Setting | Default | Meaning |
| --- | --- | --- |
| Organisation name | Pramodini Medicare Limited | Shown in the menu, emails and reports |
| Address of this system | empty | The address staff type in the browser. Used in email links and QR labels |
| Close resolved tickets after | 3 days | If the requester does not confirm |
| Allow reopening for | 7 days | After the ticket was resolved |
| Largest attachment | 10 MB | Per file |
| Warn about AMC expiry | 60 days before | The first AMC warning |
| Weekly management email summary | Off | Automatically sends a performance summary every Monday morning at 07:00 |
| Weekly report recipients | empty | Comma-separated email addresses of leadership and managers |

**Brand.** The Pramodini logo and colours are built in: the P mark in the menu and browser tab, the full logo on the
sign-in page and on printed reports, navy `#274a99` for buttons and sky blue `#24aee8` for highlights. To change them,
upload a new full logo (wide) or logo mark (square), or pick new colours, and save. Tick "Go back to the built-in
logo" to undo an upload. Keep the main colour medium-dark so white text on buttons stays readable.

## 10. The health strip

The four boxes at the top of Settings and health. All should be green.

| Box | If it is red |
| --- | --- |
| Background worker | Deadlines are not being checked and alerts are not going out. Runbook, section 5 |
| Backups | A backup failed, is overdue, or a folder cannot be reached. The Backups page shows which and why. Runbook, section 4 |
| Alerts sent out | Some emails or messages failed. The reason is shown, usually a wrong mail server detail |
| In use | Always green: the number of tickets and active users |

For centralized system monitoring via Prometheus, DiagTrack exposes an authenticated `/metrics` endpoint (see Runbook, section 11).

## 11. Records you can look up

| What | Where |
| --- | --- |
| Every change to every ticket: who, what, when | The ticket page, Activity, History. Also *Masters and rules, Ticket history*, which cannot be edited or deleted |
| Every email, SMS, WhatsApp and Telegram sent, and any failure | *Masters and rules, Sent alerts* |
| Every vendor call | *Masters and rules, Vendor calls* |

## 12. Common tasks

| Task | How |
| --- | --- |
| A new centre opens | Section 2, then tick the centre on its people |
| A new person joins | Section 4, or Import from Excel for several (section 14) |
| Someone leaves | Open them under Users, untick Active |
| Someone moves to another centre | Open them under Users, change the ticked centres |
| Change a department head | Open the department, choose the new head |
| Make deadlines longer or shorter | Section 5, SLA times |
| A new kind of problem | Add a category under the right department |
| A new machine | Add it under Equipment, print its QR label |
| Many people, machines or a new centre at once | Import from Excel (section 14) |
| Someone cannot sign in after wrong passwords | Users, tick them, **Unlock sign-in** (section 4) |
| Change what an alert says, or send it by WhatsApp or Telegram | Message templates (section 8) |
| Configure Telegram alerts | Section 7, Telegram alerts in Settings |
| Schedule weekly management report | Section 9, Settings -> Scheduled reports |
| Archive old closed tickets | Run `python manage.py archive_tickets --days 365` (section 13) |
| Perform bulk actions on tickets | Select checkboxes on ticket list, use bulk action bar (Assign, Status, Priority) |
| An AMC is renewed | Change the AMC expiry date on the machine. Warnings start again for the new date |
| Add a second backup place, such as another centre's NAS | Backups page, **Add a backup destination** (section 13) |
| Copy everything to a USB drive | Backups page, **Save a full copy** |
| Go back to how things were yesterday | Backups page, **Restore** (Runbook, section 7) |
| Move DiagTrack to another server | Backups page, **Prepare to move** (Runbook, section 9) |

## 13. Backups and archiving

*Side menu, Backups.* Everything about backups is on this page. The runner that does the work is part of the
DiagTrack service on Windows, and the backup container in Docker; the page asks it to act and shows the progress.

**At the top:** the last good backup, the next one due, and the **last proven restore** (the monthly test restore).
Below them, **Tasks** shows what is running and the results of recent backups, checks and restores.

**Buttons**

| Button | What it does |
| --- | --- |
| Back up now | Backs up to every folder that is switched on. Progress shows under Tasks; you can leave the page |
| Save a full copy | Writes one self-contained encrypted file to a folder you type, for example a USB drive (`E:\DiagTrack-Copies`) |
| Check folder | Writes, reads and deletes a test file, and shows the free space |
| Back up here now | Backs up to that one folder |
| Check | Reads a backup back and compares every checksum |
| Test restore | Restores a backup into a scratch database, compares it, then removes it. Live data is not touched |
| Restore | Replaces all current data with that backup, after you type RESTORE (Runbook, section 7) |

**Archiving historical tickets:** Tickets closed or resolved more than 365 days ago can be archived to keep daily ticket queues fast and uncluttered while retaining all records in database backups and reports:
- Run `python manage.py archive_tickets --days 365` (or `--dry-run` to preview).
- Archived tickets are excluded from default active list queries (`visible_tickets(include_archived=False)`) but remain searchable when requested.

## 14. Import from Excel

*Administer, Import from Excel.* For adding or changing many centres, vendors, departments, people, machines and insurance
policies at once, for example when setting up all the centres, or when a new centre opens with its staff and equipment.

1. Press **Download the workbook**. It already holds everything in DiagTrack: one sheet each for Centres, Vendors,
   Departments, People, Equipment, Insurance, Licences and Claims, and a **Read me** sheet that explains every column.
2. In Excel, add new rows at the bottom of a sheet, or change existing rows. Columns marked * must be filled.
   Drop-down lists offer the roles, the assignment modes and Yes/No.
3. Save the file and upload it on the same page, then press **Check the file**. DiagTrack lists, for each sheet,
   what will be added and what will change, and every row that needs fixing, with the reason. Nothing is saved yet.
4. If rows need fixing, correct them in Excel and upload again. When the page says **Ready to import**, press
   **Import**. Everything is saved together; if anything went wrong, nothing is saved.

| Rule | Detail |
| --- | --- |
| Empty cells | Leave the current value as it is. A new row with an empty cell starts empty |
| Matching | Centres by code, vendors and departments by name, people by user name, machines by centre and serial number (or centre and name when there is no serial number), insurance policies by insurer, policy number and start date |
| Across sheets | A person may be given a centre or department added in the same file; a department's head may be a person added in the same file |
| Lists | A person's centres are codes separated by commas, for example `KKP, BJH`, or `All`. Departments likewise, by name |
| Removing | Rows cannot be deleted by import. Set **Active** to **No** |
| New people | Use **Initial password**, or leave it empty: DiagTrack makes a password and shows it once, after the import. Print that page or copy the passwords, and ask each person to change theirs under **My profile** |
| Existing people | Initial password is ignored. Set a new password under Masters and rules, Users |
| Dates | Day-month-year, for example 31-03-2027, or an Excel date |
| Insurance | One row per policy. **Cover type** must be a name from the Cover types tab. **Centres** are codes separated by commas, or `All` (also when left empty on a new row) for every centre or the head office. **Covers** is free text and **Next premium due** a date. Put **Yes** under **Renewed** for a policy a later one has replaced, so it sends no reminders. Policy documents cannot come from Excel: add them on each policy's page. Until then the policy shows **No document** in the list |
| Machine value | The Equipment sheet has an optional **Value** column (rupees). It drives the uninsured machine check |
| Licences | One row per licence or certificate. Matched by name, number and issue date. Centres, responsible people and the first reminder work as for policies. Documents are added on each licence's page |
| Employees | Not in this workbook. Employees have their own import under **Employee records, Import from Excel** (section 7b), because it holds personal and salary details and needs Manage access |
| Claims | One row per claim. The policy is found by insurer and policy number (add **Policy start date** if two policies share a number), and may be one added on the Insurance sheet of the same file. A claim is matched by policy, incident date and what happened. **Machine** is the machine's name, or `Name (CENTRE CODE)` |
