# resume-check

One command runs a resume PDF through thirteen checks, built on open-source tools, and writes one scorecard. Every resume is held to the same limits, so you can compare versions, or compare your resume with someone else's, and get the same answer each time.

```
python check.py my-resume.pdf --pages 1
```

## What it checks

| Check | Tool | Fails when |
|---|---|---|
| Page count | PyMuPDF | the PDF has a different number of pages than `--pages` |
| Text extraction | PyMuPDF and pdfminer.six | fewer than 150 words come out, or the second reader loses more than 5% of them (a scanned or image PDF) |
| Contact details | built in | no email or phone number in the body text |
| White space: last page | PyMuPDF | the last page of a multi-page resume is under half full. Warns under two-thirds. A one-page resume warns when over 15% of the page is blank at the bottom |
| White space: one-word lines | PyMuPDF | warns when a paragraph or bullet ends on a line of one or two words, which wastes a line and looks unfinished |
| Name reading order | pdfminer.six | warns when the name is not near the top of the text a parser reads |
| Applicant-tracking parse | [OpenResume](https://github.com/xitanggg/open-resume) parser | no name or no jobs found. Warns when a job has no title or date |
| AI pipeline reader | [Docling](https://github.com/docling-project/docling) | a figure ($2M, 40%, 150+) or a job header goes missing in the converted text |
| ATS score | [Resume Matcher](https://github.com/srbhr/Resume-Matcher) ATS Check (the rule-based part, no AI) | its score is under 95 out of 100 |
| Spelling and grammar | [LanguageTool](https://github.com/languagetool-org/languagetool) | any issue that is not on your allow list |
| Writing rules | [Vale](https://github.com/vale-cli/vale) with the rules in `rules/vale` | a pronoun (I, we, my) or a cliché (results-driven, spearheaded). Absolute words (every, never) are listed to review |
| Banned words | built in | a word from your `--banned` list appears, such as a client you may not name |
| AI-writing score | [Binoculars](https://arxiv.org/abs/2401.12070) | the score is under 0.90, the paper's cutoff. Optional, needs a GPU |

Three more report what readers want instead of passing or failing:

- **One posting** (`--posting job.txt`): the posting's repeated terms, and which ones the resume lacks.
- **Many postings** (`--postings folder/`): the phrases that show up in the most postings, with the share of postings that use each one, and which ones the resume lacks. Lines that job boards repeat on every page are filtered out.
- **Occupation profile** (`--onet 11-1021.00`): the U.S. Department of Labor's [O*NET](https://www.onetcenter.org/) hot technologies and top skills for that occupation, and which technologies the resume names.

All the limits are in `thresholds.json`. Change them there, and every run after uses the new bar.

## Install

You need Python 3.10 or later, git, Node.js 18 or later and Java 17 or later. [uv](https://docs.astral.sh/uv/) is recommended: the installer uses it to fetch the two Python versions the tools need (3.12, and 3.14 for Resume Matcher).

```
git clone https://github.com/lourubino/resume-check
cd resume-check
python install.py          # add --ai for the AI-writing score (about 28 GB of models)
```

The installer sets up three Python environments, clones Resume Matcher at a pinned commit, downloads Vale 3.30.0 and the O*NET 31.0 database, and installs Playwright for the OpenResume check. Every version is pinned, so two installs give the same results.

Tested on Windows 11. The installer has Linux and macOS paths that have not been tested yet.

## Use

Try it on the sample resume first. Everything in it is made up.

```
.venv/Scripts/python check.py build examples/sample_resume.yaml --pages 1 --allow examples/allow.txt
```

(On Linux and macOS the path is `.venv/bin/python`.)

| Command | What it does |
|---|---|
| `check.py resume.pdf` | checks a PDF |
| `check.py build resume.yaml` | builds the PDF with [RenderCV](https://github.com/rendercv/rendercv), then checks it |
| `check.py fetch "operations manager" --n 50 --out postings` | saves fresh postings from Indeed, LinkedIn, ZipRecruiter and Glassdoor with [JobSpy](https://github.com/speedyapply/JobSpy), one text file each. LinkedIn rate-limits quickly, so expect fewer from it |
| `check.py --selftest` | checks the tool's own text handling |

| Option | Meaning |
|---|---|
| `--pages N` | the page count the resume must have |
| `--posting job.txt` | compare with one posting (repeat for more) |
| `--postings folder/` | compare with every `.txt` posting in a folder, at least 5 |
| `--onet CODE` | compare with an O*NET occupation. Codes are in `vendor/onet/.../Occupation Data.txt` |
| `--allow words.txt` | words the spell check should accept, one per line: your name, employers, products |
| `--banned words.txt` | words that must not appear, one per line |
| `--no-ai` | skip the AI-writing score |
| `--out folder/` | where the scorecard goes (default: next to the PDF) |

The scorecard is written as `<name>.scorecard.md` and `<name>.scorecard.json`, and printed. The exit code is 1 when any check fails, so it works in a script or CI.

## Reading the scorecard

- **PASS / FAIL**: measured against `thresholds.json`.
- **WARN**: worth a look, not a failure.
- **SKIP**: a tool is missing or could not run. The detail says why.
- **INFO**: the posting and occupation reports.

Two cautions. The AI-writing score is one signal: detectors mislabel some human writing and miss some AI writing. And the posting reports count words. They tell you what employers ask for most, not whether your resume will get a call.

## Make it yours

- `rules/vale/styles/Resume/`: the pronoun, cliché and absolute-word lists. Add a `.yml` file for a new rule.
- `examples/allow.txt`: the allow-list format.
- `thresholds.json`: every pass mark.

## Credits and licenses

This project is MIT licensed (see `LICENSE`). It runs these tools under their own licenses: PyMuPDF (AGPL-3.0, or a commercial license from Artifex), pdfminer.six (MIT), Docling (MIT), Resume Matcher (Apache-2.0), OpenResume (AGPL-3.0, used through its public parser page), LanguageTool (LGPL-2.1) through language-tool-python (GPL-3.0), Vale (MIT), RenderCV (MIT), JobSpy (MIT), scikit-learn (BSD-3-Clause). `binoculars.py` implements the method of Hans et al. 2024, whose reference code is BSD-3-Clause.

This tool includes information from the O*NET 31.0 Database by the U.S. Department of Labor, Employment and Training Administration (USDOL/ETA). Used under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) license. O*NET® is a trademark of USDOL/ETA.
