#!/usr/bin/env python3
"""
AI Bookkeeper - controller-grade close engine.

Reads a CSV of bank/processor transactions and produces a monthly close that goes
well beyond categorization:
  - Plain-English summary an owner actually reads.
  - Corrected P&L: money-out split into CONFIRMED expenses / PENDING review /
    EXCLUDED non-expenses (transfers, owner draws, cash) so profit is real.
  - Revenue breakdown: top clients, client-concentration risk, recurring vs one-time.
  - Detects duplicate charges and missing invoice numbers (unbilled revenue).
  - Flags contractors paid $600+ who need a 1099.
  - Subscription audit: software burn + annualized run-rate.
  - Tax set-aside estimate + next quarterly due date.
  - Business-health metrics + annual run-rate projection.
  - Exports a categorized ledger CSV + report your CPA can use (--export).

Stdlib only. Runs anywhere Python 3 exists.

CSV needs at least 'description' and 'amount' (positive = in, negative = out).
Usage:
  python categorize.py samples/sample-transactions.csv
  python categorize.py myfile.csv --export output --tax-rate 0.28
"""

import argparse
import csv
import os
import re
import sys
from collections import defaultdict

# --- Categorization: first matching keyword wins. Order matters. -------------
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

EXCLUDE_KEYWORDS = {
    "transfer to": "Internal transfer — not an expense (moves between your accounts).",
    "to savings": "Savings transfer — not an expense.",
    "owner draw": "Owner draw — equity, not a business expense.",
    "owner withdrawal": "Owner withdrawal — equity, not a business expense.",
    "distribution": "Owner distribution — equity, not a business expense.",
    "atm": "Cash withdrawal — no receipt, can't be deducted as-is.",
}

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

DEFAULT_TAX_RATE = 0.27
TAX_1099_THRESHOLD = 600.0
CONCENTRATION_HIGH = 0.50   # one client > half of revenue = high risk
CONCENTRATION_WATCH = 0.35  # > a third = worth diversifying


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
    cleaned = re.sub(r"[#0-9]+", "", desc)
    words = [w for w in re.split(r"[\s\-]+", cleaned) if w]
    noise = {"annual", "pro", "online", "subscription", "monthly", "plan",
             "the", "co", "inc", "llc", "payout", "payment", "fee"}
    keep = [w for w in words if w.lower() not in noise]
    return " ".join(keep[:2]) if keep else desc.strip()


def client_name(desc):
    m = re.search(r"invoice\s*#?\s*\d+\s+(.*)$", desc, re.I)
    name = m.group(1).strip() if m else None
    if not name:
        name = re.sub(r"(?i)^(client payment|stripe payout|paypal transfer in|"
                      r"deposit|wire from)\b[\s\-]*", "", desc).strip()
    name = re.sub(r"(?i)\b(retainer|payment|invoice)\b", "", name).strip(" -")
    return name or desc.strip()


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
    return [n for n in range(nums[0], nums[-1] + 1) if n not in nums], nums


def next_tax_due(last_date):
    try:
        y, m, d = int(last_date[:4]), int(last_date[5:7]), int(last_date[8:10])
    except (ValueError, IndexError):
        return None
    for yy, mm, dd in [(y, 4, 15), (y, 6, 15), (y, 9, 15), (y + 1, 1, 15)]:
        if (yy, mm, dd) > (y, m, d):
            return f"{yy}-{mm:02d}-{dd:02d}"
    return None


def money(x):
    return f"${x:,.2f}"


def pct(part, whole):
    return f"{(part / whole * 100):.0f}%" if whole else "—"


def classify(txns):
    """Tag each txn with bucket + category; return rollups."""
    R = dict(income=0.0, business_exp=0.0, pending_total=0.0, excluded_total=0.0,
             by_cat=defaultdict(float), pending=[], excluded=[],
             contractor_paid=defaultdict(float), software_lines=[],
             per_client=defaultdict(lambda: {"total": 0.0, "count": 0,
                                             "recurring": False}),
             months=set())
    for t in txns:
        amt = t["amount"]
        if t["date"][:7]:
            R["months"].add(t["date"][:7])
        if amt >= 0:
            t["bucket"] = "income"
            t["category"] = categorize(t["desc"]) or "Client Revenue"
            R["income"] += amt
            R["by_cat"][t["category"]] += amt
            cn = client_name(t["desc"])
            pc = R["per_client"][cn]
            pc["total"] += amt
            pc["count"] += 1
            if "retainer" in t["desc"].lower():
                pc["recurring"] = True
            continue
        out = -amt
        excl = match(t["desc"], EXCLUDE_KEYWORDS)
        rev = match(t["desc"], REVIEW_KEYWORDS)
        cat = categorize(t["desc"])
        if excl:
            t["bucket"], t["category"] = "excluded", "Excluded (not P&L)"
            R["excluded_total"] += out
            R["excluded"].append((t, excl))
        elif rev or cat is None:
            t["bucket"], t["category"] = "pending", cat or "Uncategorized"
            R["pending_total"] += out
            R["pending"].append((t, rev or "No category rule matched — what is it?"))
        else:
            t["bucket"], t["category"] = "expense", cat
            R["business_exp"] += out
            R["by_cat"][cat] += out
            if cat == "Contractors & Freelancers":
                R["contractor_paid"][vendor_key(t["desc"])] += out
            if cat == "Software & Subscriptions":
                R["software_lines"].append((t["desc"], out))
    for pc in R["per_client"].values():
        if pc["count"] > 1:
            pc["recurring"] = True
    return R


