# DiagTrack

The internal service desk for Pramodini's diagnostic centres. Staff report a problem, DiagTrack sends it to the right
department, starts a deadline clock, alerts the right people and records everything until it is fixed. It runs on
your own server, natively on Windows or in Docker; ticket data never leaves the organisation.

## What it does

- Raise, route, assign, transfer, hold, resolve and close tickets, with SLA deadlines and escalation.
- A Jira-style ticket page: status menu, activity with comments and history, formatting, @mentions, edits.
- Live duplicate ticket detection when creating tickets, with direct links to existing open issues.
- Bulk ticket operations in queue and list views (assign to me, start work, priority changes, close, cancel).
- Phone home-screen app (PWA) with offline shell caching and service worker (`/sw.js`).
- Live updates via Server-Sent Events (SSE) and pop-ups; in-app, email, SMS, WhatsApp, and Telegram alerts with on/off switches.
- Scheduled Monday management email summaries (missed deadlines, equipment downtime, and centre backlogs).
- Centralized system observability via Prometheus `/metrics` exporter.
- Centres page: load, service levels and equipment uptime for every centre side by side.
- Reports by centre, department, category, priority, owner or equipment, as a six-sheet Excel file or a printed PDF.
- Equipment register with downtime, vendor call log and response times, AMC renewal alerts, repeat faults, QR labels, preventive maintenance (PM) schedules with auto-ticket creation, and CAMC uptime guarantee & penalty calculations.
- Dedicated native Masters and rules management hub (`/masters/`) with multi-line pill navigation across all 13 admin tables, auto-submitting filters, multi-column sorting, and modal dialogs.
- Board, dashboard, search and jump (Ctrl K), ticket preview, light and dark themes, Pramodini logo and colours.
- Insurance register: every policy by centre and type of cover (fire, building, equipment and more) with start and expiry dates, uploaded documents, renewal history, and sum insured and premium. Only administrators and people given Insurance access (view own centres, view all, or manage) can open it.
- Employee records: every employee's personal, job and address details with scanned documents, employee IDs made from the work location, search, Excel export and Excel import. Aadhaar, PAN and salary are stored encrypted and shown masked; people with View access see a limited set of details; records are made inactive, never deleted; every open, change and export is logged. Access is a per-user setting (none, view, manage). Every salary change is kept in a salary history (with its effective date and reason), and an increment letter can update it. A retention review lists people who left long ago so an administrator can erase their personal data for good. Probations that have ended without a status change are flagged, reminders go to the HR team, and an optional switch (off by default) changes the status on the regularization date.
- HR letters from an employee's page: appointment, confirmation, increment, experience and relieving, from editable templates (separate wording per employee type and status), with a salary breakup, one signatory, reference numbers, and PDF and Word downloads of every issued letter.
- Daily consumption and stock: each centre's locked daily entry (cases, contrast, interventions, films, contrast used), unlock-and-fix by authorised people, daily, weekly, monthly and custom reports with Excel and print, reminders for centres that have not submitted, and a stock ledger (Head Office to centres) that daily entries use up automatically, with low-stock warnings. Per-user permissions.
- Requesters can be limited to the departments assigned to them when raising tickets, and their home page shows Open, To confirm, On hold and Completed counts for their own tickets.
- Import from Excel: centres, vendors, departments, people, equipment and insurance policies from one workbook, checked before saving.
- Sign-in pauses after repeated wrong passwords, and active session termination across other devices on password change or from profile.
- Historical ticket archiving (`manage.py archive_tickets`) for long-term data retention.
- Encrypted backups to one or more folders on a schedule, checks and monthly test restores, one-click restore, and
  moving between Windows and Docker servers.

## Start

Two ways to install; both ask every password at the start, install, check and report. Details: [Install guide](docs/01-INSTALL.md).

| Windows Server 2016 to 2025, Windows 11, Windows 10 (1809 or later) | Linux or Mac with Docker already installed |
| --- | --- |
| Download the zip from GitHub, extract it, double-click **Setup.cmd** | `git clone https://github.com/gauthami2108/diagTrack.git && cd diagTrack` |
| Setup installs Python and PostgreSQL 17, the DiagTrack Windows service, the firewall rule and a backup safety net | `docker compose run --rm setup`, then `docker compose up -d`, then `docker compose run --rm setup verify` |

Open the address you gave during setup and sign in with the administrator password you chose.

## Guides

| You are | Read |
| --- | --- |
| The person who installs and looks after the server | [Install guide](docs/01-INSTALL.md), then the [Runbook](docs/04-RUNBOOK.md) |
| The DiagTrack administrator | [Administrator guide](docs/02-ADMIN-MANUAL.md) |
| Staff, agents, department heads and managers | [Staff guide](docs/03-USER-GUIDES.md) |
| A software developer | [Technical reference](docs/05-TECHNICAL.md) |

## Everyday tasks

Backups, restores and moving to another server are buttons on the **Backups** page. Everything else is in the
[Runbook](docs/04-RUNBOOK.md), section 3, for both kinds of install.

## What is in this folder

| Item | What it is |
| --- | --- |
| `app/` | The application |
| `Setup.cmd`, `installer/` | Setup for Windows (native) and Docker |
| `docker/`, `Dockerfile`, `docker-compose.yml` | How the containers are built and run |
| `scripts/` | Update, restore, password reset and other shortcuts |
| `docs/` | The guides |
| `.env.example` | Docker settings; setup writes `.env` |
| `data/`, `secrets/` | Docker only: **your data** and passwords. Created by setup. Never delete them |
