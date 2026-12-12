"""verify_weights.check 的测试：用临时目录和临时清单，不需要真模型。"""
import hashlib
import json

import verify_weights as vw

REPO = "mistralai/Ministral-3-8B-Instruct-2512-BF16"


def entry(data, lfs):
    if lfs:
        return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return {"size": len(data), "git_sha1": hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()}


def setup(tmp_path, monkeypatch, skip=(), corrupt=()):
    files = {"config.json": b'{"a": 1}', "README.md": b"hi", "tokenizer.json": b"tok" * 10,
             "consolidated.safetensors": b"C" * 50, "params.json": b"{}", "tekken.json": b"T" * 9,
             "model.safetensors.index.json": b"{}", **{f"model-0000{i}-of-00004.safetensors": bytes([i]) * 40
                                                        for i in range(1, 5)}}
    man = {REPO: {"revision": "x" * 40, "files": {k: entry(v, k.endswith((".safetensors", "tokenizer.json", "tekken.json")))
                                                 for k, v in files.items()}}}
    mp = tmp_path / "m.json"
    mp.write_text(json.dumps(man))
    monkeypatch.setattr(vw, "MANIFEST", mp)
    d = tmp_path / "model"
    d.mkdir()
    for k, v in files.items():
        if k in skip:
            continue
        (d / k).write_bytes(v[:-1] + b"Z" if k in corrupt else v)
    return d


def test_all_match(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch)
    assert vw.check(REPO, d, quiet=True)[0] == 0


def test_corrupt_weight_fails(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch, corrupt={"model-00002-of-00004.safetensors"})
    assert vw.check(REPO, d, quiet=True)[0] == 1


def test_corrupt_small_file_fails(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch, corrupt={"config.json"})
    assert vw.check(REPO, d, quiet=True)[0] == 1


def test_missing_readme_ok(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch, skip={"README.md"})
    assert vw.check(REPO, d, quiet=True)[0] == 0


def test_one_whole_format_missing_ok(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch, skip={"consolidated.safetensors", "params.json", "tekken.json"})
    fails, notes = vw.check(REPO, d, quiet=True)
    assert fails == 0 and any("Hugging Face 格式" in n for n in notes)


def test_partial_format_missing_fails(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch, skip={"consolidated.safetensors"})
    assert vw.check(REPO, d, quiet=True)[0] == 1


def test_missing_config_fails(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch, skip={"config.json"})
    assert vw.check(REPO, d, quiet=True)[0] == 1


def test_unknown_repo_fails(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch)
    assert vw.check("other/model", d, quiet=True)[0] == 1


def test_real_manifest_matches_prereg():
    import cloud_check
    man = json.loads(vw.MANIFEST.read_text())
    assert {r: v["revision"] for r, v in man.items()} == cloud_check.REVISIONS == vw.REVISIONS
