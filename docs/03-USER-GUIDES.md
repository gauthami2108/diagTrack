# Staff guide

For everyone who uses DiagTrack: staff who report problems, agents and department heads who fix them, and managers
who oversee them. Print the sections that apply to each person.

## 1. Signing in

1. Open DiagTrack in the browser at the address your administrator gives you.
2. Type your user name and password, then press **Sign in**.
3. On a phone or desktop browser, use **Install app** or **Add to Home screen** to install DiagTrack as a standalone app (PWA) with quick access and offline asset caching.

Under your name at the top right:

- **My profile:** add your photo, email, mobile number, and **Telegram Chat ID** (to receive alerts directly in Telegram). Click **Test Telegram alert** right next to the Chat ID box to verify delivery immediately. *(Note: You must start a chat with the bot in Telegram and send `/start` before it can message you).*
- **Sign out other sessions:** invalidates all other active logins across other devices or browsers if you suspect your account is open elsewhere.
- **Compact rows:** fits more tickets on the screen.
- **Change password** (which also securely invalidates other sessions) and **Sign out**.

Forgot your password? Use **Forgot your password?** on the sign-in page if email has been set up, or ask your
administrator.

## 2. Finding your way

| To | Do this |
| --- | --- |
| Go to any screen, or find a ticket | Press `Ctrl K` (or click the search box at the top) and type a ticket number, a word from the title, or a screen name |
| Look at a ticket without leaving a list | Click its row. It opens in a panel on the right. **Open ticket** shows the full page |
| See your alerts | The bell at the top. The red number is how many you have not read |
| Switch between light and dark | The moon or sun button at the top |
| Collapse or expand the side menu | Click **Collapse menu** at the bottom of the sidebar. When collapsed, hover over any icon to see its label |
| Get the side menu on a phone | The three lines at the top left |

**Live updates & Pop-ups.** DiagTrack connects to a real-time Server-Sent Events stream (`/api/live/stream/`) with automatic fallback to polling. When a ticket that concerns you is raised, closed or escalated, or someone mentions you, a message slides in at the bottom right immediately, with a short sound for new tickets. Click **Open** to go to the ticket. Turn the sound off in the bell menu. The green **Live** dot at the top indicates an active live connection.

## 3. Raising a ticket

1. Press **Raise a ticket**.
2. Choose your **centre** and **what it is about**. A blue line shows which team it goes to.
   If your administrator has linked you to particular departments, the list shows only those; ask them if a category you need is missing.
3. If it is about a machine, choose the machine. Tick **It is not working at all right now** if it is down; this
   records the downtime.
4. Answer any extra questions that appear, such as an error code.
5. Write a short title and what happened: what you saw, when it started, what you already tried.
   - **Duplicate ticket detection:** As you type the title or select the equipment, DiagTrack checks in the background for active tickets with matching details. If similar open tickets exist, an amber banner appears showing the ticket numbers, titles, and owners so you can review existing tickets before submitting.
6. Tick **Patient services are stopped because of this** only when patients cannot be served. The ticket becomes P1
   Critical and the managers are alerted at once.
7. Add photos or files if they help. On a phone, the camera opens.
8. Press **Raise ticket**. You get a number such as KKP-000123 and are taken to the ticket.

**From a machine's QR label:** scan the label with your phone camera. Raise a ticket opens with the centre and machine
already chosen; check the category and describe the fault.

## 4. Following your ticket

**My tickets** lists every ticket you raised.

On the **Home** page, four cards count your own tickets: **Open**, **To confirm** (fixed, waiting for you to confirm),
**On hold** and **Completed** (resolved or closed). Click a card to see those tickets. A ticket on hold is still counted
under Open as well.

| Status | Meaning |
| --- | --- |
| New | Raised, waiting for someone to be assigned |
| Assigned | An agent has it but has not started |
| In progress | The agent is working on it |
| On hold | Waiting for you, a vendor or parts. The deadline clock is paused |
| Resolved | The team says it is fixed. Please confirm |
| Closed | Confirmed, or closed by itself 3 days after it was resolved |
| Cancelled | No longer needed |

The bar under each ticket shows the time left: green, amber once 75% of the time is used, red when late.

| You want to | Do this |
| --- | --- |
| Add information | Write a comment on the ticket page |
| Say it is urgent | **Raise priority** in the row of buttons under the title. Once, with a reason |
| Confirm it is fixed | Open it, press **Confirm it is fixed**, and give a star rating if you like |
| Say it is not fixed | Press **Reopen** and say what is still wrong. Possible for 7 days after it was resolved |
| Withdraw it | Press **Cancel ticket**, until someone starts work |

## 5. The ticket page

The ticket page is laid out like Jira.

- **Title area:** number, priority and title.
- **Action buttons** in one row under the title: every step you may take right now, for example **Assign**,
  **Start work**, **Put on hold**, **Resolve**, **Transfer**, **Priority**, **Log vendor call**, **Comment**,
  **Attach** and **Cancel ticket**. The usual next step is the dark blue button. Only the steps your role allows are
  shown, so the row changes as the ticket moves on.
