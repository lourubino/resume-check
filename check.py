"""resume-check: run every resume check with one command and get one scorecard.

  python check.py <resume.pdf> [--pages N] [--posting job.txt ...] [--postings DIR] [--onet 11-1021.00]
                  [--allow words.txt] [--banned words.txt] [--no-ai] [--out DIR]
  python check.py build <resume.yaml> [same options]      build the PDF with RenderCV, then check it
  python check.py fetch "<search>" [--n 50] [--out DIR]    save fresh postings (JobSpy) as text files
  python check.py --selftest

Pass/fail limits live in thresholds.json, so every resume is held to the same bar. Exit code 1 if any check FAILS.
"""
import argparse, collections, json, os, pathlib, re, subprocess, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
BIN = "Scripts" if os.name == "nt" else "bin"
EXE = ".exe" if os.name == "nt" else ""
RM_PY = HERE / ".venv-rm" / BIN / f"python{EXE}"
AI_PY = pathlib.Path(os.environ.get("RESUME_CHECK_AI_PYTHON") or HERE / ".venv-ai" / BIN / f"python{EXE}")
VALE = HERE / "vendor" / "vale" / f"vale{EXE}"
ONET = HERE / "vendor" / "onet"
T = json.loads((HERE / "thresholds.json").read_text())
FIG = re.compile(r"\$?\d[\d,.]*\s?(?:[MKBk]\b|\+|x\b|%)")  # figures worth tracking: $6.4M, 150+, 33x, 40%
WORD = r"[a-z0-9](?:[a-z0-9+#./-]*[a-z0-9+#])?"  # a word, without trailing sentence punctuation
BOILER = re.compile(r"salar|\bjobs?\b|equal|status|e-?mail|location|sign up|copyright|browse|\bterms\b|description|glassdoor|indeed|linkedin|ziprecruiter|dice|apply|equal opportunity|employer|benefit|401|paid|insurance|"
                    r"pto|disab|veteran|gender|race|religion|national origin|sexual|genetic|posted|pay range|base pay|compensation|"
                    r"privacy|cookie|click|sign in|resume|united states|full time|hybrid|remote|hiring|days ago|dental|vision|medical|"
                    r"\bago\b|updated|conversation|\byr\b|annually|parental|leave|work-life|career growth|company growth|"
                    r"qualified applicants|ideal candidate|state local|\blearn\b|consideration|regard|outlook|balance like|culture values|francisco|new york|\bny\b|protected|identity|applicants|employment opportunity|stability|profile years")
# phrases made only of these words say nothing about the job ("skills ability", "experience years")
FILLER = set("experience years year skills skill ability work working strong knowledge understanding related field "
             "excellent proven ideal candidate preferred required plus including demonstrated".split())


def row(name, status, detail):
    return {"check": name, "status": status, "detail": detail}


def flat(text):
    """PDF text as running prose: rejoin words split at line ends and lines inside a paragraph."""
    return re.sub(r"[ \t]*\n[ \t]*", " ", re.sub(r"-[ \t]*\n(?=[A-Za-z])", "-", text))


