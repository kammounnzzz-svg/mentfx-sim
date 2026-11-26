"""Pack the simulator into one JSON file of plain source text, for schedulers that cannot clone a repository.
  python3 tools/make_bundle.py OUT.json        prints the file's SHA-256, which the scheduled task pins."""
import glob, hashlib, json, os, sys

def main(out):
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    paths = sorted(glob.glob(os.path.join(root, "mentfx_sim", "*.py")) + glob.glob(os.path.join(root, "mentfx_sim", "*.json"))) + \
        [os.path.join(root, "portfolio.json"), os.path.join(root, "own_account.json")]
    files = {os.path.relpath(p, root).replace(os.sep, "/"): open(p, encoding="utf-8").read() for p in paths}
    blob = json.dumps({"name": "mentfx_sim", "note": "PAPER TRADING ONLY. Plain source text; unpack and run with python3 -m mentfx_sim.", "files": files},
                      sort_keys=True, indent=0, ensure_ascii=True)
    with open(out, "w", encoding="ascii") as f:
        f.write(blob)
    print(hashlib.sha256(blob.encode("ascii")).hexdigest(), len(blob), "bytes,", len(files), "files")

if __name__ == "__main__":
    main(sys.argv[1])
