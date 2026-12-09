// OpenResume parser check: uploads each PDF to open-resume.com/resume-parser (the open-source parser's public page)
// in headless Chromium and prints the parsed table as JSON. Run from this folder: node openresume.mjs <file.pdf> [...]
import { chromium } from "playwright";

const files = process.argv.slice(2);
const b = await chromium.launch();
const out = {};
try {
  const p = await b.newPage({ viewport: { width: 1400, height: 1000 } });
  for (const f of files) {
    await p.goto("https://open-resume.com/resume-parser", { waitUntil: "networkidle" });
    await p.locator("input[type=file]").first().setInputFiles(f);
    await p.waitForTimeout(6000);
    out[f] = await p.evaluate(() => [...document.querySelectorAll("table tr")]
      .map(tr => [...tr.querySelectorAll("th,td")].map(c => c.innerText.trim().replace(/\s+/g, " ")))
      .filter(r => r.length));
  }
} finally { await b.close(); }
console.log(JSON.stringify(out));