# ---------- checks ----------
def check_text(pdf, pages_expected):
    import pymupdf
    from pdfminer.high_level import extract_text
    d = pymupdf.open(pdf)
    text = "".join(p.get_text() for p in d)
    words = len(text.split())
    alt = extract_text(str(pdf))
    kept = len(alt.split()) / max(words, 1)
    spans = [sp for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", []) for sp in l["spans"] if sp["text"].strip()]
    name = max(spans, key=lambda sp: sp["size"])["text"].strip() if spans else ""  # the name is the largest text on page 1
    out = [row("pages", "FAIL" if pages_expected and len(d) != pages_expected else "PASS",
               f"{len(d)} page(s)" + (f", expected {pages_expected}" if pages_expected else ""))]
    st = "FAIL" if words < T["min_words"] or kept < T["text_kept_min"] else ("WARN" if words > T["max_words_per_page"] * len(d) else "PASS")
    out.append(row("text extraction", st, f"{words} words (PyMuPDF); a second reader (pdfminer) kept {kept:.0%}"))
    contact = [k for k, rx in (("email", r"[\w.+-]+@[\w-]+\.[\w.]+"), ("phone", r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")) if not re.search(rx, text)]
    out.append(row("contact details", "FAIL" if contact else "PASS", "missing: " + ", ".join(contact) if contact else "email and phone found in the body"))
    pos = alt.find(name) if name else -1
    out.append(row("name reading order", "PASS" if 0 <= pos < 120 else "WARN",
                   f"'{name}' is {'near the top' if 0 <= pos < 120 else 'NOT near the top'} of pdfminer's reading order (character {pos}; a headline above it is fine)"))
    out += check_whitespace(d)
    return text, name, out


def check_whitespace(d):
    """Two white-space faults: a thin last page, and paragraphs that end on a line of one or two words."""
    pages = [[b for b in p.get_text("dict")["blocks"] if b.get("lines")] for p in d]
    top = min(b["bbox"][1] for bl in pages for b in bl)
    # the text area ends where the fullest page ends (a one-page resume is judged against its own page)
    bottom = max(max(b["bbox"][3] for b in bl) for bl in (pages[:-1] or pages))
    last = max(b["bbox"][3] for b in pages[-1])
    fill = (last - top) / max(bottom - top, 1)
    out = []
    if len(d) > 1:
        st = "FAIL" if fill < T["last_page_fill_min"] else ("WARN" if fill < T["last_page_fill_good"] else "PASS")
        out.append(row("white space: last page", st, f"page {len(d)} is {fill:.0%} full (under {T['last_page_fill_min']:.0%} fails, "
                       f"under {T['last_page_fill_good']:.0%} warns)" + ("" if st == "PASS" else f". If it will not fill with true material, cut to {len(d) - 1} page(s)")))
    else:
        blank = (d[0].rect.height - last) / d[0].rect.height
        out.append(row("white space: page bottom", "WARN" if blank > T["one_page_blank_max"] else "PASS",
                       f"{blank:.0%} of the page is blank below the last line (over {T['one_page_blank_max']:.0%} warns)"))
    # ponytail: an orphan = a short last line (2 words or fewer, under a quarter of the column) right after a near-full line
    # in the same block; ceiling = a layout that puts each wrapped line in its own block is not caught
    sizes = collections.Counter(round(s["size"], 1) for bl in pages for b in bl for l in b["lines"] for s in l["spans"] if s["text"].strip())
    body = sizes.most_common(1)[0][0] if sizes else 0
    orphans = []
    for bl in pages:
        lines = [(l["bbox"][2] - l["bbox"][0], "".join(s["text"] for s in l["spans"]).strip()) for b in bl for l in b["lines"]]
        col = max((w for w, _ in lines), default=1)
        for b in bl:
            # headings are set larger than body text: skip them
            ls = [(l["bbox"][2] - l["bbox"][0], "".join(s["text"] for s in l["spans"]).strip()) for l in b["lines"]
                  if max(s["size"] for s in l["spans"]) <= body * 1.05]
            ls = [x for x in ls if x[1]]
            orphans += [t for (pw, _), (w, t) in zip(ls, ls[1:]) if len(t.split()) <= 2 and w < 0.25 * col and pw >= 0.85 * col]
    out.append(row("white space: one-word lines", "WARN" if len(orphans) > T["orphan_lines_max"] else "PASS",
                   f"{len(orphans)} paragraph(s) end on a line of one or two words" + (": " + ", ".join(f"'{o}'" for o in orphans[:12]) if orphans else "")))
    return out


def check_openresume(pdf):
    try:
        r = subprocess.run(["node", "openresume.mjs", str(pdf)], cwd=HERE / "node", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        rows = list(json.loads(r.stdout).values())[0]
    except Exception as e:
        return None, [row("OpenResume parser", "SKIP", f"could not run (needs internet and node/playwright): {str(e)[:120]}")]
    res = rows[:next((i for i, x in enumerate(rows) if x[0] == "#"), len(rows))]
    val = lambda k: next((x[1] for x in res if x[0] == k and len(x) > 1), "")
    i = next((i for i, x in enumerate(res) if x == ["Work Experience"]), None)
    jobs = []
    if i is not None:
        for x in res[i + 1:]:
            if len(x) == 1: break
            if x[0] == "Company": jobs.append({"company": x[1]})
            elif jobs: jobs[-1][x[0]] = x[1]
    status = "FAIL" if not val("Name") or not jobs else ("WARN" if any(not j.get("Job Title") or not j.get("Date") for j in jobs) else "PASS")
    det = f"name '{val('Name')}', {len(jobs)} job(s): " + "; ".join(
        f"{j['company'][:40]} / {j.get('Job Title') or 'NO TITLE'} / {j.get('Date') or 'NO DATE'} / {j.get('Descriptions', '').count('•')} bullets" for j in jobs)
    return jobs, [row("OpenResume parser", status, det)]


def check_docling(pdf, text, jobs):
    try:
        from docling.document_converter import DocumentConverter
        md = DocumentConverter().convert(str(pdf)).document.export_to_markdown()
    except Exception as e:
        return [row("Docling (AI pipeline reader)", "SKIP", f"could not run: {str(e)[:120]}")]
    norm = lambda s: re.sub(r"\s+", " ", s.replace("&amp;", "&"))
    md_n = norm(md)
    lost = sorted({f.strip() for f in FIG.findall(text)} - {f.strip() for f in FIG.findall(md_n)})
    lost_jobs = [j["company"] for j in (jobs or []) if norm(j["company"]).split(",")[0] not in md_n]
    heads = [h.lstrip("# ").strip() for h in md.splitlines() if h.startswith("#")]
    st = "FAIL" if lost or lost_jobs else "PASS"
    return [row("Docling (AI pipeline reader)", st, ("lost figures: " + ", ".join(lost) + ". " if lost else "every figure came through. ") +
                ("lost job headers: " + "; ".join(lost_jobs) + ". " if lost_jobs else "") + "headings: " + " > ".join(heads[:14]))]


def check_ats(pdf):
    if not RM_PY.exists():
        return [row("ATS check (Resume Matcher)", "SKIP", "run install.py (needs Python 3.14)")]
    r = subprocess.run([str(RM_PY), str(HERE / "ats_check.py"), str(pdf)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    try:
        d = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return [row("ATS check (Resume Matcher)", "SKIP", f"could not run: {(r.stderr or r.stdout)[-160:]}")]
    notes = [f"{c['id']}={c['status']}" for c in d.get("checks", []) if c.get("status") != "pass"]
    return [row("ATS check (Resume Matcher)", "PASS" if d["overall_score"] >= T["ats_check_min"] else "FAIL",
                f"{d['overall_score']}/100 (content {d.get('content_score')}, extractability {d.get('extractability')})" + (f"; notes: {', '.join(notes)}" if notes else ""))]


def check_languagetool(text, allow):
    try:
        import language_tool_python
        tool = language_tool_python.LanguageTool("en-US")
    except Exception as e:
        return [row("spelling and grammar (LanguageTool)", "SKIP", f"could not start (needs Java 17+): {str(e)[:120]}")]
    prose = flat(text)
    skip = {"WHITESPACE_RULE", "UPPERCASE_SENTENCE_START", "COMMA_PARENTHESIS_WHITESPACE", "EN_QUOTES", "DASH_RULE",
            "PUNCTUATION_PARAGRAPH_END", "EN_COMPOUNDS_MULTI_MODEL", "PLUS_MINUS"}
    hits = []
    for m in tool.check(prose):
        word = prose[m.offset:m.offset + m.error_length]
        if m.rule_id in skip or word.lower() in allow: continue
        if m.rule_id.startswith("MORFOLOGIK") and (re.search(r"\d", word) or word.isupper() or re.search(r"[a-z][A-Z]", word)):
            continue  # acronyms, product names, figures
        hits.append(f"'{word}' ({m.message[:60]}; suggest {', '.join(m.replacements[:2]) or '-'})")
    tool.close()
    return [row("spelling and grammar (LanguageTool)", "PASS" if len(hits) <= T["typos_max"] else "FAIL",
                f"{len(hits)} issue(s)" + (": " + "; ".join(hits[:12]) if hits else ""))]


def check_vale(text, banned):
    out = []
    if VALE.exists():
        with tempfile.TemporaryDirectory() as td:
            f = pathlib.Path(td) / "resume.txt"; f.write_text(flat(text), encoding="utf-8")
            r = subprocess.run([str(VALE), "--config", str(HERE / "rules" / "vale" / ".vale.ini"), "--output", "JSON", str(f)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            alerts = [a for v in (json.loads(r.stdout or "{}") or {}).values() for a in v]
        bad = [a for a in alerts if a["Severity"] in ("error", "warning")]
        soft = [a for a in alerts if a["Severity"] == "suggestion"]
        out.append(row("writing rules (Vale)", "FAIL" if bad else ("WARN" if soft else "PASS"),
                       (f"{len(bad)} breach(es): " + "; ".join(a["Message"] for a in bad[:10]) + ". " if bad else "no pronouns or cliches. ") +
                       (f"{len(soft)} to review: " + "; ".join(a["Match"] for a in soft[:10]) if soft else "")))
    else:
        out.append(row("writing rules (Vale)", "SKIP", "run install.py"))
    if banned:
        found = sorted({w for w in banned if re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", text, re.I)})
        out.append(row("banned words (your list)", "FAIL" if found else "PASS", "found: " + ", ".join(found) if found else f"none of {len(banned)} found"))
    return out


def check_ai(text, no_ai):
    if no_ai:
        return [row("AI-writing score (Binoculars)", "SKIP", "--no-ai")]
    if not AI_PY.exists():
        return [row("AI-writing score (Binoculars)", "SKIP", "no AI Python: run install.py --ai or set RESUME_CHECK_AI_PYTHON")]
    with tempfile.TemporaryDirectory() as td:
        src, out = pathlib.Path(td) / "t.txt", pathlib.Path(td) / "o.json"
        src.write_text(flat(text), encoding="utf-8")
        r = subprocess.run([str(AI_PY), str(HERE / "binoculars.py"), str(out), str(src)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
        try:
            s = json.loads(out.read_text())[0]["score"]
        except Exception:
            return [row("AI-writing score (Binoculars)", "SKIP", f"could not run: {(r.stderr or '')[-160:]}")]
    if s is None:
        return [row("AI-writing score (Binoculars)", "SKIP", "too little text to score")]
    return [row("AI-writing score (Binoculars)", "PASS" if s >= T["ai_score_min"] else "FAIL",
                f"{s:.2f} (above {T['ai_score_min']} reads as human-written)")]


def ngrams(text, n_max=3):
    w = re.findall(WORD, text.lower())
    return {" ".join(w[i:i + n]) for n in range(1, n_max + 1) for i in range(len(w) - n + 1)}


def check_posting(text, postings):
    sys.path.insert(0, str(HERE))
    out = []
    for p in postings:
        from collections import Counter
        stop = set("a an and are as at be by for from has have in is it its of on or our that the their this to was we will with you your "
                   "they them who what which can may must should would could all any each per new job role team work working company "
                   "position years year experience including not also just very well get make do does been being about more".split())
        words = re.findall(WORD, pathlib.Path(p).read_text(encoding="utf-8", errors="ignore").lower())
        c = Counter(" ".join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)
                    if words[i] not in stop and words[i + n - 1] not in stop and not BOILER.search(" ".join(words[i:i + n])))
        top = [t for t, k in c.most_common(400) if k >= 2][:T["posting_top_terms"]]
        have = ngrams(text)
        miss = [t for t in top if t not in have]
        out.append(row(f"posting match: {pathlib.Path(p).name}", "INFO",
                       f"{len(top) - len(miss)}/{len(top)} of the posting's repeated terms are on the resume; missing: " + (", ".join(miss) or "none")))
    return out


def line_key(line):
    """First five all-letter words of a line, lower-cased: equal for lines that differ only by a name, number or id."""
    w = [t.strip(".,:;!?()[]{}'\"™") for t in line.lower().split()]
    return " ".join([t for t in w if t.isalpha()][:5])


def check_postings_dir(text, folder):
    from sklearn.feature_extraction.text import CountVectorizer
    docs = [f.read_text(encoding="utf-8", errors="ignore") for f in sorted(pathlib.Path(folder).glob("*.txt"))]
    # drop job-board page text: a line repeated word for word in 5% of postings, or starting with the same five words in 10%
    # ("Kick off the conversation ... @Company", "Position Id: <id>"), is site chrome, not the employer's words.
    # ponytail: a real requirement line shared verbatim by 5% of postings is dropped too; ceiling = pass clean descriptions (fetch)
    seen = collections.Counter(l.strip() for d in docs for l in set(d.splitlines()) if l.strip())
    pre = collections.Counter(k for d in docs for k in {line_key(l) for l in d.splitlines()} if " " in k)
    keep = lambda l: l.strip() and seen[l.strip()] < max(3, 0.05 * len(docs)) and (
        " " not in line_key(l) or pre[line_key(l)] < max(3, 0.10 * len(docs)))
    docs = ["\n".join(l for l in d.splitlines() if keep(l)) for d in docs]
    if len(docs) < 5:
        return [row("what readers want (postings)", "SKIP", f"need at least 5 postings in {folder}, found {len(docs)}")]
    cv = CountVectorizer(ngram_range=(2, 3), stop_words="english", binary=True, min_df=max(2, len(docs) // 10),
                         token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z+#.-]+\b")
    X = cv.fit_transform(docs)
    share = sorted(((t, n / len(docs)) for t, n in zip(cv.get_feature_names_out(), X.sum(axis=0).A1) if not BOILER.search(t) and not set(t.split()) <= FILLER), key=lambda x: -x[1])
    top = share[:T["postings_top_phrases"]]
    have = ngrams(text)
    on = [t for t, _ in top if t in have]
    return [row("what readers want (postings)", "INFO", f"{len(on)}/{len(top)} of the most-used phrases across {len(docs)} postings are on the resume. Missing: " +
                ", ".join(f"{t} {s:.0%}" for t, s in top if t not in have))]


def check_onet(text, code):
    base = next(ONET.glob("db_*_text"), None)
    if not base:
        return [row(f"O*NET {code}", "SKIP", "run install.py to download the O*NET database")]
    rd = lambda f: [l.split("\t") for l in (base / f).read_text(encoding="utf-8", errors="ignore").splitlines()[1:]]
    title = next((r[1] for r in rd("Occupation Data.txt") if r[0] == code), None)
    if not title:
        return [row(f"O*NET {code}", "SKIP", "unknown occupation code (see 'Occupation Data.txt')")]
    hot = sorted({r[1] for r in rd("Software Skills.txt") if r[0] == code and r[4] == "Y"})
    have = [h for h in hot if re.search(r"(?<![\w])" + re.escape(h) + r"(?![\w])", text, 0 if len(h) <= 3 else re.I)]
    skills = sorted(((r[2], float(r[4])) for f in ("Essential Skills.txt", "Transferable Skills.txt") for r in rd(f) if r[0] == code and r[3] == "IM"),
                    key=lambda x: -x[1])[:8]
    return [row(f"O*NET {code} {title}", "INFO", f"hot technologies on the resume: {len(have)}/{len(hot)} ({', '.join(have) or 'none'}). "
                f"Top skills for this occupation: {', '.join(s for s, _ in skills)}")]


# ---------- commands ----------
def run_checks(pdf, a):
    pdf = pathlib.Path(pdf).resolve()
    allow = {w.strip().lower() for f in (a.allow or []) for w in pathlib.Path(f).read_text(encoding="utf-8").splitlines() if w.strip()}
    banned = [w.strip() for f in (a.banned or []) for w in pathlib.Path(f).read_text(encoding="utf-8").splitlines() if w.strip()]
    text, name, rows = check_text(pdf, a.pages)
    jobs, r = check_openresume(pdf); rows += r
    rows += check_docling(pdf, text, jobs)
    rows += check_ats(pdf)
    rows += check_languagetool(text, allow)
    rows += check_vale(text, banned)
    rows += check_ai(text, a.no_ai)
    rows += check_posting(text, a.posting or [])
    if a.postings: rows += check_postings_dir(text, a.postings)
    if a.onet: rows += check_onet(text, a.onet)
    out = pathlib.Path(a.out or pdf.parent)
    out.mkdir(parents=True, exist_ok=True)
    fails = [r for r in rows if r["status"] == "FAIL"]
    md = [f"# Resume check: {pdf.name}", "", f"**Result: {'FAIL' if fails else 'PASS'}** ({sum(r['status'] == 'PASS' for r in rows)} pass, "
          f"{sum(r['status'] == 'WARN' for r in rows)} warn, {len(fails)} fail, {sum(r['status'] == 'SKIP' for r in rows)} skipped). "
          f"Limits: thresholds.json.", "", "| Check | Result | Detail |", "|---|---|---|"]
    md += [f"| {r['check']} | {r['status']} | {r['detail'].replace('|', '/')} |" for r in rows]
    (out / f"{pdf.stem}.scorecard.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out / f"{pdf.stem}.scorecard.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("\n".join(md))
    return 1 if fails else 0


def build(yaml_path, out):
    yaml_path = pathlib.Path(yaml_path).resolve()  # RenderCV reads a relative -o from the YAML file's folder
    out = pathlib.Path(out or yaml_path.parent / "build").resolve()
    rc = HERE / ".venv" / BIN / f"rendercv{EXE}"
    subprocess.run([str(rc) if rc.exists() else "rendercv", "render", str(yaml_path), "-o", str(out)], check=True,
                   env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})  # its progress ticks crash a Windows console
    return next(out.glob("*.pdf"))


def fetch(search, n, out):
    from jobspy import scrape_jobs
    out = pathlib.Path(out or "postings"); out.mkdir(parents=True, exist_ok=True)
    jobs = scrape_jobs(site_name=["indeed", "linkedin", "zip_recruiter", "glassdoor"], search_term=search, results_wanted=n,
                       country_indeed="USA", linkedin_fetch_description=True)
    k = 0
    for _, j in jobs.iterrows():
        if isinstance(j.get("description"), str) and len(j["description"]) > 500:
            k += 1
            (out / f"{k:03d}-{re.sub(r'[^a-z0-9]+', '-', str(j['company']).lower())[:30]}.txt").write_text(
                f"{j['title']}\n{j['company']}\n{j['job_url']}\n\n{j['description']}", encoding="utf-8")
    print(f"saved {k} postings with descriptions to {out}")


def selftest():
    assert flat("tested, production-\ndeployed code\nnext line") == "tested, production-deployed code next line"
    assert flat("plain- \nEnglish emails") == "plain-English emails"
    assert {f.strip() for f in FIG.findall("grew 33x to $6.4M with 150+ APIs and 40% less")} == {"33x", "$6.4M", "150+", "40%"}
    assert "change management" in ngrams("Led change management.") and "node.js" in ngrams("Built node.js, c++.") and "c++" in ngrams("Built node.js, c++.")
    assert line_key("Position Id: 7c55ab") == line_key("Position Id: a9b8") == "position id"
    assert set("skills ability".split()) <= FILLER and not set("change management".split()) <= FILLER
    assert not BOILER.search("stakeholder management") and BOILER.search("dental vision")
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--selftest"]:
        selftest(); sys.exit(0)
    if sys.argv[1:2] == ["fetch"]:
        p = argparse.ArgumentParser(); p.add_argument("cmd"); p.add_argument("search"); p.add_argument("--n", type=int, default=50); p.add_argument("--out")
        a = p.parse_args(); fetch(a.search, a.n, a.out); sys.exit(0)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", nargs="+", help="resume.pdf, or: build resume.yaml")
    p.add_argument("--pages", type=int, help="expected page count")
    p.add_argument("--posting", action="append", help="a job posting saved as .txt (repeatable)")
    p.add_argument("--postings", help="folder of posting .txt files (see fetch)")
    p.add_argument("--onet", help="O*NET-SOC occupation code, e.g. 11-1021.00")
    p.add_argument("--allow", action="append", help="file of words the spell check should accept (names, products)")
    p.add_argument("--banned", action="append", help="file of words that must not appear (client names, old employers)")
    p.add_argument("--no-ai", action="store_true", help="skip the AI-writing score")
    p.add_argument("--out", help="folder for the scorecard (default: next to the PDF)")
    a = p.parse_args()
    target = build(a.target[1], None) if a.target[0] == "build" else a.target[0]
    sys.exit(run_checks(target, a))
