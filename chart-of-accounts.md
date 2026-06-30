# Chart of Accounts — default (Service / Agency)

This is the default category list the AI Bookkeeper uses. It's tuned for service
businesses, agencies, freelancers, and consultants. Edit the `RULES` list in
`categorize.py` to match a specific client's vendors.

## Income
- **Client Revenue** — invoices, retainers, Stripe/PayPal payouts, wires in.

## Expenses
- **Software & Subscriptions** — Adobe, Figma, Slack, Google Workspace, AI tools, etc.
- **Contractors & Freelancers** — Upwork, Fiverr, 1099 vendors.
- **Advertising & Marketing** — Meta, Google, LinkedIn, TikTok ad spend.
- **Payroll & Wages** — Gusto, ADP, salaries.
- **Rent & Workspace** — coworking, office lease.
- **Bank & Processing Fees** — Stripe/PayPal fees, wire fees, service charges.
- **Professional Services** — legal, accounting, consultants.
- **Office Supplies** — Staples, printer, supplies.
- **Travel & Meals** — flights, hotels, rideshare, conferences (business only).

## Always flagged for a human (never auto-booked)
- **Uncategorized** — no rule matched.
- **Personal-vs-business** — Amazon, Target, restaurants, Venmo/Cash App, ATM,
  owner transfers. These need the owner to say what it was.

## Adapting to other business types
- **Retail / coffee shop / e-commerce:** add **Cost of Goods Sold (COGS)**,
  **Inventory**, **Shipping**, **Merchant fees**, **Sales tax collected**.
- **Trades / construction:** add **Materials**, **Subcontractors**, **Equipment**,
  **Vehicle & fuel**, **Permits**.
- **SaaS:** add **Hosting/Infra**, **R&D**, **Sales commissions**, **Customer success**.

Keep one rules file per client. Don't reuse a coffee shop's chart for an agency.
