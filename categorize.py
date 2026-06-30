#!/usr/bin/env python3
"""
AI Bookkeeper - deterministic categorization + close engine.

Reads a CSV of bank/processor transactions, applies rule-based categorization,
flags anomalies for human review, and produces a monthly close summary + P&L.

Stdlib only (csv, argparse, collections) so it runs anywhere Python 3 exists.

Expected CSV columns (case-insensitive, flexible): date, description, amount
  - amount: positive = money in (income), negative = money out (expense)
Usage:
  python categorize.py samples/sample-transactions.csv
  python categorize.py myfile.csv --out report.md
"""

import argparse
import csv
import sys
from collections import defaultdict

# --- Categorization rules: first matching keyword wins. Order matters. -------
# Lowercase keyword -> category. Tune these per client; this is the "playbook".
RULES = [
    # Income
    (["invoice", "client payment", "stripe payout", "paypal transfer in",
      "retainer", "wire from", "deposit -"], "Client Revenue"),
    # Software & subscriptions
    (["adobe", "figma", "slack", "zoom", "github", "notion", "canva",
      "google workspace", "microsoft 365", "openai", "anthropic", "claude",
      "hubspot", "quickbooks", "dropbox", "loom", "vercel", "aws", "godaddy"],
     "Software & Subscriptions"),
    # Advertising & marketing
    (["meta ads", "facebook ", "google ads", "linkedin ads", "tiktok ads",
      "x ads", "twitter ads", "youtube ads"], "Advertising & Marketing"),
    # Contractors & freelancers
    (["upwork", "fiverr", "contractor", "freelancer", "1099", "vendor pay"],
     "Contractors & Freelancers"),
    # Payroll
    (["gusto", "payroll", "adp", "wages", "salary"], "Payroll & Wages"),
    # Rent / workspace
    (["rent", "wework", "regus", "coworking", "office lease"], "Rent & Workspace"),
    # Bank / processing fees
    (["fee", "stripe fee", "paypal fee", "wire fee", "overdraft",
      "service charge"], "Bank & Processing Fees"),
    # Professional services
    (["legal", "attorney", "accountant", "cpa", "bookkeep", "consultant"],
     "Professional Services"),
    # Office supplies
    (["staples", "office depot", "supplies", "printer"], "Office Supplies"),
    # Travel & meals (business)
    (["airline", "delta", "united air", "hotel", "marriott", "uber", "lyft",
      "conference"], "Travel & Meals"),
]

# Things that look personal / need a human eyeball before we book them.
REVIEW_KEYWORDS = {
    "amazon": "Could be supplies OR personal - check the items.",
    "walmart": "Mixed-use retailer - personal or business?",
    "target": "Mixed-use retailer - personal or business?",
    "restaurant": "Meal - business meeting or personal?",
    "starbucks": "Meal/coffee - business or personal?",
    "venmo": "Peer payment - what was it for?",
    "cash app": "Peer payment - what was it for?",
    "atm": "Cash withdrawal - no receipt, untracked.",
    "transfer to": "Internal/owner transfer - not a real expense?",
    "owner": "Possible owner draw, not a business expense.",
}


def norm_header(name):
    return (name or "").strip().lower()


def parse_amount(raw):
    raw = (raw or "").strip().replace("$", "").replace(",", "")
    if raw.startswith("(") and raw.endswith(")"):  # (123.45) = negative
        raw = "-" + raw[1:-1]
    try:
        return float(raw)
    except ValueError:
        return 0.0


def categorize(desc):
    d = desc.lower()
    for keywords, category in RULES:
        for kw in keywords:
            if kw in d:
                return category
    return None  # uncategorized


def review_flag(desc):
    d = desc.lower()
    for kw, reason in REVIEW_KEYWORDS.items():
        if kw in d:
            return reason
    return None


def load_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        rows = [r for r in reader if any(c.strip() for c in r)]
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
        key = (t["date"], round(t["amount"], 2), t["desc"].lower())
        seen[key].append(i)
    return [idxs for idxs in seen.values() if len(idxs) > 1]


def build_report(path):
    txns = load_rows(path)
    income_total = 0.0
    expense_total = 0.0
    by_cat = defaultdict(float)
    uncategorized = []
    needs_review = []

    for t in txns:
        amt = t["amount"]
        if amt >= 0:
            t["category"] = "Client Revenue" if categorize(t["desc"]) is None \
                else categorize(t["desc"])
            income_total += amt
            by_cat[t["category"]] += amt
        else:
            cat = categorize(t["desc"])
            if cat is None:
                cat = "Uncategorized"
                uncategorized.append(t)
            t["category"] = cat
            expense_total += -amt
            by_cat[cat] += -amt
        rf = review_flag(t["desc"])
        if rf:
            needs_review.append((t, rf))

    dupes = find_duplicates(txns)
    net = income_total - expense_total

    L = []
    L.append("# Monthly Close — AI Bookkeeper Report\n")
    L.append(f"_Source file: `{path}` · {len(txns)} transactions processed_\n")

    L.append("## Profit & Loss (cash basis)\n")
    L.append(f"- **Income:** ${income_total:,.2f}")
    L.append(f"- **Expenses:** ${expense_total:,.2f}")
    sign = "🟢" if net >= 0 else "🔴"
    L.append(f"- **Net profit:** {sign} **${net:,.2f}**\n")

    L.append("## Where the money went (by category)\n")
    L.append("| Category | Total |")
    L.append("|---|---:|")
    for cat in sorted(by_cat, key=by_cat.get, reverse=True):
        if cat == "Client Revenue":
            continue
        L.append(f"| {cat} | ${by_cat[cat]:,.2f} |")
    L.append("")

    L.append("## ⚠️ Needs a human (do NOT auto-book these)\n")
    if not needs_review and not uncategorized and not dupes:
        L.append("_Nothing flagged — clean month._\n")
    if dupes:
        L.append("**Possible duplicate charges:**")
        for group in dupes:
            t = txns[group[0]]
            L.append(f"- {t['date']} · {t['desc']} · ${t['amount']:,.2f} "
                     f"— appears {len(group)}× (refund or double charge?)")
        L.append("")
    if uncategorized:
        L.append("**Couldn't categorize (no matching rule):**")
        for t in uncategorized:
            L.append(f"- {t['date']} · {t['desc']} · ${t['amount']:,.2f}")
        L.append("")
    if needs_review:
        L.append("**Personal-vs-business judgment calls:**")
        for t, reason in needs_review:
            L.append(f"- {t['date']} · {t['desc']} · ${t['amount']:,.2f} — {reason}")
        L.append("")

    L.append("---")
    L.append("_Generated by the AI Bookkeeper skill. A human approves every "
             "entry before it's booked — this is a draft, not filed taxes._")
    return "\n".join(L)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # emoji-safe on Windows
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", help="Path to transactions CSV")
    ap.add_argument("--out", help="Write markdown report to this file")
    args = ap.parse_args()
    report = build_report(args.csv)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"Report written to {args.out}")
    else:
        print(report)


if __name__ == "__main__":
    main()
