#!/usr/bin/env python3
"""
AI Bookkeeper - controller-grade close engine.

Reads a CSV of bank/processor transactions and produces a monthly close that goes
well beyond categorization:
  - Splits money-out into CONFIRMED business expenses / PENDING review / EXCLUDED
    non-expenses (transfers, owner draws, cash) so the P&L is actually correct.
  - Detects duplicate charges and missing invoice numbers (unbilled revenue).
  - Flags contractors paid $600+ who need a 1099.
  - Audits subscriptions: monthly software burn + annualized run-rate.
  - Estimates a quarterly tax set-aside on real net profit.
  - Reports business-health metrics + an annual run-rate projection.

Stdlib only (csv, re, argparse, collections). Runs anywhere Python 3 exists.

CSV needs at least a 'description' and 'amount' column (positive = in, negative = out).
Usage:
  python categorize.py samples/sample-transactions.csv
  python categorize.py myfile.csv --out report.md --tax-rate 0.28
"""

import argparse
import csv
import re
import sys
from collections import defaultdict

# --- Expense categorization: first matching keyword wins. Order matters. -----
RULES = [
    (["invoice", "client payment", "stripe payout", "paypal transfer in",
      "retainer", "wire from", "deposit -"], "Client Revenue"),
    (["adobe", "figma", "slack", "zoom", "github", "notion", "canva",
      "google workspace", "microsoft 365", "openai", "anthropic", "claude",
      "hubspot", "quickbooks", "dropbox", "loom", "vercel", "aws", "godaddy"],
     "Software & Subscriptions"),
    (["meta ads", "facebook ", "google ads", "linkedin ads", "tiktok ads",
      "x ads", "twitter ads", "youtube ads"], "Advertising & Marketing"),
    (["upwork", "fiverr", "contractor", "freelancer", "1099", "vendor pay"],
     "Contractors & Freelancers"),
    (["gusto", "payroll", "adp", "wages", "salary"], "Payroll & Wages"),
    (["rent", "wework", "regus", "coworking", "office lease"], "Rent & Workspace"),
    (["fee", "stripe fee", "paypal fee", "wire fee", "overdraft",
      "service charge"], "Bank & Processing Fees"),
    (["legal", "attorney", "accountant", "cpa", "bookkeep", "consultant"],
     "Professional Services"),
    (["staples", "office depot", "supplies", "printer"], "Office Supplies"),
    (["airline", "delta", "united air", "hotel", "marriott", "uber", "lyft",
      "conference"], "Travel & Meals"),
]

# Money-out that is NOT a business expense — must stay OUT of the P&L entirely.
EXCLUDE_KEYWORDS = {
    "transfer to": "Internal transfer — not an expense (moves between your accounts).",
    "to savings": "Savings transfer — not an expense.",
    "owner draw": "Owner draw — equity, not a business expense.",
    "owner withdrawal": "Owner withdrawal — equity, not a business expense.",
    "distribution": "Owner distribution — equity, not a business expense.",
    "atm": "Cash withdrawal — no receipt, can't be deducted as-is.",
}

# Personal-vs-business judgment calls — held PENDING, kept out of deductions
# until a human confirms they're business.
REVIEW_KEYWORDS = {
    "amazon": "Could be supplies OR personal — check the items.",
    "walmart": "Mixed-use retailer — personal or business?",
    "target": "Mixed-use retailer — personal or business?",
    "restaurant": "Meal — business meeting or personal?",
    "starbucks": "Coffee/meal — business or personal?",
    "grubhub": "Food delivery — business or personal?",
    "doordash": "Food delivery — business or personal?",
    "venmo": "Peer payment — a contractor, or personal?",
    "cash app": "Peer payment — a contractor, or personal?",
}

DEFAULT_TAX_RATE = 0.27  # blended self-employment + income set-aside estimate
TAX_1099_THRESHOLD = 600.0


def norm_header(name):
    return (name or "").strip().lower()


def parse_amount(raw):
    raw = (raw or "").strip().replace("$", "").replace(",", "")
    if raw.startswith("(") and raw.endswith(")"):
        raw = "-" + raw[1:-1]
    try:
        return float(raw)
    except ValueError:
        return 0.0


def match(desc, table):
    d = desc.lower()
    for kw, val in table.items():
        if kw in d:
            return val
    return None


def categorize(desc):
    d = desc.lower()
    for keywords, category in RULES:
        for kw in keywords:
            if kw in d:
                return category
    return None


