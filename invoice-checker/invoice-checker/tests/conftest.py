import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import make_samples  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    """Freshly generated sample invoices (dates relative to today) + their ground truth."""
    out = tmp_path_factory.mktemp("samples")
    gt = make_samples.build_all(out)
    return out, gt


@pytest.fixture()
def fake_ai(samples):
    """An 'AI' that returns the ground-truth extraction for a sample file (looked up by file hash).
    Tests can tweak `fake_ai.overrides[filename]` to simulate the AI misreading something."""
    out, gt = samples
    by_hash = {hashlib.sha256((out / n).read_bytes()).hexdigest(): n for n in gt}

    def extractor(data: bytes, mime: str) -> dict:
        name = by_hash[hashlib.sha256(data).hexdigest()]
        result = copy.deepcopy(gt[name]["extraction"])
        result.update(extractor.overrides.get(name, {}))
        return result

    extractor.overrides = {}
    return extractor


@pytest.fixture()
def client(tmp_path, fake_ai):
    app = create_app({"DATA_DIR": tmp_path / "data", "EXTRACTOR": fake_ai, "TESTING": True})
    c = app.test_client()
    c.ai = fake_ai
    return c


def upload(client, samples, name):
    out, _ = samples
    data = (out / name).read_bytes()
    import io
    return client.post("/api/invoices", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")


def codes(inv, severity=None):
    return {i["code"] for i in inv["issues"] if severity is None or i["severity"] == severity}