def write_ledger(txns, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "description", "amount", "category", "bucket"])
        for t in txns:
            w.writerow([t["date"], t["desc"], f"{t['amount']:.2f}",
                        t.get("category", ""), t.get("bucket", "")])


def build_report(path, tax_rate):
    txns = load_rows(path)
    R = classify(txns)
    income, business_exp = R["income"], R["business_exp"]
    net = income - business_exp
    dupes = find_duplicates(txns)
    missing_inv, inv_nums = invoice_gaps(txns)
    months_n = max(1, len(R["months"]))
    period = sorted(R["months"])
    span = period[0] if len(period) == 1 else f"{period[0]} → {period[-1]}"
    last_date = max((t["date"] for t in txns if t["date"]), default="")

    # revenue analysis
    clients = sorted(R["per_client"].items(), key=lambda x: -x[1]["total"])
    top_name, top = (clients[0][0], clients[0][1]["total"]) if clients else ("", 0)
    top_share = top / income if income else 0
    recurring_rev = sum(v["total"] for v in R["per_client"].values() if v["recurring"])
    onetime_rev = income - recurring_rev
    attention = len(R["pending"]) + len(dupes) + (1 if missing_inv else 0)

    L = []
    L.append("# Monthly Close — AI Bookkeeper (controller-grade)\n")
    L.append(f"_Source: `{path}` · {len(txns)} transactions · period {span}_\n")

    # --- Plain-English summary ---------------------------------------------
    L.append("## 💬 In plain English\n")
    L.append(f"- You brought in **{money(income)}**, and after real business costs "
             f"your **actual profit is {money(net)}** ({pct(net, income)} margin).")
    if net > 0:
        L.append(f"- Set aside about **{money(net * tax_rate)}** for taxes so April "
                 f"doesn't sting.")
    if top_share >= CONCENTRATION_WATCH:
        L.append(f"- Heads-up: **{top_name}** is {pct(top, income)} of your revenue — "
                 f"that's a lot riding on one client.")
    L.append(f"- I kept {money(R['excluded_total'])} of transfers/cash out of expenses "
             f"and parked {money(R['pending_total'])} I wasn't sure about.")
    L.append(f"- **Bottom line: {attention} things need your eyes** — see "
             f"\"Needs a human\" below.\n")

    # --- Corrected P&L ------------------------------------------------------
    L.append("## Profit & Loss (corrected, cash basis)\n")
    L.append(f"- **Income:** {money(income)}")
    L.append(f"- **Confirmed business expenses:** {money(business_exp)}")
    sign = "🟢" if net >= 0 else "🔴"
    L.append(f"- **Net profit:** {sign} **{money(net)}**  _(margin {pct(net, income)})_")
    L.append("")
    L.append(f"> 🧠 **What a basic bookkeeper gets wrong:** I kept "
             f"{money(R['excluded_total'])} of transfers/draws/cash **out** of expenses "
             f"(they aren't costs) and parked {money(R['pending_total'])} as *pending* "
             f"until you confirm — so this profit is real, not inflated.\n")

    # --- Revenue breakdown --------------------------------------------------
    L.append("## 🤝 Revenue breakdown\n")
    L.append("| Client | Revenue | % of total | Type |")
    L.append("|---|---:|---:|---|")
    for name, v in clients:
        kind = "Recurring" if v["recurring"] else "One-time"
        L.append(f"| {name} | {money(v['total'])} | {pct(v['total'], income)} | {kind} |")
    L.append("")
    L.append(f"- **Recurring revenue:** {money(recurring_rev)} "
             f"({pct(recurring_rev, income)}) · **One-time:** {money(onetime_rev)} "
             f"({pct(onetime_rev, income)})")
    if top_share >= CONCENTRATION_HIGH:
        L.append(f"- 🔴 **Concentration risk: {top_name} = {pct(top, income)} of "
                 f"revenue.** Losing them would gut the month — diversify.")
    elif top_share >= CONCENTRATION_WATCH:
        L.append(f"- 🟠 **Watch: {top_name} = {pct(top, income)} of revenue.** Healthy "
                 f"is no single client over ~a third. Worth bringing on more clients.")
    else:
        L.append(f"- 🟢 Client mix looks healthy — biggest is {top_name} at "
                 f"{pct(top, income)}.")
    L.append("")

    # --- Business health ----------------------------------------------------
    L.append("## 📊 Business health\n")
    big = max((c for c in R["by_cat"] if c != "Client Revenue"),
              key=lambda c: R["by_cat"][c], default=None)
    if big:
        L.append(f"- Biggest cost: **{big}** ({money(R['by_cat'][big])}, "
                 f"{pct(R['by_cat'][big], income)} of revenue)")
    L.append(f"- Expense ratio: **{pct(business_exp, income)}** of revenue goes to costs")
    L.append(f"- Annual run-rate (if this period repeats): revenue "
             f"**{money(income / months_n * 12)}**, profit "
             f"**{money(net / months_n * 12)}**\n")

    # --- Tax set-aside ------------------------------------------------------
    L.append("## 💰 Tax set-aside (estimate — not advice)\n")
    if net > 0:
        L.append(f"- On {money(net)} net profit, park ~**{money(net * tax_rate)}** "
                 f"(~{tax_rate*100:.0f}%) for quarterly taxes.")
        due = next_tax_due(last_date)
        if due:
            L.append(f"- 🗓️ Next federal quarterly estimate is due **{due}**.")
        L.append(f"- Confirming the {money(R['pending_total'])} pending items as "
                 f"business could *lower* this. A CPA sets the final number.\n")
    else:
        L.append("- No net profit this period — no set-aside needed.\n")

    # --- Subscription audit -------------------------------------------------
    if R["software_lines"]:
        sw_total = sum(a for _, a in R["software_lines"])
        L.append("## 🔁 Subscription audit\n")
        L.append(f"- **{len(R['software_lines'])} software charges** = {money(sw_total)} "
                 f"→ ~**{money(sw_total / months_n * 12)}/yr** run-rate.")
        for desc, amt in sorted(R["software_lines"], key=lambda x: x[1], reverse=True)[:6]:
            L.append(f"  - {desc}: {money(amt)} ({money(amt * 12)}/yr)")
        L.append("- Worth a look: any tools here you forgot you're paying for?\n")

    # --- 1099 watchlist -----------------------------------------------------
    L.append("## 🧾 1099 watchlist\n")
    flagged = {v: a for v, a in R["contractor_paid"].items() if a >= TAX_1099_THRESHOLD}
    if flagged:
        for v, a in sorted(flagged.items(), key=lambda x: -x[1]):
            L.append(f"- **{v}** — paid {money(a)} → **needs a 1099-NEC** at year-end.")
    else:
        L.append("- No contractor over the $600 1099 threshold yet.")
    L.append("- _Peer payments (Venmo/Cash App) in pending may be contractors too — "
             "confirm so you don't miss a 1099._\n")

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
        L.append(f"- Invoices run #{inv_nums[0]}–#{inv_nums[-1]} but "
                 f"#{', #'.join(str(n) for n in missing_inv)} never hit the bank. "
                 f"Did those get paid?")
        L.append("")
    if R["pending"]:
        L.append(f"**Pending — personal-vs-business ({money(R['pending_total'])}):**")
        for t, why in R["pending"]:
            L.append(f"- {t['date']} · {t['desc']} · {money(t['amount'])} — {why}")
        L.append("")
    if R["excluded"]:
        L.append(f"**Excluded from P&L — correctly NOT expenses ({money(R['excluded_total'])}):**")
        for t, why in R["excluded"]:
            L.append(f"- {t['date']} · {t['desc']} · {money(t['amount'])} — {why}")
        L.append("")

    L.append("---")
    L.append("_Generated by the AI Bookkeeper skill. Draft for human approval — a human "
             "confirms every entry and a CPA signs off before anything is filed. "
             "Tax figures are rough estimates, not advice._")
    return "\n".join(L), txns


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", help="Path to transactions CSV")
    ap.add_argument("--out", help="Write the markdown report to this file")
    ap.add_argument("--export", metavar="DIR",
                    help="Write close-report.md + ledger.csv into DIR (CPA-ready)")
    ap.add_argument("--tax-rate", type=float, default=DEFAULT_TAX_RATE,
                    help="Set-aside rate for the tax estimate (default 0.27)")
    args = ap.parse_args()
    report, txns = build_report(args.csv, args.tax_rate)

    if args.export:
        os.makedirs(args.export, exist_ok=True)
        rpath = os.path.join(args.export, "close-report.md")
        lpath = os.path.join(args.export, "ledger.csv")
        with open(rpath, "w", encoding="utf-8") as f:
            f.write(report)
        write_ledger(txns, lpath)
        print(f"Exported:\n  {rpath}\n  {lpath}")
    elif args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"Report written to {args.out}")
    else:
        print(report)


if __name__ == "__main__":
    main()