- **Status** (top right): the current status and the owner.
- **Service level:** the time left to resolve, the due time, and whether the first response was in time.
- **Details:** owner, who raised it, priority, centre, department, category, machine and downtime.
- **Activity:** everything that happened. **All** shows comments and history together; **Comments** and **History**
  show one kind. **Newest first** turns the order round.

**Writing a comment.** Click "Add a comment" or press `M`.

| To get | Type, or use the toolbar |
| --- | --- |
| **Bold** | `**words**` or `Ctrl B` |
| _Italics_ | `_words_` or `Ctrl I` |
| A bulleted list | Start lines with `- ` |
| A numbered list | Start lines with `1. ` |
| A link | The link button, or paste the address |
| Code or an error message | Put it between backticks: `` `E-204` `` |
| Mention someone | Type `@` and the first letters of their name, then pick them. They are alerted |

`Ctrl Enter` saves. Use the paperclip, or drag files onto the box, to attach photos.

**Internal notes** (agents, heads and managers): tick "Internal note" before saving. The requester does not see it;
it shows with an amber edge.

**Editing:** you can correct your own comment for 24 hours. It is then marked "Edited".

**Photos:** click a photo to see it full screen; use the arrows to move between photos.

## 6. For agents

1. **Assigned to me** is your work list, the nearest deadline first. **Team queue** shows the whole department.
2. Open a ticket and press **Start work**. This counts as the first response, so do it
   promptly. If you do not start within the response time, the ticket moves to your department head.
3. Reply to the requester with comments. Use internal notes for the team.
4. **Put on hold** when you are waiting for the requester, a vendor or parts, and say why. The clock pauses. Choose
   **Resume work** when you continue.
5. **Transfer** if it belongs to another department, with a reason. That department gets a fresh deadline.
6. **Resolve** with a short note of what was done. For a machine that was down, enter when it started working again.

**Bulk actions on queue lists:**
On list screens (**Assigned to me**, **Team queue**, **All tickets**), tick the checkboxes next to tickets to open the **Bulk actions** bar. You can:
- **Assign to:** assign multiple tickets to an agent at once.
- **Change status:** set multiple tickets to In progress, On hold, or Resolved.
- **Change priority:** update the priority of multiple tickets in one action.

**Equipment tickets:** press **Log vendor call** when you call the service company (vendor, time, their complaint
number), and **Engineer arrived** when the engineer comes. This measures the vendor's response time.

**Preventive maintenance work orders:** DiagTrack automatically raises scheduled PM tickets for machines within their advance notice window (typically 7 days before due date). These tickets are tagged `[PM] <Equipment> - <Frequency>`, include the SOP checklist in the description, and route directly to the equipment department. When you complete the maintenance and click **Resolve**, DiagTrack automatically records the completion date and rolls the schedule forward to the next due date.

**Board:** the same tickets as cards in four columns: To do, In progress, On hold, Resolved. Drag a card to the next
column to start, hold or resolve it. The coloured edge shows the priority.

**Assign to me:** on an unassigned ticket of your department, press **Assign to me** to take it.

## 7. For department heads

- **Home** shows tickets that need assigning and those closest to the deadline.
- On a ticket: **Assign** or **Reassign** to an agent, **Change priority** (with a reason), **Cancel ticket** (with a
  reason). You can also take any ticket with **Assign to me**.
- **Bulk assignments:** Select several tickets in the queue and reassign or update them together.
- You are alerted when a deadline is close, when one is missed, for every P1, and when an agent does not start in
  time.

## 8. For centre managers, area managers and management

| Screen | Use it to |
| --- | --- |
| All tickets | Find any ticket at your centres. Filter by status, priority, centre, department or deadline. Use bulk actions or **Export to Excel** |
| Dashboard | Open tickets by centre, department, status, priority and age; raised and resolved each day; share resolved in time |
| Centres | Every centre side by side: open, P1, late, machines down, raised, resolved, resolved in time, responded in time, average time to resolve, rating and uptime. Green is on target (90% or more), amber is watch (75 to 89%), red is below 75%. Click a number to open those tickets. **Excel** downloads the same figures |
| Reports | Figures by centre, department and more, as Excel or PDF. Section 9 |
| Equipment | Machines and uptime, repeat faults, vendor response times, AMC renewals, PM calendar and CAMC uptime guarantees & penalties |

Area managers are alerted on every new ticket at their centres. Management logins can see everything but cannot change
tickets.

## 9. Reports and scheduled email summaries

1. Open **Reports** in the side menu.
2. Choose the **period**: last 7, 30 or 90 days, this month, last month, or **Choose dates**.
3. Choose **Group by**: centre, department, centre and department, category, priority, owner or equipment.
4. Optionally limit the **tickets** to still open or finished.
5. Tick the **centres**, **departments** and **priorities** you want. None ticked means all.
6. Press **Show report**.

The screen shows the totals, a row for each group, a centre by department grid, and the tickets that missed a
deadline. Then:

- **Download Excel:** a workbook with six sheets: Summary, Centre x Department, Tickets (every ticket), Missed
  deadlines, Equipment downtime and Vendor calls.
