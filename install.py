"""Set up every tool resume-check uses, in this folder. Run once:  python install.py [--ai]

Needs: Python 3.10+, git, Node.js 18+ (for the OpenResume parser), Java 17+ (for LanguageTool).
uv (https://docs.astral.sh/uv/) is used when present: it also fetches Python 3.12 and 3.14 for you. Without uv, the main
environment uses the Python running this script, and Resume Matcher's check needs a Python 3.14 on PATH as python3.14.
--ai also sets up the AI-writing score (Binoculars): about 28 GB of model downloads, best with a 16 GB CUDA GPU.
"""
import io, os, pathlib, platform, shutil, subprocess, sys, tarfile, urllib.request, zipfile

HERE = pathlib.Path(__file__).resolve().parent
V = HERE / "vendor"
BIN = "Scripts" if os.name == "nt" else "bin"
EXE = ".exe" if os.name == "nt" else ""
RM_REPO, RM_COMMIT = "https://github.com/srbhr/Resume-Matcher.git", "959e4587dab33d7ff849d822b8182e11e7669dfc"
VALE = "3.30.0"
ONET = "https://www.onetcenter.org/dl_files/database/db_31_0_text.zip"  # O*NET 31.0, CC BY 4.0
UV = shutil.which("uv")


def run(*cmd, cwd=None):
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=cwd, check=True)


def venv(name, py, req=None, editable=None):
    d = HERE / name
    if UV:
        run(UV, "venv", "--allow-existing", "--python", py, d)
        pip = [UV, "pip", "install", "--python", d / BIN / f"python{EXE}"]
    else:
        run(shutil.which(f"python{py}") or sys.executable, "-m", "venv", d)
        pip = [d / BIN / f"python{EXE}", "-m", "pip", "install"]
    run(*pip, *(["-r", req] if req else ["-e", editable]))


def fetch(url):
    print("+ download", url, flush=True)
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "resume-check-installer"}), timeout=300).read()


def vale():
    sysname, arch = platform.system(), platform.machine().lower()
    name = {"Windows": "Windows_64-bit.zip", "Linux": "Linux_64-bit.tar.gz",
            "Darwin": "macOS_arm64.tar.gz" if arch in ("arm64", "aarch64") else "macOS_64-bit.tar.gz"}[sysname]
    data = fetch(f"https://github.com/vale-cli/vale/releases/download/v{VALE}/vale_{VALE}_{name}")
    out = V / "vale"; out.mkdir(parents=True, exist_ok=True)
    if name.endswith(".zip"):
        zipfile.ZipFile(io.BytesIO(data)).extract(f"vale{EXE}", out)
    else:
        tarfile.open(fileobj=io.BytesIO(data)).extract("vale", out, filter="data")
        (out / "vale").chmod(0o755)


def main():
    V.mkdir(exist_ok=True)
    venv(".venv", "3.12", req=HERE / "requirements.txt")
    rm = V / "Resume-Matcher"
    if not rm.exists():
        run("git", "clone", "--quiet", RM_REPO, rm)
    run("git", "-c", "advice.detachedHead=false", "checkout", "--quiet", RM_COMMIT, cwd=rm)
    venv(".venv-rm", "3.14", editable=rm / "apps" / "backend")
    if not (V / "vale" / f"vale{EXE}").exists():
        vale()
    if not any((V / "onet").glob("db_*_text")):
        (V / "onet").mkdir(exist_ok=True)
        zipfile.ZipFile(io.BytesIO(fetch(ONET))).extractall(V / "onet")
    npm = shutil.which("npm")
    if npm:
        run(npm, "install", "--silent", cwd=HERE / "node")
        run(shutil.which("npx"), "playwright", "install", "chromium", cwd=HERE / "node")
    else:
        print("! Node.js not found: the OpenResume check will be skipped")
    if not shutil.which("java"):
        print("! Java not found: the LanguageTool spelling and grammar check will be skipped")
    if "--ai" in sys.argv:
        venv(".venv-ai", "3.12", req=HERE / "requirements-ai.txt")
    print("\ndone. Try:  " + str(pathlib.Path(".venv") / BIN / "python") + " check.py build examples/sample_resume.yaml --pages 1 --allow examples/allow.txt")


if __name__ == "__main__":
    main()
