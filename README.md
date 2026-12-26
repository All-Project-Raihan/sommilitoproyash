## Version 7.4.3
- **FIX:** member page status badge looked only at the latest year, so a member with dues in older years still saw "এই বছর সব চাঁদা পরিশোধিত". Now it uses ALL years: shows red "মোট বকেয়া X ৳ (year-wise)" when any dues exist, green "সব বছরের চাঁদা পরিশোধিত" when none, and nothing when no payments/mandatory months exist yet.

## Version 7.4.2
- Progress bars: a year with **no Mandatory month yet** now shows a grey bar ("এখনো কোনো মাস চালু হয়নি") instead of a misleading full green bar; member page ring/note likewise. Once months are made Mandatory, colours work as before.

## Version 7.4.1
- **Push fix:** if a device's saved subscription was made with an older VAPID key (server answers HTTP 403 "VAPID credentials ... do not correspond"), the 💳 জমা page now drops it and re-subscribes automatically with the current key.

## Version 7.4.0
- **⚡ Dues quick-pay:** 💳 জমা page shows "আপনার বকেয়া" (unpaid months up to the current month + required down payments) with one button that opens the request form pre-ticked. Also a button on the member's own page. Treasurer can use `?member_id=X&dues=1` for on-behalf entry.
- **⏰ Monthly push reminder** to members with dues (only those with a device registered). Admin → জমা → সেটিংস: on/off, day of month, "এখনই পাঠান". Sends once per month (idempotent), runs from the existing hourly scheduler.
- **🗓️ Treasurer's monthly statement** `/pay/monthly`: cash vs online, by method, by day, cancelled, pending, signature lines, print/CSV.
- **🕵️ Audit log** `/admin/pay-audit` (admin only): filter by action / role / request.
- **💾 One-click backup** (admin settings): ZIP of CSV files (opens in Excel). Password/PIN hashes are never included.
- Reports now paginate (no 5000-row cap). No new SQL migration. Normal pages: 0 extra DB queries; only /pay hub does the dues calculation.

## Version 7.3.1
- **Push test now tells the real reason** when a notification can't be sent (missing key, wrong key pair, pywebpush missing, push-server rejection, no device saved). Admin settings page shows a push checklist. VAPID_SUBJECT without `mailto:` is fixed automatically. Opening the 💳 জমা page re-saves this device on the server.
- **Logged-in user chip** at the top-right: photo (or initial), name, member no., role (সদস্য / কোষাধ্যক্ষ / অ্যাডমিন / যৌথ লগইন). Click → own profile.
- Speed: the new header features add **0** extra database queries per page when caches are warm (badge 15 s, user 60 s, settings 10 s). Notifications are sent in the background.

## Version 7.3.0
- **FIX:** admin approval (and every other confirm-dialog form on the payment pages) did nothing — the confirmation popup kept re-opening and never submitted. Now approval saves and updates the monthly grid.
- **Money receipt:** printable receipt page for every approved payment (/pay/<id>/receipt).
- **Reports:** /pay/report (admin + treasurer) with date/method/member filters, totals by method/member/other-head and Excel-friendly CSV export.
- **Notifications:** free phone/browser push (Web Push) + optional e-mail (members with an e-mail in their profile; admin via ADMIN_NOTIFY_EMAIL). Sent when: request submitted (treasurer), forwarded (admin), approved/cancelled (member), returned (treasurer).
- **To enable push:** run `v7.3.0_supabase_migration.sql`; Admin → 💳 জমা → ⚙️ সেটিংস → "পুশ কী তৈরি করুন"; put VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, VAPID_SUBJECT in Render env; redeploy (requirements.txt now includes pywebpush). Each person then taps "🔔 নোটিফিকেশন চালু করুন" on the 💳 জমা page. iPhone: only works after "Add to Home Screen".

## Version 7.2.1
- Request form now has both: the sender's number/account (প্রেরক) and the receiving number/account (প্রাপক), both mandatory for non-cash. Run `v7.2.1_supabase_migration.sql` once (after v7.2.0's).

## Version 7.2.0
- **Personal member login** (member no. or mobile + own password). Admin creates 6-digit temporary passwords (Admin → 💳 জমা → ⚙️ সেটিংস); member must change it at first login. 5 wrong tries lock that member for 15 min.
- **Common login stays, but view-only.** Admin can switch either login method off (not both) from the same settings page.
- **Payment request workflow** (monthly chanda, down payments, other heads): member sends request with method, TrxID, sender number, date, amount, months, slip (private storage) → treasurer verifies (can correct months/amount) and forwards, or cancels with a reason → admin gives final approval (monthly grid / down payment update automatically, receipt no. SP-YYYY-00001) or returns/cancels with a reason.
- Treasurer is one member (chosen by admin). Treasurer can enter cash for any member; those go straight to admin. Treasurer's own payments also go straight to admin.
- Pending badge in the header + banner on every page; members see updates on their own requests. Full audit trail per request. Duplicate TrxID and already-paid/pending months are blocked.
- **Run `v7.2.0_supabase_migration.sql` once** in Supabase before using. New files: payments.py, static/pay.css, static/pay.js, templates/pay_*.html.

