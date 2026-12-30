---
name: ask-notebooks
description: Query the user's managed NotebookLM notebooks — the tax-monitor archive of LHDN + MySST tax, SSM corporate, and JKDM customs/excise documents — and return a source-cited answer. Use when the user asks a Malaysian tax or company-law question and wants it answered FROM their own notebooks/archive (e.g. "ask my notebooks…", "what do my notebooks say about…", "check the archive for…", "query NotebookLM about…", or any stamp-duty / withholding / SST / customs / excise / free-zone / Companies Act question routed to the managed corpora). This queries the user's OWN curated corpora; for the CCH subscription use tax-research-cch instead.
---

# ask-notebooks

Answer a question **from the user's managed NotebookLM notebooks**, which the
`tax-monitor` project keeps current daily. There are **4 consolidated notebooks**,
each a whole practice area held as provenance-headed Markdown (built from the
archive by `md_notebooks.py`). Route by TAG:

| Tag | Notebook (what it covers) |
|-----|---------------------------|
| `income-tax` | **All LHDN direct tax** — Income Tax Public Rulings, Guidelines, Practice Notes, Frameworks, International/DTA/transfer pricing, e-Invoice, **Stamp Duty**, Withholding Tax, Budget/Finance Act, RPGT, tax-exempt s.44(6), Acts & entity guides, tax forms |
| `sales-service-tax` | **All MySST** — Sales Tax, Service Tax, SST Act/Orders/Regulations, industry & specific guides, DG's decisions, policies, SST forms |
| `ssm-corporate` | **All SSM** — Companies Act 2016/2024, LLP Act, other Acts (Interest Scheme, Trust Companies, ROB), guidelines & practice directives, FAQs, Best-Business-Practice Circulars, CLRC consultations, audit exemption, beneficial ownership/AML |
| `customs-excise` | **All JKDM/Customs** (everything customs BEYOND SST) — customs duty & procedures, **excise**, **free zones**, **LMW** (licensed manufacturing warehouse), duty & tax exemptions, levies/windfall profit levy, AEO & trade facilitation, ATA Carnet, import/export prohibition, Federal Gazette orders, financial circulars, JKDM **Public Rulings** and **Customs Rulings** |

**Drafts are excluded by design.** Draft rulings/guidelines issued for public
comment are archived + indexed but never loaded into a notebook, so anything a
notebook returns is final/in-force. (Note: historical *dialogue minutes* may
still discuss draft rulings — that's commentary, not authority.)

**Replaced Public Rulings are still in `income-tax`, labelled.** An old ruling can
govern earlier years of assessment, so it is kept with a note such as "Public Ruling
No. 8/2013 was REPLACED by Public Ruling No. 9/2016". `ask.py` adds an instruction to
every question telling the notebook to say so. **Always pass that warning on**, at the
top of your reply, and name the replacement. If the question is about the current
position, ask again about the replacement ruling and answer from that one.

Because each notebook holds many docs, NotebookLM's own `[n]` citation points at
the merged Markdown file — but every document is prefixed with a provenance line
(*Source · Topic · Date · Ref · File · URL*), so answers still name the specific
ruling/guideline/section/date. Preserve those references in your reply.

## How to answer (do this)

1. **Pick the notebook(s)** for the question — usually exactly one of the four.
   Combine tags only for a genuinely cross-domain question (e.g. stamp duty on a
   *share transfer* touches both direct tax and company law →
   `income-tax,ssm-corporate`). Use `--all` only if the user asks to search
   everything.
2. **Run the query:**
   ```bash
   ~/.claude/skills/ask-notebooks/ask.py --tags <tag> "<the question>"
   ```
   `ask.py` keyword-routes on its own if you omit `--tags`, but passing the tag
   you chose is more reliable. It asks each matching notebook in a **fresh chat**
   (`nlm query notebook <id> "<question>" --new-conversation`), so the answer
   always comes from the notebook's *current* sources, never from an earlier
   answer in the same chat. The flip side: it has **no memory of previous
   questions** — for a follow-up, restate the context in the new question.
3. **Return the answer**, keeping the specific references the model names (ruling
   number, section, date) — those come from the provenance headers and are the
   real citations. NotebookLM's own `[n]` markers point at the merged Markdown
   file, so lead with the named source, not the `[n]`. If nothing relevant comes
   back, say so rather than answering from general knowledge.

Direct equivalent if you prefer the raw CLI (one notebook, fresh chat):
`nlm query notebook <notebook-id> "<question>" --new-conversation`.
The raw CLI does not add the replaced-ruling instruction, so prefer `ask.py`.
**Don't use `nlm cross query`**: it always continues the notebook's existing chat,
and on 2026-12-17 it answered "As listed earlier" with superseded e-Invoice
guideline versions after the notebook had been updated.

## Where this can run

- **This Mac** (nlm is authed here): run `ask.py` directly, as above.
- **Another Mac over SSH:** two options —
  - SSH into the authed Mac and run it there:
    `ssh HenYees-MacBook-Pro '~/.claude/skills/ask-notebooks/ask.py --tags stamp-duty "…"'`
  - Or run `ask.py` locally but forward the NotebookLM call to the authed Mac:
    `NLM_SSH_HOST=HenYees-MacBook-Pro ~/.claude/skills/ask-notebooks/ask.py "…"`
    (used automatically when `nlm` isn't installed on the local machine).
- **openclaw (WhatsApp/Telegram):** openclaw runs `claude -p`, which discovers this
  skill from `~/.claude/skills`. A message like *"ask my notebooks: what is the
  stamp duty relief for associated companies?"* triggers it. Keep the reply concise
  for chat. In an interactive terminal you can push the answer to WhatsApp with the
  `send-whatsapp` skill; under the openclaw tax bridge the gateway handles delivery
  (don't send from `claude -p`).

## Requirements / troubleshooting

- Needs `nlm` authenticated on whatever machine actually runs the query
  (`nlm login`; `nlm doctor` to diagnose). If it isn't, set `NLM_SSH_HOST` to a Mac
  that is (default suggestion: `HenYees-MacBook-Pro`).
- The notebooks + tags are created/maintained by `tax-monitor` (`md_notebooks.py`,
  daily `reconcile_all_md`). Verify the live tag map any time with `nlm tag list`.
- A cross-query over many notebooks can take 30–120s; that's normal.
