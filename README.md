# Service assistant for Swiss solar plants

Ask a question in English or German. The assistant answers from two German PDF guides, cites the page, and says so when the guides don't have the answer.

**Demo only, not maintenance or legal guidance.** Private project, not affiliated with or endorsed by the publishers of the guides.

## Sources

Create a folder called `manuals` next to `assistant.py`, download both guides and save them there under these names. The PDFs are not part of this repository.

| Save as | Guide |
|---|---|
| `9862-2019.08.07_Leitfaden_Betriebsführung_Final_DE.pdf` | [Leitfaden Betriebsführung Photovoltaik](https://pubdb.bfe.admin.ch/de/publication/download/9862), August 2019 |
| `250211_leitfaden_alpine-pv-kraftwerke.pdf` | [Leitfaden zu PV-Kraftwerken in den Alpen](https://www.swissolar.ch/01_wissen/fachwissen/photovoltaik/leitfaeden/250211_leitfaden_alpine-pv-kraftwerke.pdf), April 2025 |

## Setup

Needs Python 3.10 or newer and a Claude API key.

    python3 -m venv .venv
    source .venv/bin/activate            # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    export ANTHROPIC_API_KEY="your-key"  # Windows PowerShell: $env:ANTHROPIC_API_KEY="your-key"

Never save the key in a file that goes to GitHub.

## Use

    python assistant.py page betrieb_2019 19                       # read one page, free
    python assistant.py ask "How should I clean the modules?"
    python assistant.py test --mode full --limit 3                 # quick trial
    python assistant.py test --mode full
    python assistant.py test --mode search
    python assistant.py score results_full.csv

Check every expected answer against the PDF before testing, then set `checked_in_pdf` to `yes` in `testset.csv`. In `expected_pages`, `;` means both pages are needed and `|` means either is fine, for example `betrieb_2019:17; betrieb_2019:19|21`. If page numbers are off by the same amount everywhere, change `PAGE_OFFSET` in `assistant.py`.

## How it works

- **full:** Claude gets both guides with every question.
- **search:** Claude first turns the question into German search words. A word search (BM25) picks the 8 best pages, and Claude sees only those.

The script checks page numbers (one page either side counts) and refusals. A person marks whether each answer is correct.

## Results

20 questions, one run per mode, Claude Sonnet 5.6, December 2026. All expected answers were checked in the PDFs before testing.

| | full | search |
|---|---|---|
| **Correct answers (marked by hand)** | **20 of 20** | **18 of 20** |
| Simple questions | 10 of 10 | 10 of 10 |
| Combined questions | 5 of 5 | 3 of 5 |
| Correctly said "not in the guides" | 5 of 5 | 5 of 5 |
| Input tokens per question | 122,131 | 11,301 |
| Average time per question | 3.8 s | 4.5 s |

Search sent 91% less text but got two combined questions wrong. It was also slightly slower, because it makes two calls to Claude: one for the search words, one for the answer.

**Cost depends on how it is used** (estimates from list prices, not from a bill). A single question costs about $0.31 in full mode and $0.03 in search mode. When questions follow each other within five minutes, full mode reuses the cached guides, and 20 questions cost about $0.60 either way.

**For two short guides, full mode is the better choice.** Search becomes necessary when there are too many manuals to send at once.

## What failed

Both errors were in search mode, on questions that need two separate passages. In each case the answer did not use the page with the missing half, most likely because the search did not select it. The script does not yet log which pages were selected, so this is not confirmed.

- **Question 11:** did not find the best season for maintenance (page 26 of the 2019 guide).
- **Question 13:** did not find the advice against clearing snow with brooms or shovels (page 31 of the 2019 guide).

Both times the assistant said "the guides" do not contain this, although it had seen only 8 pages. For service staff, that false certainty is more serious than a missing answer.

**The automatic check missed question 13.** It accepts one page either side, and the assistant had cited page 30 for something else. Reading the answers by hand caught the error.

Some correct answers also contained more detail than the question needed.

## Limits

20 questions is a small test, and one person wrote the marks. A difference of two answers shows where to look, not a reliable error rate.

## Next steps

1. Log the pages that search selects.
2. Send 12 pages instead of 8, and search separately for each part of a two-part question.
3. In search mode, say "not in the pages I found" instead of "not in the guides".
4. Ask for shorter answers, keeping safety conditions.
5. Rerun all 20 questions, plus new ones not used for tuning.

Before real use, it would also need access control, a data protection review, a process for updating the guides, and human checks on safety-relevant answers.
