# UI test report — 30 Nov 2026

Branch `fix/review-findings` (2324c22). Every screen was driven through the real
`MainWindow` with Qt events (offscreen), against `smartpos_uitest`, a copy of the
dev database, so no real data was changed. Signed in as admin, two managers and
three cashiers.

**Result:** every screen opens with no crash and no uncaught error. Selling,
returns, purchases, stock, reports and user admin work. Below are 22 issues.

**Status (30 Nov 2026): all 22 fixed** on `fix/review-findings` (not yet
committed). Each was re-checked by driving the real window against
`smartpos_uitest`, and the test suite passes (450 tests). How each was resolved:

| # | Fix |
|---|---|
| 1 | Service refuses a due adjustment on a walk-in sale; Returns greys out the option and selects Cash |
| 2 | Service refuses a cashier selling or holding at any outlet but their own; their picker is locked; a cashier with no outlet sees "No outlet assigned" and can't sell. Managers and admins can still switch |
| 3 | Receipts and A4 invoices show Returned / Refunded and the true balance from the settlement |
| 4 | Collect payment is enabled only when something is actually owed; the dialog reads the real balance; the list footer's outstanding total accounts for returns |
| 5 | A disabled account is sent back to sign-in, with the reason shown |
| 6 | Cost column and Export CSV are hidden from cashiers; export also requires `product.manage` |
| 7 | Idle lock works: after the set minutes the sign-in page covers the screen; the same user signing in gets their screen back as it was (cart included), anyone else starts fresh. 0 = never |
| 8 | The logo prints on receipts and A4 invoices; Settings refuses a logo file that isn't an image |
| 9 | Phone and email are validated; a customer or supplier can't reuse another's phone number |
| 10 | Bill discount is capped at 100% or the subtotal, and a line discount at the line value |
| 11 | Saving a price below cost asks for confirmation |
| 12 | After a sale, an "Open receipt to print" link opens the PDF; the full path is in its tooltip |
| 13 | Sales and Purchases have an outlet filter; Sales, Purchases, Stock and Reports start on the top-bar outlet and follow it |
| 14 | A4 header lays out the left and right blocks first, then draws the rule under the taller one |
| 15 | Return columns size to their headings even when the table is empty |
| 16 | Stock errors name the product and outlet; quantities drop trailing zeros (60, 2.5) |
| 17 | Closing an outlet that holds stock is refused straight away, before the users question |
| 18 | A failed report clears the previous results |
| 19 | A disabled product typed by SKU says it is disabled |
| 20 | Paid is capped at 999,999,999 |
| 21 | Discarding a held bill asks for confirmation |
| 22 | Logo row is aligned; "Show disabled/closed" starts unticked everywhere; `SYSTEM_DESIGN.md` now says backup is CLI-only, deliberately |

## High — wrong money or wrong stock

| # | Screen | Issue | Steps |
|---|---|---|---|
| 1 | Returns | A walk-in sale returned with **"Reduce what they owe"** gives the customer nothing back. The credit lands on the shared Walk-in account, which then shows **Due BDT -165.00** on Customers. | Returns → INV-2026-000283 (walk-in) → 1 unit → Refund by "Reduce what they owe" → Process |
| 2 | Top bar / POS | **Cashiers can switch outlet and sell from any outlet.** `mirpur_cash1` (posted to Mirpur) picked Matikata and the sale was recorded at Matikata. A user with no posting is silently put on the first outlet alphabetically (ECB). | Sign in as a cashier → Outlet picker → another outlet → sell |
| 3 | Sales → Reprint / A4 | **Receipts ignore returns.** INV-2026-000284 (285 billed, 100 paid, then fully returned) prints **"Still due 185.00"**, while the list shows it as Paid. | Return a part-paid credit sale → Sales → Reprint receipt |
| 4 | Sales | **"Collect payment" is enabled on settled invoices.** The dialog computes outstanding as total − paid, ignoring returns, so it offers 185.00 on a Paid invoice; the service then refuses. | Same invoice as #3 → Collect payment |