## Version 7.1.0
- App install (PWA): the site can now be installed as an app on Android, iPhone/iPad and desktop.
- Green "📲 ইন্সটল" button in the header (and "অ্যাপ" row in the Aa settings panel); hidden automatically once the app is installed. On iOS/other browsers it shows step-by-step instructions.
- New: /manifest.webmanifest, /sw.js (service worker), /offline page, app icons in static/icons/.
- Privacy: the service worker never caches HTML pages or member data — only static files. Offline shows a friendly fallback page.
- Needs HTTPS (Render provides it). No Supabase migration needed.

## Version 7.0.3
- Member list (desktop/laptop): large round photo on the right of each card, progress bars stay inside the card; mobile unchanged.
- New 'সদস্যদের নামের তালিকা' (collapsible name index) above the member list; clicking a name jumps to and highlights that member's card.

## Version 7.0.2
- Dark-mode (🌙/☀️) and Aa (font/digits) buttons now sit in the header next to Login/Logout; nothing floats over the content while scrolling.

## Version 7.0.1
- Fix: very tall sections (member list with progress bars) stayed invisible because the scroll-reveal needed 15% of the section visible. Now reveals as soon as it enters the screen, with a 2.5s safety net.

## Version 7.0.0
- Display settings panel (Aa button): Light/Dark theme, Hind Siliguri / Noto Sans Bengali font choice with sample, English/Bengali digits.
- Numbers use lakh/crore grouping (12,50,000); dates show in Bengali (২ নভেম্বর ২০২৬, রাত ১০:৩০, Bangladesh time).
- Member list: per-year payment progress bars (Mandatory months paid).
- Mobile-first tables: cards on small screens (monthly admin grid becomes a 4-column grid).
- Auto logout after 10 minutes of inactivity (warning 60s before; env IDLE_TIMEOUT_SECONDS to change).
- Logout is now POST-only; other open tabs log out too.
- Admin confirmation dialogs for risky actions (payment toggles, delete, year delete needs typing the year, settings, password).
- No Supabase migration needed.


## Version 6.6.6
- Member Page-এ public notice board নেই; member notice behaviour অপরিবর্তিত।
- Dedicated private Supabase Storage bucket-এ Constitution PDF upload/replace/remove এবং member-only view/download route যোগ হয়েছে।
- Institutional visual refinement: refined watermark, translucent panels, quick access cards, gallery lightbox, meeting timeline এবং NEW/pinned notice presentation।
- Supabase: `v6.6.6_supabase_migration.sql` একবার Run করতে হবে।
# সম্মিলিত প্রয়াস — Version 6.5

## V6.5 updates
- Existing V6.4 features and calculations are preserved.
- Admin Dashboard with current-year summary.
- Year-wise Deposit/Arrear visual chart on Home and Admin pages.
- Monthly Collection Report by year/month in Admin.
- Printable annual financial report.
- Downloadable annual CSV report.
- Downloadable database-data backup (JSON).
- Safe Admin option to delete an incorrectly added year.
- The final remaining year cannot be deleted.
- Year deletion removes that year's annual records/settings before removing the year.

## Backup note
The JSON backup contains application/database data: members, years, annual records, annual settings, notices and comments. It intentionally excludes login password hashes and secrets. Member photo files remain in Supabase Storage; their saved URLs are preserved in the member data.

## Calculation rule
The existing V6.4 calculation rules remain unchanged:
- Deposit = every month actually marked paid × that year's monthly amount, including optional/advance months.
- Arrear = every Mandatory month not marked paid × that year's monthly amount.
- Unpaid Optional months do not create arrears.
- Mandatory Down Payments remain included in arrears until marked paid.

## Deployment
No new Supabase migration is required for V6.5 because all new features use the existing V6.4 tables/columns. Deploy the updated project files to the existing GitHub/Render setup.

V6.5.1 adds an English navigation bar with Home icon, selectable year chart types (Bar/Line/Pie), and keeps V6.5 functionality intact.


## Version 6.5.2
- Public Home no longer displays financial/member financial data.
- Financial data remains behind Member Login.
- Added private Fund Summary: Bank Balance, FDR and DPS.
- Added Admin controls for Bank Balance, FDR and DPS.
- Run `v6.5.2_supabase_migration.sql` once in Supabase SQL Editor.


