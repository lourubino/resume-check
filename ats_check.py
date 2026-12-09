"""Resume Matcher's ATS Check (no AI): extractability, sections, score out of 100. Runs inside .venv-rm (Python 3.14).
Usage: .venv-rm/.../python ats_check.py <resume.pdf>   -> one JSON object on stdout
"""
import asyncio, json, os, pathlib, sys

backend = pathlib.Path(__file__).resolve().parent / "vendor" / "Resume-Matcher" / "apps" / "backend"
sys.path.insert(0, str(backend))
os.chdir(backend)
os.environ.setdefault("LLM_API_KEY", "not-used-by-the-ats-check")
from app.services.ats_parse import parse_check_bytes  # noqa: E402

pdf = pathlib.Path(sys.argv[1])
r = asyncio.run(parse_check_bytes(pdf.read_bytes(), pdf.name))
print(json.dumps(r.model_dump(mode="json") if hasattr(r, "model_dump") else r, default=str))
