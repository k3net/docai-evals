import argparse, pathlib
ap = argparse.ArgumentParser(); ap.add_argument("--seed", type=int); ap.add_argument("--out"); a = ap.parse_args()
d = pathlib.Path(a.out); (d / "input").mkdir(parents=True); (d / "key").mkdir()
(d / "input" / "hello.txt").write_text(f"hello seed {a.seed}\n"); (d / "key" / "secret.txt").write_text("key")
