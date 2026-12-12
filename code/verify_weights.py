"""（导师写，2026-12-04）核对云上的模型文件和预注册锁定的 Hugging Face 版本逐字节相同。

预注册锁定的是 Hugging Face 的 commit（REVISIONS）。在魔搭等平台上，模型可能从 ModelScope 镜像或 hf-mirror 下载，
版本号对不上，但只要每个文件的哈希和那个 commit 里的一样，就是同一份权重。

  python3 verify_weights.py fetch                         # 本地跑（能连 Hugging Face）：生成 model_manifest.json，已提交
  python3 verify_weights.py check Qwen/Qwen3.5-9B /path/to/model_dir   # 云上：核对一个目录

大文件（LFS）比 sha256，小文件（config、tokenizer 等）比 git blob sha1，两者都是 Hugging Face API 给的。
权重、config、tokenizer、chat template 缺一个或不一致 → FAIL；README、LICENSE 之类缺了不算（只列出来）。
目录里多出来的文件（比如 ModelScope 的 configuration.json）只列出来，不判 FAIL。
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "model_manifest.json"
REVISIONS = {"Qwen/Qwen3.5-9B": "c202236235762e1c871ad0ccb60c8ee5ba337b9a",
             "mistralai/Ministral-3-8B-Instruct-2512-BF16": "fb3313d27dd71163eb24636a1845883489b542f2"}
OPTIONAL = (".gitattributes", "README.md", "LICENSE")       # 不影响推理，缺了只提示
# Ministral 仓库里同一份权重存了两种格式，下一种就够：Mistral 原生格式（vLLM 加 --load_format mistral 等参数时用）
# 和 Hugging Face 格式（默认）。缺的文件正好是其中一整组时不判 FAIL，但要说明 vllm serve 只能用另一种。
ALT_FORMATS = {"mistralai/Ministral-3-8B-Instruct-2512-BF16": {
    "Mistral 原生格式": {"consolidated.safetensors", "params.json", "tekken.json"},
    "Hugging Face 格式": {"model-00001-of-00004.safetensors", "model-00002-of-00004.safetensors",
                          "model-00003-of-00004.safetensors", "model-00004-of-00004.safetensors",
                          "model.safetensors.index.json"}}}


def fetch():
    out = {}
    for repo, rev in REVISIONS.items():
        url = f"https://huggingface.co/api/models/{repo}/tree/{rev}?recursive=true"
        with urllib.request.urlopen(url, timeout=60) as r:
            items = json.load(r)
        files = {}
        for x in items:
            if x["type"] != "file":
                continue
            lfs = x.get("lfs")
            files[x["path"]] = ({"size": x["size"], "sha256": lfs["oid"]} if lfs else
                                {"size": x["size"], "git_sha1": x["oid"]})
        out[repo] = {"revision": rev, "files": files}
        print(f"{repo}@{rev[:12]}: {len(files)} 个文件，合计 {sum(f['size'] for f in files.values()) / 1e9:.1f} GB")
    MANIFEST.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(f"写入 {MANIFEST}")


def file_hashes(p, want_git):
    h = hashlib.sha256()
    g = hashlib.sha1(f"blob {p.stat().st_size}\0".encode()) if want_git else None
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
            if g:
                g.update(chunk)
    return h.hexdigest(), (g.hexdigest() if g else None)


def check(repo, model_dir, quiet=False):
    """返回 (fail 数, 说明文字列表)。"""
    man = json.loads(MANIFEST.read_text())
    if repo not in man:
        return 1, [f"{repo} 不在 model_manifest.json 里（不是预注册的模型）"]
    d = Path(model_dir)
    if not d.is_dir():
        return 1, [f"目录不存在：{d}"]
    want = man[repo]["files"]
    fails, notes, ok = 0, [], 0
    missing = {path for path in want if not (d / path).exists() and path not in OPTIONAL}
    notes += [f"缺 {path}（不影响推理）" for path in OPTIONAL if path in want and not (d / path).exists()]
    for fmt, group in ALT_FORMATS.get(repo, {}).items():
        if missing and missing == group:
            other = [k for k in ALT_FORMATS[repo] if k != fmt][0]
            notes.append(f"没下{fmt}（{sorted(group)}），vllm serve 只能按{other}加载")
            missing = set()
    for path in sorted(missing):
        fails += 1
        notes.append(f"FAIL 缺 {path}")
    for path, w in sorted(want.items()):
        p = d / path
        if not p.exists():
            continue
        if p.stat().st_size != w["size"]:
            fails += 1
            notes.append(f"FAIL {path} 大小 {p.stat().st_size}，应为 {w['size']}")
            continue
        sha, git = file_hashes(p, "git_sha1" in w)
        good = (sha == w["sha256"]) if "sha256" in w else (git == w["git_sha1"])
        if good:
            ok += 1
        elif path in OPTIONAL:
            notes.append(f"{path} 内容不同（不影响推理）")
        else:
            fails += 1
            notes.append(f"FAIL {path} 哈希不一致")
        if not quiet:
            print(f"  {'ok ' if good else 'BAD'} {path}", flush=True)
    extra = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file() and str(p.relative_to(d)) not in want
                   and not any(part.startswith(".") for part in p.relative_to(d).parts))
    if extra:
        notes.append(f"目录里多出的文件（不判 FAIL，确认不是另一份权重）：{extra}")
    notes.insert(0, f"{ok}/{len(want)} 个文件和 {repo}@{man[repo]['revision'][:12]} 一致")
    return fails, notes


def main(argv):
    if argv[:1] == ["fetch"]:
        return fetch()
    if len(argv) == 3 and argv[0] == "check":
        fails, notes = check(argv[1], argv[2])
        print("\n".join(notes))
        print("PASS：和预注册版本逐字节相同" if not fails else f"FAIL：{fails} 处不一致，不能用这份模型跑正式实验")
        sys.exit(1 if fails else 0)
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
