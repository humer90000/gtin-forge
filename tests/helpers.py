import sys
import tempfile
from pathlib import Path

import yaml

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gtinforge import sim


def demo_config(tmp: Path, **over) -> Path:
    cfg = {
        "input": {"path": "catalog.csv"},
        "output": {"dir": "out", "image_sizes": [400, 120]},
        "run": {"workers": 4, "transport": "simulated", "ocr": "auto", "retry_base_delay": 0.01, "retry_max_delay": 0.05},
        "budget": {"total_credits": 0},
        "cascade": [{"provider": "simulated", "tiers": ["barcode", "barcode_brand", "title_qty"]}],
        "providers": {"simulated": {"cost_per_call": 1, "options": {"world": "world.jsonl", "fail_rate": 0.05}}},
        "domains": {"whitelist": ["freshmart.example", "grocer-online.example", "brandhub.example"],
                    "blacklist": ["stockphotos.example", "imgfarm.example"]},
        "judge": {"kind": "none"},
        "language": {"packs": ["default", "de", "pl"]},
    }
    for k, v in over.items():
        section, _, key = k.partition("__")
        if key:
            cfg.setdefault(section, {})[key] = v
        else:
            cfg[section] = v
    p = tmp / "config.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return p


def make_workspace(rows: int = 60, seed: int = 5, **over) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="gtinforge-test-"))
    sim.generate(tmp, rows=rows, seed=seed)
    return demo_config(tmp, **over)
