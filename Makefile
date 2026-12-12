PY ?= python3
export PYTHONPATH := src

.PHONY: install test lint demo demo-report demo-resume clean

install:
	$(PY) -m pip install -e ".[dev]"

test:
	$(PY) -m unittest discover -s tests -v

lint:
	ruff check src tests scripts

# 1000-row offline demo (simulated web, no API keys, ~5 min on 2 cores)
demo:
	cd examples/demo-1000 && $(PY) -m gtinforge run config.yaml \
	 && $(PY) -m gtinforge report config.yaml --truth truth.csv \
	 && $(PY) -m gtinforge bench config.yaml --truth truth.csv

# Show checkpoint/resume: interrupt after 200 items, then continue
demo-resume:
	cd examples/demo-1000 && rm -rf out && $(PY) -m gtinforge run config.yaml --stop-after 200; \
	 $(PY) -m gtinforge status config.yaml; $(PY) -m gtinforge run config.yaml

clean:
	rm -rf examples/demo-1000/out
