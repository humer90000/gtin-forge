# typed configuration. Secrets are only ever read from environment variables
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, get_type_hints

import yaml


class ConfigError(ValueError):
    pass


@dataclass
class InputCfg:
    path: str = "catalog.csv"
    delimiter: str = ""            # empty = sniff
    encoding: str = "utf-8-sig"
    image_dir: str = ""            # where barcode pictures live; empty = next to the input file
    on_conflict: str = "text"      # text and picture decode to different codes: text | picture
    columns: Dict[str, str] = field(default_factory=lambda: {
        "barcode": "barcode", "title": "title", "brand": "brand",
        "quantity": "quantity", "price": "price", "store": "store", "barcode_image": "barcode_image"})


@dataclass
class OutputCfg:
    dir: str = "out"
    image_sizes: List[int] = field(default_factory=lambda: [1000, 400, 120])
    webp_quality: int = 82
    base_url: str = ""             # CDN prefix used by exports


@dataclass
class RunCfg:
    workers: int = 8
    min_workers: int = 2
    max_attempts: int = 3
    skip_restricted: bool = True   # in-store / variable-measure codes are not searchable
    max_candidates_eval: int = 4
    fetch_pages: bool = True       # read JSON-LD / text of candidate pages for the GTIN
    respect_robots: bool = True
    ocr: str = "auto"              # auto | off | always
    user_agent: str = "gtin-forge/0.1 (+https://github.com/humer90000/gtin-forge)"
    http_timeout: float = 20.0
    max_image_bytes: int = 8_000_000
    max_page_bytes: int = 600_000
    retry_base_delay: float = 0.5
    retry_max_delay: float = 20.0
    host_rate_per_sec: float = 8.0
    transport: str = "real"        # real | simulated (offline demo world)
    allow_private: bool = False    # set true to reach a SearXNG on localhost / LAN


@dataclass
class BudgetCfg:
    total_credits: float = 0.0     # 0 = unlimited
    per_provider: Dict[str, float] = field(default_factory=dict)


@dataclass
class CascadeStep:
    provider: str = ""
    tiers: List[str] = field(default_factory=lambda: ["barcode"])


@dataclass
class ProviderCfg:
    api_key_env: str = ""
    base_url: str = ""
    gl: str = "us"
    hl: str = "en"
    num: int = 10
    cost_per_call: float = 1.0
    rate_per_sec: float = 10.0
    options: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ScoringCfg:
    accept: float = 0.90
    reject: float = 0.40
    min_side_px: int = 400         # longest side of the picture must reach this
    min_short_px: int = 100        # shortest side (narrow bottles are fine, slivers are not)
    min_sharpness: float = 25.0
    min_packshot: float = -0.6     # veto busy lifestyle photos (-1..1 scale); set -1 to disable
    bias: float = -4.0
    weights: Dict[str, float] = field(default_factory=dict)


@dataclass
class DomainsCfg:
    whitelist: List[str] = field(default_factory=list)
    blacklist: List[str] = field(default_factory=list)
    file: str = ""
    watermark_words: List[str] = field(default_factory=lambda: [
        "shutterstock", "alamy", "dreamstime", "istock", "depositphotos", "123rf",
        "stockphoto", "stock photo", "getty", "watermark"])


@dataclass
class JudgeCfg:
    kind: str = "none"             # none | remote | simulated
    endpoint: str = ""             # messages-style HTTP endpoint for kind: remote
    model: str = ""
    api_key_env: str = "JUDGE_API_KEY"
    headers: Dict[str, str] = field(default_factory=dict)   # extra headers (api version etc)
    max_judge_share: float = 0.05  # hard cap on the fraction of items that may reach the judge
    image_px: int = 512
    cost_per_call: float = 1.0
    options: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LanguageCfg:
    packs: List[str] = field(default_factory=lambda: ["default"])


