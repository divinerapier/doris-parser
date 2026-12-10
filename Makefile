# Doris parser toolkit
#
#   make generate   rebuild parse tables from grammar/*.g4 (Python only)
#   make test       run the Python, Go and Rust test suites
#   make fixtures   regenerate testdata/ from a Doris checkout (needs DORIS_ROOT)
#   make parity     compare against the ANTLR reference parser (needs java)

DORIS_ROOT ?= ../doris
PYTHON ?= python3

.PHONY: generate test test-py test-go test-rust test-api test-official test-official-all \
        official-baseline api-corpus fixtures parity fmt clean

generate:
	$(PYTHON) tools/generate.py build

test: test-py test-go test-rust

test-py:
	cd python && $(PYTHON) -m pytest tests -q
	cd tools && $(PYTHON) -m pytest tests -q

test-go:
	cd go && go test ./...

test-rust:
	cd rust && cargo test --quiet

# High-level (sqlglot-style) API conformance in all three languages.
test-api:
	cd python && $(PYTHON) -m pytest tests/test_api.py -q
	cd go && go test -count=1 ./sql/...
	cd rust && cargo test --quiet --test sql_api

# Regenerate testdata/api from the Python reference implementation.
api-corpus:
	$(PYTHON) tools/api_cases.py --official 60

# Tier 1: SQL extracted from the Doris FE parser unit tests (checked in).
test-official:
	cd python && $(PYTHON) -m pytest tests/test_official.py -q
	cd go && go test -run TestOfficialFECorpus -count=1 .
	cd rust && cargo test --quiet --test official

# Tier 2: the full regression suite (generated from a Doris checkout).
official-baseline:
	$(PYTHON) tools/official_cases.py build --source fe --doris-root $(DORIS_ROOT)
	$(PYTHON) tools/official_cases.py baseline --source fe --doris-root $(DORIS_ROOT)
	$(PYTHON) tools/official_cases.py build --source regression --doris-root $(DORIS_ROOT) --outdir build/official
	$(PYTHON) tools/official_cases.py baseline --source regression --doris-root $(DORIS_ROOT) --outdir build/official

test-official-all: test-official
	$(PYTHON) tools/official_runner.py --source fe
	$(PYTHON) tools/official_runner.py --source regression --outdir build/official --skip-build

fixtures:
	$(PYTHON) tools/gen_fixtures.py --doris-root $(DORIS_ROOT) --sample 500

parity:
	$(PYTHON) tools/parity.py --doris-root $(DORIS_ROOT) --limit 3000

fmt:
	cd go && gofmt -w .
	cd rust && cargo fmt

clean:
	rm -rf build/oracle
	cd rust && cargo clean
	rm -rf python/.pytest_cache python/**/__pycache__ 2>/dev/null || true