## Medium

| # | Screen | Issue |
|---|---|---|
| 5 | Any | When an admin disables an account mid-session, that user gets "account disabled" on their next action, but the window **stays on the app** (sidebar and screen) instead of returning to sign-in. |
| 6 | Products | **Cashiers see the Cost column** and can Export CSV with purchase prices. |
| 7 | Settings | **"Lock the screen after (minutes)" does nothing.** No idle lock is implemented anywhere. |
| 8 | Settings | **Logo file is saved but never used.** No receipt or invoice draws it. |
| 9 | Customers / Suppliers | **Phone and email aren't validated.** `abc` and `not-an-email` were accepted (`utils/validators.py` is still a stub). Two customers can share a phone number. |
| 10 | POS | Invalid discounts are allowed on screen: a line discount above the line value, or a bill discount of 150%, shows **Total -99,488.00 / "Change 99,488.00"**. They're refused only on F12. |
| 11 | Products | A product saves with **price below cost** (cost 100, price 50) without any warning. |
| 12 | POS | On completion, the receipt is written silently to `~/SmartPOS-invoices/<invoice>.pdf`. Nothing prints, and the cashier isn't told where it went. |
| 13 | Sales / Purchases / Stock / Reports | **The Outlet picker means different things on different screens.** Dashboard and POS follow it; the Sales and Purchases lists ignore it; Stock and Reports have their own outlet filter defaulting to "All outlets". |

## Low — polish

| # | Screen | Issue |
|---|---|---|
| 14 | A4 invoice | The header rule runs through the date (looks struck out). |
| 15 | Returns | Column header "Already back" is cut to "lready bac". |
| 16 | POS / Stock | Stock errors don't name the product ("Only 0.000 in stock; this would take it to -500.000"). Piece items show three decimals everywhere (60.000 pcs, reorder 15.000). |
| 17 | Warehouses | Close outlet asks "2 users are posted here — close anyway?", then refuses because the outlet still holds stock. Check stock before asking. |
| 18 | Reports | Running with From after To shows the error, but the previous report's rows stay on screen. |
| 19 | POS | A disabled product scanned by barcode says "disabled", but typed by SKU says "Nothing matches". |
| 20 | POS | Paid is capped at 9,999,999, so a bill above that can't be paid in full. |
| 21 | POS | "Discard" in Held bills has no confirmation. |
| 22 | Settings / Categories / Users | The Logo field is misaligned with the other fields. "Show disabled" starts ticked on Categories and Users but unticked on Products, Customers and Suppliers. Backup/restore isn't in the app (CLI only), although `SYSTEM_DESIGN.md` shows a Backup screen. |

## Checked and working

- Sign in, wrong password, 5-try lockout, sign out, switching users (sidebar rebuilt per role)
- POS: add by SKU, barcode, ambiguous name and pick list; steppers; F4 quantity; hold/recall; change; part-paid credit sale; walk-in credit refused; overselling refused; stock decreases
- Returns: partial, full, nothing left to return, cash refund capped at what was paid
- Purchases: create, duplicate line refused, discount above total refused, part pay then pay balance, stock increases
- Products: required fields, duplicate SKU, SKU with spaces, auto barcode, image (non-image refused, large image shrunk to 800 px), disable, CSV export/import with per-line errors, labels
- Stock: filters, ledger, adjustment needs a reason, transfer (same outlet / too much refused); stock matches the ledger for every row afterwards
- Reports: all 9 run and export to PDF and Excel; quick ranges
- Categories: duplicate (case-insensitive), no third level, delete refused while products use it
- Customers / Suppliers: ledger, collect/pay capped at the balance, delete refused when they have documents
- Users: password mismatch and minimum length, can't disable or delete yourself, can't demote the last admin
- Settings: tax rate, idle-lock value, missing logo file and blank shop name are all checked; currency change shows across screens

## Not covered

Physical keyboard and focus behaviour in a real window, receipt printers, real
screen sizes and HiDPI, two terminals at once, and backup/restore.
