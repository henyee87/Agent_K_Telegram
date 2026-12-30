#!/usr/bin/env python3
"""
ask.py — query the user's managed NotebookLM corpora (tax-monitor archive:
LHDN + MySST tax topics and SSM corporate-regulatory topics) from one command.

It (1) routes a natural-language question to the relevant notebook TAG(s) via a
keyword map, then (2) asks each matching notebook in a FRESH chat
(`nlm query notebook <id> "<question>" --new-conversation`) and prints each
notebook's source-cited answer.

Why a fresh chat: `nlm cross query` always continues the notebook's existing chat
and has no option to start over. On 2026-12-17, after new e-Invoice guidelines
were added, it replied "As listed earlier" with the OLD versions from a previous
answer. A fresh chat has no memory of earlier questions (so follow-ups must
restate context) but always answers from the current sources.

Runs anywhere `nlm` is authenticated. On a machine without `nlm` (or without
auth), set NLM_SSH_HOST=<host> to forward the query over SSH to the Mac that has
NotebookLM authed (e.g. HenYees-MacBook-Pro / a Tailscale name).

Usage:
  ask.py "What is the stamp duty relief for share transfers?"
  ask.py --tags stamp-duty "..."            # force tag(s), skip routing
  ask.py --notebooks "Income Tax,SSM" "..."   # notebook names or IDs
  ask.py --all "..."                        # every notebook (slow, rate-limited)
  ask.py --json "..."                       # JSON list, one result per notebook
  ask.py --print-tags "..."                 # show which tags routing picked, then query
  ask.py --dry-run "..."                    # show the nlm commands, don't run them

Exit codes: 0 ok · 2 no tags matched (pass --tags) · other = nlm/ssh error.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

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


TAGS_FILE = os.path.expanduser("~/.notebooklm-mcp-cli/tags.json")
QUERY_TIMEOUT = 180          # seconds per notebook; big notebooks need > nlm's 120 default


def _live_notebooks():
    """[(id, title)] for notebooks that exist now."""
    r = subprocess.run(["nlm", "notebook", "list"], capture_output=True, text=True,
                       timeout=120)
    try:
        return [(n["id"], n["title"]) for n in json.loads(r.stdout)]
    except Exception:
        raise SystemExit("Could not list notebooks: " + (r.stdout + r.stderr).strip()[:300])


def resolve_targets(tags, notebooks, all_):
    """Notebooks to ask, as [(id, title)].

    Tags are matched EXACTLY and only against notebooks that still exist:
    nlm's tags.json still lists 28 notebooks deleted in July 2026, and its own
    tag search is fuzzy ("income-tax" can match a plain "tax" tag)."""
    live = _live_notebooks()
    if all_:
        return live
    if notebooks:
        want = [w.strip().lower() for w in notebooks.split(",") if w.strip()]
        return [(i, t) for i, t in live if i.lower() in want or t.lower() in want]
    try:
        entries = json.load(open(TAGS_FILE, encoding="utf-8"))
    except Exception:
        entries = {}
    tagged = {k: set(v.get("tags", [])) for k, v in entries.items() if isinstance(v, dict)}
    return [(i, t) for i, t in live if tagged.get(i, set()) & set(tags)]


# Replaced Public Rulings stay in the Income Tax notebook, because they can still govern
# earlier years of assessment, with a note saying which ruling replaced them. Asked for a
# short answer, the notebook left that note out (2 of 10 test questions, 2026-12-29).
STATUS_RULE = (
    "(Instruction: if a ruling, guideline or other document named in this question or used in "
    "your answer is marked in the sources as replaced or superseded, say so in the first sentence "
    "and name the latest replacement, even in a short answer. Otherwise do not mention this. "
    "Answer in the language of the question above.)")


def query_cmd(nb_id, question):
    return ["nlm", "query", "notebook", nb_id, f"{question}\n\n{STATUS_RULE}", "--new-conversation",
            "--json", "--timeout", str(QUERY_TIMEOUT)]


def ask_one(target, question):
    nb_id, title = target
    r = subprocess.run(query_cmd(nb_id, question), capture_output=True, text=True,
                       timeout=QUERY_TIMEOUT + 60)
    try:
        d = json.loads(r.stdout)
        d = d.get("value", d)
        return {"notebook_id": nb_id, "notebook_title": title,
                "answer": d.get("answer", ""), "references": d.get("references", []),
                "error": None}
    except Exception:
        return {"notebook_id": nb_id, "notebook_title": title, "answer": "",
                "references": [], "error": (r.stdout + r.stderr).strip()[:500]}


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

    # No nlm here: run this same script on the Mac that has nlm signed in.
    if not shutil.which("nlm"):
        if not a.ssh_host:
            print("nlm not found on this machine. Install/auth it (`nlm login`) or set "
                  "NLM_SSH_HOST=<host-with-nlm> to forward over SSH.", file=sys.stderr)
            return 3
        args, skip = [], False
        for x in sys.argv[1:]:
            if skip:
                skip = False
                continue
            if x == "--ssh-host":
                skip = True
                continue
            if not x.startswith("--ssh-host="):
                args.append(x)
        remote = " ".join(shlex.quote(c) for c in
                          ["python3", "~/.claude/skills/ask-notebooks/ask.py"] + args)
        remote = remote.replace("'~/.claude", "~/'.claude", 1)
        cmd = ["ssh", a.ssh_host, remote]
        if a.dry_run:
            print("would run:", " ".join(shlex.quote(c) for c in cmd))
            return 0
        return subprocess.run(cmd).returncode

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

    targets = resolve_targets(tags, a.notebooks, a.all)
    if not targets:
        print(f"No existing notebook matches {tags or a.notebooks}.", file=sys.stderr)
        return 2
    if a.dry_run:
        for t in targets:
            print("would run:", " ".join(shlex.quote(c) for c in query_cmd(t[0], question)),
                  f"   # {t[1]}")
        return 0

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda t: ask_one(t, question), targets))
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for res in results:
            print(f"\n── {res['notebook_title']} ──")
            print(res["answer"] or f"(no answer: {res['error']})")
    return 0 if any(not r["error"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