def vendor_key(desc):
    """Rough vendor name: first 2 words, minus plan/billing noise."""
    cleaned = re.sub(r"[#0-9]+", "", desc)
    words = [w for w in re.split(r"[\s\-]+", cleaned) if w]
    noise = {"annual", "pro", "online", "subscription", "monthly", "plan",
             "the", "co", "inc", "llc", "payout", "payment", "fee"}
    keep = [w for w in words if w.lower() not in noise]
    return " ".join(keep[:2]) if keep else desc.strip()


def load_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(f) if any(c.strip() for c in r)]
    if not rows:
        sys.exit("No data found in file.")
    header = [norm_header(h) for h in rows[0]]

    def find(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    di = find("date", "transaction date", "posted")
    de = find("description", "memo", "name", "details")
    am = find("amount", "value", "total")
    if de is None or am is None:
        sys.exit("CSV must have at least 'description' and 'amount' columns.")

    out = []
    for r in rows[1:]:
        if len(r) <= max(de, am):
            continue
        out.append({
            "date": r[di].strip() if di is not None and di < len(r) else "",
            "desc": r[de].strip(),
            "amount": parse_amount(r[am]),
        })
    return out


def find_duplicates(txns):
    seen = defaultdict(list)
    for i, t in enumerate(txns):
        seen[(t["date"], round(t["amount"], 2), t["desc"].lower())].append(i)
    return [ix for ix in seen.values() if len(ix) > 1]


def invoice_gaps(txns):
    nums = sorted({int(m) for t in txns
                   for m in re.findall(r"invoice\s*#?\s*(\d{2,})", t["desc"].lower())})
    if len(nums) < 2:
        return [], nums
    missing = [n for n in range(nums[0], nums[-1] + 1) if n not in nums]
    return missing, nums


def money(x):
    return f"${x:,.2f}"


def pct(part, whole):
    return f"{(part / whole * 100):.0f}%" if whole else "—"


def build_report(path, tax_rate):
    txns = load_rows(path)

    income = 0.0
    business_exp = 0.0           # confirmed, deductible
    pending_total = 0.0          # awaiting human confirmation
    excluded_total = 0.0         # transfers / draws / cash — never P&L
    by_cat = defaultdict(float)
    pending, excluded = [], []
    contractor_paid = defaultdict(float)
    software_lines = []
    months = set()

    for t in txns:
        amt = t["amount"]
        if t["date"][:7]:
            months.add(t["date"][:7])
        if amt >= 0:                                   # money in
            t["bucket"] = "income"
            t["category"] = categorize(t["desc"]) or "Client Revenue"
            income += amt
            by_cat[t["category"]] += amt
            continue
        out = -amt
        excl = match(t["desc"], EXCLUDE_KEYWORDS)
        rev = match(t["desc"], REVIEW_KEYWORDS)
        cat = categorize(t["desc"])
        if excl:                                       # non-expense
            t["bucket"], t["category"] = "excluded", "Excluded (not P&L)"
            excluded_total += out
            excluded.append((t, excl))
        elif rev or cat is None:                       # needs a human
            t["bucket"], t["category"] = "pending", cat or "Uncategorized"
            pending_total += out
            pending.append((t, rev or "No category rule matched — what is it?"))
        else:                                          # confirmed expense
            t["bucket"], t["category"] = "expense", cat
            business_exp += out
            by_cat[cat] += out
            if cat == "Contractors & Freelancers":
                contractor_paid[vendor_key(t["desc"])] += out
            if cat == "Software & Subscriptions":
                software_lines.append((t["desc"], out))

    net = income - business_exp
    dupes = find_duplicates(txns)
    missing_inv, inv_nums = invoice_gaps(txns)
    months_n = max(1, len(months))

    L = []
    L.append("# Monthly Close — AI Bookkeeper (controller-grade)\n")
    period = sorted(months)
    span = period[0] if len(period) == 1 else f"{period[0]} → {period[-1]}"
    L.append(f"_Source: `{path}` · {len(txns)} transactions · period {span}_\n")

    # --- Corrected P&L ------------------------------------------------------
    L.append("## Profit & Loss (corrected, cash basis)\n")
    L.append(f"- **Income:** {money(income)}")
    L.append(f"- **Confirmed business expenses:** {money(business_exp)}")
    sign = "🟢" if net >= 0 else "🔴"
    L.append(f"- **Net profit:** {sign} **{money(net)}**  _(profit margin {pct(net, income)})_")
    L.append("")
    L.append(f"> 🧠 **What a basic bookkeeper gets wrong:** I kept "
             f"{money(excluded_total)} of transfers/draws/cash **out** of expenses "
             f"(they aren't costs), and parked {money(pending_total)} as *pending* "
             f"until you confirm it's business — so this net profit is real, not inflated.\n")

    # --- Business health ----------------------------------------------------
    L.append("## 📊 Business health\n")
    big = max((c for c in by_cat if c != "Client Revenue"),
              key=lambda c: by_cat[c], default=None)
    if big:
        L.append(f"- Biggest cost: **{big}** ({money(by_cat[big])}, "
                 f"{pct(by_cat[big], income)} of revenue)")
    L.append(f"- Expense ratio: **{pct(business_exp, income)}** of revenue goes to costs")
    L.append(f"- Annual run-rate (if this period repeats): revenue "
             f"**{money(income / months_n * 12)}**, profit "
             f"**{money(net / months_n * 12)}**\n")

    # --- Tax set-aside ------------------------------------------------------
    L.append("## 💰 Tax set-aside (estimate — not advice)\n")
    if net > 0:
        L.append(f"- On {money(net)} net profit, park ~**{money(net * tax_rate)}** "
                 f"(~{tax_rate*100:.0f}%) for quarterly taxes.")
        L.append(f"- Confirming the {money(pending_total)} pending items as business "
                 f"could *lower* this. A CPA sets the final number.\n")
    else:
        L.append("- No net profit this period — no set-aside needed.\n")

    # --- Subscription audit -------------------------------------------------
    if software_lines:
        sw_total = sum(a for _, a in software_lines)
        L.append("## 🔁 Subscription audit\n")
        L.append(f"- **{len(software_lines)} software charges** this period = "
                 f"{money(sw_total)} → ~**{money(sw_total / months_n * 12)}/yr** run-rate.")
        for desc, amt in sorted(software_lines, key=lambda x: x[1], reverse=True)[:6]:
            L.append(f"  - {desc}: {money(amt)} ({money(amt * 12)}/yr)")
        L.append("- Worth a look: any tools here you forgot you're paying for?\n")

    # --- 1099 watchlist -----------------------------------------------------
    L.append("## 🧾 1099 watchlist\n")
    flagged = {v: a for v, a in contractor_paid.items() if a >= TAX_1099_THRESHOLD}
    if flagged:
        for v, a in sorted(flagged.items(), key=lambda x: -x[1]):
            L.append(f"- **{v}** — paid {money(a)} → **needs a 1099-NEC** at year-end.")
    else:
        L.append("- No contractor over the $600 1099 threshold yet.")
    L.append("- _Heads-up: peer payments (Venmo/Cash App) in the pending list may be "
             "contractors too — confirm so you don't miss a 1099._\n")

    # --- Needs a human ------------------------------------------------------
    L.append("## ⚠️ Needs a human (not booked yet)\n")
    if dupes:
        L.append("**Possible duplicate charges:**")
        for g in dupes:
            t = txns[g[0]]
            L.append(f"- {t['date']} · {t['desc']} · {money(t['amount'])} "
                     f"— appears {len(g)}× (double charge or refund?)")
        L.append("")
    if missing_inv:
        L.append("**Missing invoice numbers (possible unbilled / unpaid revenue):**")
        L.append(f"- Your invoices run #{inv_nums[0]}–#{inv_nums[-1]} but "
                 f"#{', #'.join(str(n) for n in missing_inv)} never hit the bank. "
                 f"Did those get paid?")
        L.append("")
    if pending:
        L.append(f"**Pending — personal-vs-business ({money(pending_total)}):**")
        for t, why in pending:
            L.append(f"- {t['date']} · {t['desc']} · {money(t['amount'])} — {why}")
        L.append("")
    if excluded:
        L.append(f"**Excluded from P&L — correctly NOT expenses ({money(excluded_total)}):**")
        for t, why in excluded:
            L.append(f"- {t['date']} · {t['desc']} · {money(t['amount'])} — {why}")
        L.append("")

    L.append("---")
    L.append("_Generated by the AI Bookkeeper skill. Draft for human approval — a human "
             "confirms every entry and a CPA signs off before anything is filed. "
             "Tax figures are rough estimates, not advice._")
    return "\n".join(L)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # emoji-safe on Windows
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", help="Path to transactions CSV")
    ap.add_argument("--out", help="Write markdown report to this file")
    ap.add_argument("--tax-rate", type=float, default=DEFAULT_TAX_RATE,
                    help="Set-aside rate for the tax estimate (default 0.27)")
    args = ap.parse_args()
    report = build_report(args.csv, args.tax_rate)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"Report written to {args.out}")
    else:
        print(report)


if __name__ == "__main__":
    main()