## Version 6.5.3 financial dashboard
After the v6.5.2 migration, run the extension SQL included at the end of `v6.5.2_supabase_migration.sql`. The private Home dashboard shows all-year deposit/arrear totals, year-wise totals in descending order, land/FDR/DPS investments, calculated current balance, account-statement balance and the difference/profit. DPS installments can be toggled month-by-month per account and year from Admin. The year comparison chart is shown on the logged-in Home page for both Member and Admin sessions.


## v6.5.5
- Fixed Admin Page 500 error caused by missing `site_content` template context.
- Added per-member year-wise total deposit and arrear summary to the logged-in Home member list.


## Version 6.5.6 changes
- Fixed admin comment deletion by using the real comment ID.
- Added Select All + Delete Selected for multiple member comments.
- Added year selector for Admin reports.
- Added year-specific DPS/FDR summary to reports.
- Added member report generation, CSV download and print for the selected year.
- Full Backup remains Admin-only.


## Version 6.5.7
- Separate Public and Member Notice Boards with Admin editing.
- Editable FDR/DPS investment records.
- Admin password change stored as a hash in Supabase.
- Admin scroll position preserved after updates.
- Member NID and nominee information/photo fields.
- Run `v6.5.7_supabase_migration.sql` once in Supabase SQL Editor.


## Version 6.5.8
- Added private per-member Nominee Information access using a separate 4-digit PIN.
- Common Member Login remains unchanged; members still share the same login and can see the same general/financial information.
- Initial nominee PIN is 1234 for members without a PIN. Members must change it before viewing their nominee details.
- Admin can reset any member's nominee PIN to 1234 without seeing the current PIN.
- Nominee PINs are stored as password hashes.


## Version 6.6.1
- Added editable Public Home sections: About, Address/Contact, Social Activities.
- Current Committee is private to Member/Admin area.
- Added Meeting archive for Member/Admin; clicking a meeting opens Agenda, Decisions and Minutes.
- Added Admin-managed Photo Gallery with Public/Member visibility and album/year fields.
- Gallery, committee and background images are resized and compressed to WebP before upload.
- Added Admin-managed Home and private-area background images.
- Added Member all-years CSV/print report.
- Added Admin all-members/all-years CSV/print report.
- Existing V6.5.8 common Member Login, Admin Login, nominee PIN, financial calculations and backup remain intact.
- Run `v6.6.1_supabase_migration.sql` once in Supabase SQL Editor.


## v6.6.4 changes
- Fixed/strengthened Background Image upload and site_settings persistence.
- Added dedicated public `site-assets` Supabase Storage bucket.
- Added current background previews and remove buttons.
- Admin settings now work as a collapsible control center: only the selected section opens.
- Added Reports & Full Backup to the Admin settings menu.
- Refined Home, Member Login and Admin Login responsive UI.
- Preserved all existing financial calculation routes and data structures.
- Added compatibility for both `member_password_hash` and legacy `member_password_hasl`.
- Run `v6.6.4_supabase_migration.sql` once in Supabase SQL Editor before deployment.


## v6.6.5 changes
- Added a fixed, low-opacity watermark background layer that remains visible while scrolling, including mobile layouts.
- Refined button colors and text contrast across the site for clearer, more professional controls.
- Improved report Download/Print button contrast and mobile sizing.
- Financial calculation and database migration logic preserved.


## Version 6.6.7 — Email Reminder live-server fix
**Why mail worked in terminal but not live:** Render (Free Web Service) blocks outbound SMTP ports 25/465/587, and a free server also goes to sleep, so the in-process 09:00 scheduler never ran. Also the old code always used STARTTLS (breaks port 465), used the server's UTC clock, and hid per-email errors.

What changed (no Supabase migration needed):
- New HTTPS mail transports: **Brevo API** (`BREVO_API_KEY` + `MAIL_FROM_EMAIL`) and **Resend API** (`RESEND_API_KEY`). Plain SMTP still supported (auto SSL on 465, `SMTP_SECURITY`, spaces stripped from app passwords).
- Admin → Email Payment Reminder now has **Email Diagnostics** (active transport, which env vars are set, last run, last error) and a **Test Email** button that shows the real error.
- Scheduler runs hourly and *catches up* (sends on/after the chosen day, once per month, after 09:00 Asia/Dhaka) instead of one fragile 09:00 UTC run. Only one gunicorn worker runs it.
- New external trigger: `GET /cron/reminders?token=CRON_SECRET` (protected). Ping it daily/hourly from cron-job.org — this also wakes a sleeping free server.
- Clear failure handling: last_sent is only updated when at least one email really went out; failures are counted and reported.
