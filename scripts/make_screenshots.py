#!/usr/bin/env python3
# render docs screenshots from a finished demo run (needs Chrome/Chromium on PATH)
import html
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = next((c for c in ("google-chrome", "chromium", "chromium-browser", "chrome") if shutil.which(c)), None)

TERM = """<!doctype html><meta charset=utf-8><style>
body{{margin:0;background:#0b1220;font:14px/1.45 'DejaVu Sans Mono','JetBrains Mono',Consolas,monospace}}
.win{{margin:18px;border-radius:12px;background:#0f1a2f;border:1px solid #22304d;overflow:hidden}}
.bar{{background:#16233d;padding:9px 14px;color:#94a3b8;font-size:12.5px;display:flex;gap:8px;align-items:center}}
.dot{{width:11px;height:11px;border-radius:50%}}pre{{margin:0;padding:16px 18px;color:#d6e2f5;white-space:pre-wrap;word-break:break-word}}
.p{{color:#60a5fa}}.g{{color:#4ade80}}.y{{color:#fbbf24}}.r{{color:#f87171}}
</style><div class=win><div class=bar><i class=dot style=background:#ef4444></i><i class=dot style=background:#f59e0b></i><i class=dot style=background:#22c55e></i><span>{title}</span></div><pre>{body}</pre></div>"""


def shoot(src: Path, png: Path, w: int, h: int) -> None:
    if not CHROME:
        sys.exit("Chrome/Chromium not found")
    subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                    f"--screenshot={png}", f"--window-size={w},{h}", src.resolve().as_uri()],
                   check=True, capture_output=True, timeout=120)


def colorize(text: str) -> str:
    out = []
    for line in html.escape(text).splitlines():
        if line.startswith("$ "):
            line = f'<span class=p>{line}</span>'
        elif "matched=" in line or "precision" in line:
            line = f'<span class=g>{line}</span>'
        elif "Interrupted" in line or "stop requested" in line or "Budget" in line:
            line = f'<span class=y>{line}</span>'
        out.append(line)
    return "\n".join(out)


def term(title: str, text: str, png: Path, w: int = 1180) -> None:
    lines = text.count("\n") + 1
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.html"
        f.write_text(TERM.format(title=html.escape(title), body=colorize(text)), encoding="utf-8")
        shoot(f, png, w, 80 + 21 * lines)


def main() -> None:
    work, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    rep = work / "out" / "report.html"
    if rep.exists():
        shoot(rep, out / "report-top.png", 1280, 1180)
        shoot(rep, out / "report-full.png", 1280, 3300)
    rev = work / "out" / "review.html"
    if rev.exists():
        shoot(rev, out / "review-ui.png", 1180, 820)
    for name, title in (("terminal-run.txt", "gtinforge run config.yaml"), ("terminal-bench.txt", "gtinforge bench config.yaml --truth truth.csv"),
                        ("terminal-resume.txt", "kill / resume - no paid request is repeated"), ("terminal-dryrun.txt", "gtinforge run config.yaml --dry-run"),
                        ("terminal-pictures.txt", "gtinforge scan + input stats"), ("terminal-tests.txt", "python -m unittest discover -s tests")):
        f = work / name
        if f.exists():
            term(title, f.read_text(encoding="utf-8"), out / name.replace(".txt", ".png"))
    print("screenshots written to", out)


if __name__ == "__main__":
    main()
