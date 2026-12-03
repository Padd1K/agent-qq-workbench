"""Build an allowlisted archive and scan real private values without printing them."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parent
VERSION = "2.4.1"
ROOT_FILES = {".gitignore", "LICENSE", "README.md", "SKILL.md", "build_release.py",
              "config.example.json", "provider.example.json", "continuation.example.json"}

def files():
    selected = [ROOT / name for name in sorted(ROOT_FILES)]
    for folder in ("scripts", "tests", "references"):
        selected += sorted(p for p in (ROOT / folder).rglob("*")
                           if p.is_file() and p.suffix in (".py", ".md") and "__pycache__" not in p.parts)
    for folder in ("integrations",):
        selected += sorted(p for p in (ROOT / folder).rglob("*")
                           if p.is_file() and p.suffix in (".py", ".md", ".js", ".yml")
                           and "__pycache__" not in p.parts)
    return selected

def private_values(value, key=""):
    result = []
    if isinstance(value, dict):
        for name, child in value.items():
            result += private_values(child, name)
    elif isinstance(value, list):
        for child in value:
            result += private_values(child, key)
    elif value and re.search(r"secret|token|key|openid|app_id|recipient_qq|sender_qq", key, re.I):
        if len(str(value)) >= 5:
            result.append(str(value).encode())
    return result

def scan(data, private=()):
    # Constructed literals keep the scanner from matching its own source.
    forbidden = [b"api." + b"sgroup.qq.com", b"bots." + b"qq.com/app/",
                 b"C:" + b"\\Users\\", b"D:" + b"\\py\\", b"@" + b"qq.com"]
    if any(token in data for token in [*forbidden, *private]):
        raise ValueError("Private data or transport implementation found; release blocked")
    if re.search(rb"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{24,})", data):
        raise ValueError("Credential-like data found; release blocked")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-config", type=Path)
    args = parser.parse_args()
    private = private_values(json.loads(args.private_config.read_text(encoding="utf-8-sig"))) if args.private_config else []
    selected = files()
    manifest = {}
    for filename in selected:
        data = filename.read_bytes()
        scan(data, private)
        manifest[filename.relative_to(ROOT).as_posix()] = hashlib.sha256(data).hexdigest()
    dest = ROOT / "dist"
    dest.mkdir(exist_ok=True)
    target = dest / ("AgentQQWorkbench-v" + VERSION + ".zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename in selected:
            archive.write(filename, filename.relative_to(ROOT).as_posix())
        archive.writestr("MANIFEST.json", json.dumps(manifest, indent=2))
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
    print(json.dumps({"status": "passed", "files": len(selected), "archive": target.name}))

if __name__ == "__main__":
    main()
