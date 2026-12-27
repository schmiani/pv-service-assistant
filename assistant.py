"""Service assistant for Swiss solar plants: answers questions from PDF guides, with page numbers.

  python assistant.py page betrieb_2019 19          show the text of one page (no API cost)
  python assistant.py ask "How do I clean modules?" ask one question
  python assistant.py test --mode full              run all test questions, sending the whole guides
  python assistant.py test --mode search            run them again, sending only the best pages
  python assistant.py score results_full.csv        add up the scores
"""
import argparse
import csv
import io
import json
import math
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
MODEL = "claude-sonnet-5-6"   # other models: platform.claude.com/docs/en/models/overview
PAGES_TO_SEND = 8             # search mode: how many pages Claude gets to see

# Name used in answers -> file in the manuals folder, and a short description for Claude.
GUIDES = {
    "betrieb_2019": ("9862-2019.08.07_Leitfaden_Betriebsführung_Final_DE.pdf", "Leitfaden Betriebsführung Photovoltaik, August 2019"),
    "alpin_2025": ("250211_leitfaden_alpine-pv-kraftwerke.pdf", "Leitfaden zu PV-Kraftwerken in den Alpen, April 2025"),
}
# If the number printed on a page differs from its position in the PDF, correct it here.
# Example: printed page 1 is the 2nd page of the file -> 1
PAGE_OFFSET = {"betrieb_2019": 0, "alpin_2025": 0}

RULES = """You answer questions about solar plants for service staff, using ONLY the guide pages provided.

- Answer in the language of the question. The guides are in German.
- If the pages do not contain the answer, set "found" to false, leave "sources" empty, and say it is \
not in the guides. Never fill gaps from general knowledge.
- Cite every page you relied on.
- If you use more than one guide, say which guide says what, and mention the year of each.
- Keep any safety condition or limit that belongs to the answer.
- Keep the answer under 120 words.

Reply with JSON only, no other text:
{"answer": "...", "found": true, "sources": [{"guide": "betrieb_2019", "page": 19}]}"""


# ---------- 1. Read the PDFs ----------

def load_pages():
    from pypdf import PdfReader
    pages = []
    for name, (filename, _) in GUIDES.items():
        path = HERE / "manuals" / filename
        if not path.exists():
            sys.exit(f"Missing file: {path}\nDownload the guide and save it under that name (see README).")
        for position, page in enumerate(PdfReader(path).pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append({"guide": name, "page": position - PAGE_OFFSET[name], "text": text})
    if sum(len(p["text"]) for p in pages) < 1000:
        sys.exit("Almost no text found. The PDFs may be scans, which this script cannot read.")
    return pages


def as_text(pages):
    return "\n\n".join(
        f'<page guide="{p["guide"]}" title="{GUIDES[p["guide"]][1]}" number="{p["page"]}">\n{p["text"]}\n</page>'
        for p in pages)


# ---------- 2. Find the best pages (search mode) ----------

def pieces(text):
    """Cut words into 5-letter pieces, so 'Wartung' also matches 'Anlagenwartung'."""
    result = []
    for word in re.findall(r"\w+", text.lower()):
        result += [word] if len(word) <= 5 else [word[i:i + 5] for i in range(len(word) - 4)]
    return result


def best_pages(query, pages, count=PAGES_TO_SEND):
    """BM25: a standard formula that ranks pages by shared words, with rare words counting more."""
    counts = [Counter(pieces(p["text"])) for p in pages]
    lengths = [sum(c.values()) for c in counts]
    average = sum(lengths) / len(lengths) or 1
    scores = [0.0] * len(pages)
    for piece in set(pieces(query)):
        containing = sum(1 for c in counts if piece in c)
        if not containing:
            continue
        rarity = math.log(1 + (len(pages) - containing + 0.5) / (containing + 0.5))
        for i, c in enumerate(counts):
            f = c[piece]
            scores[i] += rarity * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * lengths[i] / average))
    ranked = sorted(range(len(pages)), key=lambda i: scores[i], reverse=True)
    return [pages[i] for i in sorted(ranked[:count]) if scores[i] > 0]


# ---------- 3. Ask Claude ----------

def call_claude(client, system, question, usage):
    reply = client.messages.create(model=MODEL, max_tokens=8000, system=system,
                                   messages=[{"role": "user", "content": question}])
    u = reply.usage
    usage["input"] += (u.input_tokens + (getattr(u, "cache_read_input_tokens", 0) or 0)
                       + (getattr(u, "cache_creation_input_tokens", 0) or 0))
    usage["output"] += u.output_tokens
    if reply.stop_reason == "max_tokens":
        raise ValueError("The reply was cut off. Raise max_tokens in call_claude.")
    return "".join(block.text for block in reply.content if block.type == "text")


