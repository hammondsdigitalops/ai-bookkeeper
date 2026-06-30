# 🧾 AI Bookkeeper — a Claude Skill

Turn a messy bank/processor CSV into a clean **monthly close** — categorized ledger,
Profit & Loss, and a short "a human needs to look at this" list — in about 60 seconds.
Built as a [Claude Skill](https://docs.claude.com), so you run it just by talking to Claude.

> **Review-first by design.** It drafts; you approve. It never files taxes, never
> auto-books a personal expense, and points you to a CPA for the legal call. This is a
> bookkeeping *assistant*, not your accountant.

## What it does
- ✅ **Categorizes** every transaction (income + expenses) with an editable rule set
- ✅ **Builds a P&L** — made / spent / netted, cash basis
- ✅ **Catches duplicates** — double-charged subscriptions, accidental re-runs
- ✅ **Flags personal-vs-business** — Amazon, restaurants, Venmo, ATM, owner transfers
- ✅ **Separates transfers from expenses** — won't count "move to savings" as a cost
- ✅ Outputs a clean markdown report a non-accountant can actually read

## Quick start
```bash
# 1. Drop your bank/Stripe/PayPal CSV in (needs a description + amount column)
# 2. Run the close:
python categorize.py samples/sample-transactions.csv --out close-report.md
```
Or just tell Claude: *"Run my books"* and hand it the file.

## Tailor it to any business
The default chart of accounts is tuned for **service businesses & agencies**. To fit a
coffee shop, e-commerce store, or trades business, edit two lists in `categorize.py`
(`RULES` and `REVIEW_KEYWORDS`) — see [`chart-of-accounts.md`](./chart-of-accounts.md).

## Roadmap
- **Level 1 (now):** runs on CSV exports. Zero integrations, works today.
- **Level 2 (next):** live **QuickBooks** connection via Intuit's free developer
  sandbox (no EIN required).

## License
MIT — use it, fork it, tailor it for your clients.

---
_Built with Claude. ⭐ the repo if it saved you an afternoon._
