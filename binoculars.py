"""AI-writing score with Binoculars (Hans et al. 2024, arXiv 2401.12070; reference code github.com/ahans30/Binoculars, BSD-3).
Score = log-perplexity under the performer / cross-perplexity of observer vs performer. LOW score = likely AI-written;
the paper's cutoff is about 0.90.

Usage: python binoculars.py <out.json> <file.txt|url> [...]

Model pair: the paper's Falcon-7B + Falcon-7B-Instruct (about 28 GB to download). Each needs about 14 GB of GPU memory, so they
load one at a time: an observer pass over every chunk first, then a performer pass. Without a CUDA GPU it runs on the CPU, slowly.
ponytail: the observer's distribution is kept as its top-512 tokens per position (the tail is dropped from the cross-entropy sum);
ceiling = a slightly low cross-entropy on very flat distributions; upgrade = keep the full distribution on disk.
"""
import gc, json, os, re, sys, time, urllib.request, html as H
import torch
from transformers import AutoTokenizer, AutoModelForCausalLM

OBSERVER = os.environ.get("BINO_OBSERVER", "tiiuae/falcon-7b")
PERFORMER = os.environ.get("BINO_PERFORMER", "tiiuae/falcon-7b-instruct")
CHUNK, K = 512, 512
dev = "cuda" if torch.cuda.is_available() else "cpu"
tok = AutoTokenizer.from_pretrained(OBSERVER)


def page_text(src):
    if src.startswith("http"):
        req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0"})
        h = urllib.request.urlopen(req, timeout=60).read().decode("utf8", "ignore")
        h = " ".join(re.findall(r"<p[\s>][\s\S]*?</p>", h, re.I))  # paragraph prose only
        return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", h))).strip()
    return re.sub(r"\s+", " ", open(src, encoding="utf8").read()).strip()


def gpu_lock():
    """One scan at a time: a second 7B model on the same GPU spills into system RAM and swaps the machine.
    An OS file lock, released when the process exits, even on a crash.
    ponytail: polls every 5 s with no timeout; ceiling = a hung scan blocks the queue until it is killed."""
    global _lockf
    _lockf = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".gpu.lock"), "a+")
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                _lockf.seek(0); msvcrt.locking(_lockf.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(_lockf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            print("waiting for another scan to finish...", file=sys.stderr, flush=True); time.sleep(5)


def _load(name):
    return AutoModelForCausalLM.from_pretrained(name, dtype=torch.bfloat16, device_map=dev).eval()


@torch.no_grad()
def score_many(texts):
    """Returns, for each text, the list of per-chunk Binoculars scores (chunks under 64 tokens are skipped)."""
    gpu_lock()
    owner, chunks = [], []
    for n, t in enumerate(texts):
        ids = tok(t).input_ids
        for i in range(0, len(ids), CHUNK):
            if len(ids[i:i + CHUNK]) >= 64:
                owner.append(n); chunks.append(torch.tensor(ids[i:i + CHUNK]).unsqueeze(0))
    m = _load(OBSERVER); top = []
    for x in chunks:
        p = torch.softmax(m(x.to(dev)).logits[0, :-1].float(), -1)
        v, i = p.topk(K, -1); top.append((v.half().cpu(), i.cpu()))
    del m; gc.collect(); torch.cuda.empty_cache()
    m = _load(PERFORMER); out = [[] for _ in texts]
    for n, x, (v, i) in zip(owner, chunks, top):
        x = x.to(dev); lp = torch.log_softmax(m(x).logits[0, :-1].float(), -1)
        ppl = torch.nn.functional.nll_loss(lp, x[0, 1:])
        xppl = (-(v.to(dev).float() * lp.gather(-1, i.to(dev))).sum(-1)).mean()
        out[n].append((ppl / xppl).item())
    del m; gc.collect(); torch.cuda.empty_cache()
    return out


if __name__ == "__main__":
    outp, *srcs = sys.argv[1:]
    texts = [page_text(s) for s in srcs]
    scores = score_many([t if len(t.split()) >= 80 else "" for t in texts])
    rows = [{"src": s, "words": len(t.split()), "chunks": len(sc), "score": round(sum(sc) / len(sc), 4) if sc else None,
             "min_chunk": round(min(sc), 4) if sc else None} for s, t, sc in zip(srcs, texts, scores)]
    json.dump(rows, open(outp, "w"), indent=1)
    for r in rows: print(json.dumps(r))
