# Writing a provider plugin

A provider builds one HTTP request and parses the response into candidates. Caching, retries, rate limiting,
cost accounting and the whole evaluation stack are inherited.

```python
# my_pkg/brave.py
import json, urllib.parse
from gtinforge.providers.base import Provider, build_query
from gtinforge.fetch import Request
from gtinforge.models import Candidate
from gtinforge.textnorm import domain_of

class BraveImages(Provider):
    name = "brave"

    def request(self, item, tier):
        q = build_query(item, tier)
        qs = urllib.parse.urlencode({"q": q, "count": self.cfg.num})
        return Request(f"https://api.search.brave.com/res/v1/images/search?{qs}",
                       headers={"X-Subscription-Token": self.api_key(), "Accept": "application/json"})

    def parse(self, item, tier, resp):
        return [Candidate(url=r["properties"]["url"], page_url=r.get("url", ""), domain=domain_of(r.get("url", "")),
                          title=r.get("title", ""), width=r["properties"].get("width", 0), height=r["properties"].get("height", 0))
                for r in resp.json().get("results", [])]
```

Use it from YAML by import path (no packaging needed) or register an entry point in group `gtinforge.providers`:

```yaml
cascade:
  - provider: "my_pkg.brave:BraveImages"
providers:
  "my_pkg.brave:BraveImages": {api_key_env: BRAVE_API_KEY, cost_per_call: 1}
```

Rules of thumb: never read keys from anywhere except `self.api_key()` (environment); keep `request()` free of side effects;
return `Candidate.gtin_record=True` only if the source looked the product up by exact GTIN.

# Adding a language

Create `lang/<code>.yaml` (or any path ending in `.yaml`) with `multipack_words`, `stopwords`, `extra_units`
and enable it with `language.packs: [default, <code>]`. Examples: `src/gtinforge/lang/de.yaml`, `pl.yaml`.