@dataclass
class Config:
    input: InputCfg = field(default_factory=InputCfg)
    output: OutputCfg = field(default_factory=OutputCfg)
    run: RunCfg = field(default_factory=RunCfg)
    budget: BudgetCfg = field(default_factory=BudgetCfg)
    cascade: List[CascadeStep] = field(default_factory=lambda: [CascadeStep("openfoodfacts")])
    providers: Dict[str, ProviderCfg] = field(default_factory=dict)
    scoring: ScoringCfg = field(default_factory=ScoringCfg)
    domains: DomainsCfg = field(default_factory=DomainsCfg)
    judge: JudgeCfg = field(default_factory=JudgeCfg)
    language: LanguageCfg = field(default_factory=LanguageCfg)
    base_dir: str = "."

    # helpers
    def resolve(self, p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else Path(self.base_dir) / path

    def provider(self, name: str) -> ProviderCfg:
        return self.providers.get(name, ProviderCfg())

    def secret(self, env_name: str) -> str:
        return os.environ.get(env_name, "") if env_name else ""

    def as_dict(self) -> dict:
        # config as a plain dict, safe to log/store (never contains secrets by construction)
        return dataclasses.asdict(self)


def _build(cls, data: Any, path: str):
    if data is None:
        return cls()
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping, got {type(data).__name__}")
    hints = get_type_hints(cls)
    known = {f.name for f in dataclasses.fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"{path}: unknown key(s) {sorted(unknown)}; allowed: {sorted(known)}")
    kwargs = {}
    for k, v in data.items():
        kwargs[k] = _conv(hints[k], v, f"{path}.{k}")
    return cls(**kwargs)


def _conv(tp, v, path):
    origin = getattr(tp, "__origin__", None)
    if dataclasses.is_dataclass(tp):
        return _build(tp, v, path)
    if origin in (list, List):
        (inner,) = tp.__args__
        if not isinstance(v, list):
            raise ConfigError(f"{path}: expected a list")
        return [_conv(inner, x, f"{path}[{i}]") for i, x in enumerate(v)]
    if origin in (dict, Dict):
        k_t, v_t = tp.__args__
        if not isinstance(v, dict):
            raise ConfigError(f"{path}: expected a mapping")
        return {k: _conv(v_t, x, f"{path}.{k}") for k, x in v.items()}
    if tp is float and isinstance(v, int):
        return float(v)
    if tp in (int, float, str, bool) and not isinstance(v, tp):
        raise ConfigError(f"{path}: expected {tp.__name__}, got {type(v).__name__} ({v!r})")
    return v


def load(path: str | Path) -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config not found: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    cfg = _build(Config, raw, "config")
    cfg.base_dir = str(p.resolve().parent)
    if cfg.domains.file:
        extra = yaml.safe_load(cfg.resolve(cfg.domains.file).read_text(encoding="utf-8")) or {}
        cfg.domains.whitelist += [d.lower() for d in extra.get("whitelist", [])]
        cfg.domains.blacklist += [d.lower() for d in extra.get("blacklist", [])]
    cfg.domains.whitelist = [d.lower() for d in cfg.domains.whitelist]
    cfg.domains.blacklist = [d.lower() for d in cfg.domains.blacklist]
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    if not cfg.cascade:
        raise ConfigError("cascade: at least one provider step is required")
    for i, step in enumerate(cfg.cascade):
        if not step.provider:
            raise ConfigError(f"cascade[{i}].provider is required")
        bad = set(step.tiers) - {"barcode", "barcode_brand", "title_qty"}
        if bad:
            raise ConfigError(f"cascade[{i}].tiers: unknown tier(s) {sorted(bad)}")
    if not 0 < cfg.scoring.reject < cfg.scoring.accept <= 1:
        raise ConfigError("scoring: need 0 < reject < accept <= 1")
    if cfg.run.ocr not in ("auto", "off", "always"):
        raise ConfigError("run.ocr must be auto|off|always")
    if cfg.judge.kind not in ("none", "remote", "simulated"):
        raise ConfigError("judge.kind must be none|remote|simulated")
    if not 0 <= cfg.judge.max_judge_share <= 1:
        raise ConfigError("judge.max_judge_share must be within 0..1")
    for name, pc in cfg.providers.items():
        if "key" in name.lower() or any(
                isinstance(v, str) and v.startswith(("sk-", "AIza")) for v in dataclasses.asdict(pc).values()):
            raise ConfigError(f"providers.{name}: looks like a hard-coded secret; use api_key_env instead")