def read_json(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError(f"Claude did not return JSON: {text[:200]}")
    data = json.loads(text[start:end + 1])
    return {"answer": str(data["answer"]), "found": bool(data["found"]), "sources": data.get("sources") or []}


def ask(client, question, pages, mode):
    usage = {"input": 0, "output": 0}
    started = time.time()
    if mode == "search":
        # The question may be in English but the guides are German, so get German search words first.
        words = call_claude(client, "Turn the question into 8-15 German search words for a solar guide, "
                            "including synonyms. Reply with the words only.", question, usage)
        pages = best_pages(question + " " + words, pages)
    # cache_control lets repeated questions reuse the same pages at a lower price.
    system = [{"type": "text", "text": RULES},
              {"type": "text", "text": "<guides>\n" + as_text(pages) + "\n</guides>",
               "cache_control": {"type": "ephemeral"}}]
    result = read_json(call_claude(client, system, question, usage))
    result.update(seconds=round(time.time() - started, 1), input_tokens=usage["input"],
                  output_tokens=usage["output"])
    return result


# ---------- 4. Test and score ----------

def read_csv(path):
    """Read a CSV saved by this script or by Excel, which may use semicolons and another encoding."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    header = text.split("\n")[0]
    delimiter = ";" if header.count(";") > header.count(",") else ","
    return list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))


def parse_sources(text):
    """'betrieb_2019:17; betrieb_2019:19|21' -> [('betrieb_2019', [17]), ('betrieb_2019', [19, 21])]
    A semicolon means both are needed. A | means either page is fine."""
    result = []
    for part in text.split(";"):
        if part.strip():
            guide, numbers = part.split(":")
            result.append((guide.strip(), [int(n) for n in numbers.split("|")]))
    return result


def pages_match(expected, sources):
    """Every expected entry must be cited. One page either side counts, as passages can run over."""
    cited = set()
    for s in sources:
        try:
            cited.add((s["guide"], int(s["page"])))
        except (KeyError, TypeError, ValueError):
            pass
    return all(any(guide == g and abs(page - n) <= 1 for g, page in cited for n in numbers)
               for guide, numbers in expected)


def run_tests(client, pages, mode, limit=None):
    tests = read_csv(HERE / "testset.csv")
    unchecked = sum(t["checked_in_pdf"].strip().lower() != "yes" for t in tests)
    if unchecked:
        print(f"Note: {unchecked} of {len(tests)} questions are not yet marked as checked in the PDF.\n")
    out = HERE / f"results_{mode}.csv"
    fields = ["id", "type", "question", "expected_answer", "answer", "expected_pages", "cited_pages",
              "auto_check", "answer_correct", "seconds", "input_tokens", "output_tokens"]
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields)
        writer.writeheader()
        for t in tests[:limit]:
            row = {k: t[k] for k in ("id", "type", "question", "expected_answer", "expected_pages")}
            try:
                r = ask(client, t["question"], pages, mode)
                if t["type"] == "not_in_guides":
                    passed = not r["found"]
                else:
                    passed = r["found"] and pages_match(parse_sources(t["expected_pages"]), r["sources"])
                row.update(answer=r["answer"], auto_check="pass" if passed else "FAIL",
                           cited_pages="; ".join(f'{s.get("guide")}:{s.get("page")}' for s in r["sources"]
                                                 if isinstance(s, dict)),
                           seconds=r["seconds"], input_tokens=r["input_tokens"],
                           output_tokens=r["output_tokens"])
            except (ValueError, KeyError, TypeError) as error:
                row.update(answer=f"ERROR: {error}", auto_check="FAIL")
            writer.writerow(row)
            f.flush()
            print(f'{row["id"]:>3}  {row["auto_check"]:4}  {row["question"][:70]}')
    print(f"\nSaved {out.name}. Read each answer and enter yes or no under answer_correct,"
          f"\nthen run: python assistant.py score {out.name}")


def score(path):
    rows = read_csv(path)
    if not rows:
        sys.exit("No results in this file.")
    marked = [r for r in rows if r["answer_correct"].strip().lower() in ("yes", "no")]
    right = sum(r["answer_correct"].strip().lower() == "yes" for r in marked)
    print(f"Answers correct (your marks): {right} of {len(marked)} marked, {len(rows)} in total")
    if len(marked) < len(rows):
        print("  Not finished: some answers have no yes/no yet.")
    for kind, label in (("simple", "Right page, simple"), ("combined", "Right pages, combined"),
                        ("not_in_guides", "Correctly said 'not in the guides'")):
        group = [r for r in rows if r["type"] == kind]
        if group:
            print(f'{label}: {sum(r["auto_check"] == "pass" for r in group)} of {len(group)}')
    timed = [r for r in rows if r["seconds"]]
    if timed:
        print(f'Average per question: {sum(float(r["seconds"]) for r in timed) / len(timed):.1f} s, '
              f'{sum(int(r["input_tokens"]) for r in timed) / len(timed):,.0f} input tokens')


# ---------- Start ----------

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("page"); p.add_argument("guide", choices=GUIDES); p.add_argument("number", type=int)
    p = sub.add_parser("ask"); p.add_argument("question"); p.add_argument("--mode", choices=["full", "search"], default="full")
    p = sub.add_parser("test"); p.add_argument("--mode", choices=["full", "search"], default="full")
    p.add_argument("--limit", type=int, help="only the first N questions")
    p = sub.add_parser("score"); p.add_argument("file")
    args = parser.parse_args()

    if args.command == "score":
        return score(args.file)
    pages = load_pages()
    if args.command == "page":
        hits = [p for p in pages if p["guide"] == args.guide and p["page"] == args.number]
        return print(hits[0]["text"] if hits else "No such page.")

    import anthropic
    client = anthropic.Anthropic()   # reads the key from ANTHROPIC_API_KEY
    try:
        if args.command == "test":
            return run_tests(client, pages, args.mode, args.limit)
        r = ask(client, args.question, pages, args.mode)
        print(r["answer"])
        for s in r["sources"]:
            print(f'  Source: {GUIDES.get(s.get("guide"), ("", s.get("guide")))[1]}, page {s.get("page")}')
    except anthropic.AuthenticationError:
        sys.exit("The API key was not accepted. Check ANTHROPIC_API_KEY.")
    except anthropic.APIError as error:
        sys.exit(f"The Claude API returned an error: {error}")
    except TypeError as error:
        if "authentication" in str(error).lower():
            sys.exit("No API key found. Set ANTHROPIC_API_KEY first (see README).")
        raise


if __name__ == "__main__":
    main()
