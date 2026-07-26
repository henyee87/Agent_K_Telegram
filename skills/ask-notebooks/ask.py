#!/usr/bin/env python3
"""
ask.py — query the user's managed NotebookLM corpora (tax-monitor archive:
LHDN + MySST tax topics and SSM corporate-regulatory topics) from one command.

It (1) routes a natural-language question to the relevant notebook TAG(s) via a
keyword map, then (2) runs `nlm cross query "<question>" --tags <tags>` and prints
the aggregated, source-cited answer.

Runs anywhere `nlm` is authenticated. On a machine without `nlm` (or without
auth), set NLM_SSH_HOST=<host> to forward the query over SSH to the Mac that has
NotebookLM authed (e.g. HenYees-MacBook-Pro / a Tailscale name).

Usage:
  ask.py "What is the stamp duty relief for share transfers?"
  ask.py --tags stamp-duty "..."            # force tag(s), skip routing
  ask.py --notebooks "SSM Guidelines & FAQs" "..."
  ask.py --all "..."                        # every notebook (slow, rate-limited)
  ask.py --json "..."                       # raw JSON from nlm
  ask.py --print-tags "..."                 # show which tags routing picked, then query
  ask.py --dry-run "..."                    # show the nlm command, don't run it

Exit codes: 0 ok · 2 no tags matched (pass --tags) · other = nlm/ssh error.
"""
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys

# ── Topic → tag routing. There are 3 consolidated notebooks; a question can
#    match several tags (unioned). Tags MUST match `nlm tag list`. ─────────────
ROUTES = [
    # Direct tax (LHDN) — income tax + all LHDN reference (rulings, guidelines,
    # stamp duty, withholding, international/TP, e-invoice, budget, RPGT, forms…)
    (r"income tax|public rulin|ketetapan umum|garis panduan|tax guideline|"
     r"stamp dut|duti setem|stamp act|akta setem|withhold|cukai pegangan|"
     r"double tax|\bdta\b|tax treaty|treaty|transfer pric|mutual agreement|antarabangsa|"
     r"e-?invoic|einvois|myinvois|budget|bajet|finance act|"
     r"rpgt|real property gains|ckht|practice note|nota amalan|\bframework\b|rangka kerja|"
     r"exempt institution|44\s*\(\s*6\s*\)|\bita\b|income tax act|akta cukai pendapatan|"
     r"\bmtd\b|\bpcb\b|capital allowance|reinvestment allowance|\bra\b|tax form|borang cukai",
                                                                             ["income-tax"]),
    # Indirect tax (MySST)
    (r"sales tax|cukai jualan|service tax|cukai perkhidmatan|\bsst\b|"
     r"low value goods|\blvg\b|taxable service|sales tax policy|service tax policy",
                                                                             ["sales-service-tax"]),
    # Customs & excise (JKDM) — everything customs EXCEPT SST
    # NOTE: route() lowercases the question, so every literal here MUST be
    # lowercase (an uppercase \bLMW\b would never match). And \bduti\b needs the
    # boundaries or it fires inside the English word "duties".
    (r"customs dut|import dut|export dut|\bexcise\b|eksais|tariff|tarif|\bpdk\b|"
     r"free zone|zon bebas|\bfiz\b|\blmw\b|licensed manufacturing|gudang pengilangan|"
     r"bonded warehouse|gudang berlesen|\baeo\b|authorised economic|ata carnet|"
     r"transhipment|prohibition of import|larangan import|smuggl|penyeludupan|"
     r"customs ruling|ketetapan kastam|\bjkdm\b|kastam|windfall|\blevy\b|\bduti\b|"
     r"drawback|duty exemption|pengecualian duti|borang kastam|"
     r"\bk1\b|\bk2\b|\bk8\b|\bk9\b|customs form",          ["customs-excise"]),
    # Corporate (SSM)
    (r"compan(?:y|ies) act|akta syarikat|company secretar|setiausaha|\bdirector|pengarah|"
     r"shareholder|pemegang saham|share capital|modal saham|incorporat|penubuhan|"
     r"annual return|penyata tahunan|\bllp\b|limited liability partnership|perkongsian liabiliti|"
     r"audit exemption|pengecualian audit|\bclrc\b|law reform|pembaharuan undang|insolvenc|"
     r"liquidation|penggulungan|beneficial owner|anti-?money|\baml\b|registration of business|"
     r"\brob\b|trust compan|interest scheme|kootu|\bssm\b|companies commission|practice directive|"
     r"arahan amalan|best business practice",                                ["ssm-corporate"]),
]

# The 3 consolidated notebooks — shown when routing finds nothing.
TAG_MENU = {
    "Income Tax (all LHDN direct tax)":        ["income-tax"],
    "Sales & Service Tax (MySST)":             ["sales-service-tax"],
    "SSM (corporate: Companies Act, LLP, etc.)": ["ssm-corporate"],
    "Customs & Excise (JKDM: duty, excise, free zone, LMW, rulings)": ["customs-excise"],
}


def route(question):
    q = question.lower()
    tags = []
    for rx, ts in ROUTES:
        if re.search(rx, q):
            for t in ts:
                if t not in tags:
                    tags.append(t)
    return tags


def build_cmd(question, tags, notebooks, all_, json_):
    cmd = ["nlm", "cross", "query", question]
    if all_:
        cmd.append("--all")
    elif notebooks:
        cmd += ["--notebooks", notebooks]
    elif tags:
        cmd += ["--tags", ",".join(tags)]
    if json_:
        cmd.append("--json")
    return cmd


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("question", nargs="+")
    ap.add_argument("--tags", "-t", default="")
    ap.add_argument("--notebooks", "-n", default="")
    ap.add_argument("--all", "-a", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--print-tags", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ssh-host", default=os.environ.get("NLM_SSH_HOST", ""))
    a = ap.parse_args()

    question = " ".join(a.question).strip()
    tags = [t.strip() for t in a.tags.split(",") if t.strip()] if a.tags else []
    if not tags and not a.notebooks and not a.all:
        tags = route(question)
        if not tags:
            print("Could not route this question to a topic. Re-run with --tags "
                  "(comma-separated) from:", file=sys.stderr)
            for group, ts in TAG_MENU.items():
                print(f"  {group}: {', '.join(ts)}", file=sys.stderr)
            print("  …or --all to query every notebook (slow, rate-limited).", file=sys.stderr)
            return 2

    if a.print_tags and tags:
        print(f"→ routed to tags: {','.join(tags)}", file=sys.stderr)

    cmd = build_cmd(question, tags, a.notebooks, a.all, a.json)

    # Forward to a machine that has nlm authed, if nlm is absent locally.
    use_ssh = a.ssh_host and not shutil.which("nlm")
    if use_ssh:
        remote = " ".join(shlex.quote(c) for c in cmd)
        cmd = ["ssh", a.ssh_host, remote]

    if a.dry_run:
        print("would run:", " ".join(shlex.quote(c) for c in cmd))
        return 0
    if not use_ssh and not shutil.which("nlm"):
        print("nlm not found on this machine. Install/auth it (`nlm login`) or set "
              "NLM_SSH_HOST=<host-with-nlm> to forward over SSH.", file=sys.stderr)
        return 3
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
