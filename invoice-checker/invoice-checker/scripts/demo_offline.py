"""Try the whole UI with NO API key and NO internet.

This swaps the real AI for a stand-in that "reads" only the sample invoices in ./samples, by looking
up their ground truth. It exists so you can click through the review screen, the duplicate
detection and the approve/reject flow. It does not read any other file: for that you need the real
AI (set ANTHROPIC_API_KEY and run `python -m flask --app app.main run` or gunicorn).

    python scripts/make_samples.py     # once
    python scripts/demo_offline.py     # then open http://127.0.0.1:8000
"""
import copy
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.extract import ExtractionError  # noqa: E402
from app.main import create_app  # noqa: E402

samples = ROOT / "samples"
truth = json.loads((samples / "ground_truth.json").read_text(encoding="utf-8"))
by_hash = {hashlib.sha256((samples / n).read_bytes()).hexdigest(): n for n in truth}


def fake_reader(data: bytes, mime: str) -> dict:
    name = by_hash.get(hashlib.sha256(data).hexdigest())
    if not name:
        raise ExtractionError("Offline demo only understands the files in the samples/ folder.", 422)
    return copy.deepcopy(truth[name]["extraction"])


if __name__ == "__main__":
    app = create_app({"DATA_DIR": Path(tempfile.mkdtemp(prefix="invoice-demo-")), "EXTRACTOR": fake_reader})
    print("Offline demo (stand-in AI, sample files only) on http://127.0.0.1:8000")
    app.run(host="127.0.0.1", port=8000)