- **Print or save as PDF:** a page with the Pramodini logo, laid out for A4 landscape.

**Weekly management email:** When enabled by the administrator in Settings, an automated summary report is emailed every Monday morning at 07:00 AM to designated management recipients covering weekly ticket numbers, SLA performance, downtime, and centre summaries.

All report figures are about tickets **raised** in the chosen period, and you only see centres and departments you
cover.

| Column | Meaning |
| --- | --- |
| Raised | Tickets raised in the period |
| Resolved | Of those, how many are resolved or closed |
| Still open | Of those, how many are still open |
| Past deadline | Missed the resolution deadline, or open and already late |
| Resolved in time | Share of resolved tickets that met the resolution deadline |
| Responded in time | Share of tickets whose first response met the response deadline |
| Average to resolve | Hours from raised to resolved, not counting time on hold |
| Rating | Average of the requesters' star ratings |

## 10. Keyboard shortcuts

| Key | Does |
| --- | --- |
| `Ctrl K` or `/` | Search and go |
| `N` | Raise a new ticket |
| `M` | Write a comment, on a ticket page |
| `Ctrl B`, `Ctrl I` | Bold, italics, while writing |
| `Ctrl Enter` | Save the comment |
| `Esc` | Close a panel, a photo or the search |

## 11. Daily consumption (centre staff)

For people your administrator has given **Daily entry**. Each centre sends one entry a day with its cases, contrast
cases, interventions, film sheets used and contrast used (in ml).

1. Open **Daily consumption** in the side menu and press **Daily entry**.
2. Choose your centre (if you have more than one) and the date. It starts on today. You can pick an earlier day, not a
   future one.
3. Type the figures in the tables. Leave a box empty if there were none.
4. Press **Save and lock**. You see the saved entry. It is locked: nobody at the centre can change it.

DiagTrack refuses negative numbers and figures that look like typing slips (above 100,000). A part cannot be larger than
its total, for example **Body Cases** cannot be more than **Total Cases** for the same modality.

**If you made a mistake.** Ask a person who can correct entries (your administrator or a manager they chose) to press
**Unlock** on that entry. Then open **Entries**, find it and press **Fix and save**, correct the figures and save. It locks
again by itself.

**Stock.** The contrast agents and films you enter are taken off your centre's stock automatically when you save. Open
**Stock** to see what your centre has left and its history. If your stock goes below zero or gets low, you see a warning
after saving. Your entry is still saved: tell the person who looks after stock so the opening balance or the next delivery
can be recorded.

**Reminders.** If your administrator has turned reminders on and your centre's entry for today has not been submitted by
the reminder hour (often 6 pm), you get a reminder in the bell. Submitting the entry (or having it unlocked for a fix) stops
it. There are no reminders on Sundays unless your administrator chooses them.

**Pending today.** The Daily consumption page shows whether your centre has submitted today. Centres that have not
submitted are listed for the people who oversee them.

## 12. Employee records (people with access)

For the HR team and managers your administrator has given **Employee records access**. Everyone else does not see the
menu item.

- **Find someone:** open **Employee records** and type the employee ID (for example `KKP-E0001`) or part of the name. Use
  **Active**, **Inactive** or **Everyone** to widen the search.
- **Open a record:** click the name. With **View** access you see name, ID, photo, department, position, work location,
  status and contact details. People with **Manage** access (and Management) see everything. Salary and Aadhaar/PAN
  numbers are hidden until you press **Show salary and ID numbers**; that is recorded.
- **Add or change** (Manage only): press **Add employee**, or **Edit** on a record. Fields marked * must be filled. The ID
  is made for you from the work location. Add photos and scanned documents on the same form.
- **Salary history:** on an employee's page, under **Salary history**, each change of salary with the date it applies from, the
  change in per cent and why. Amounts show after **Show salary and ID numbers**. When you change a salary on the form, fill
  in **Salary effective from** if it is not today. An **increment letter** can update the salary and the history for you.
- **Probation** (Manage only): when a probation has ended and the status has not been changed, the list shows **Probation
  overdue** and the employee's page shows a banner. Issue the **confirmation letter** with the option to update the record
  ticked, or edit the status yourself. You also get a reminder a few days before it ends. Details: Administrator guide,
  section 7b.
- **When someone leaves** (Manage only): press **Mark inactive** on their page and give the reason. Records are never
  deleted, and an employee can be made active again.
- **Letters** (Manage only): on an employee's page, under **Letters**, press the kind of letter (appointment, confirmation,
  increment, experience or relieving), check the details, press **Preview**, then **Issue letter**. Download it as PDF or
  Word from the same list at any time. A wrong letter is voided, never deleted. Details: Administrator guide, section 7b.
- **Many at once:** **Import from Excel** takes a filled template. The steps are in the Administrator guide, section 7b.
- **Excel:** downloads what is on the screen. People with View get fewer columns.

Employee records hold sensitive personal data. Do not share the downloaded Excel file or send it by email or chat; delete
it when you have finished with it.
