# Doris parser toolkit
#
#   make generate   rebuild parse tables from grammar/*.g4 (Python only)
#   make test       run the Python, Go and Rust test suites
#   make fixtures   regenerate testdata/ from a Doris checkout (needs DORIS_ROOT)
#   make parity     compare against the ANTLR reference parser (needs java)
#   make examples   run the three example programs and diff the three languages

DORIS_ROOT ?= ../doris
PYTHON ?= python3

.PHONY: generate test test-py test-go test-rust test-api test-official test-official-all \
        release-check official-baseline api-corpus fixtures parity examples fmt clean \
        check-version sync-version bump-version show-version hooks-install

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
	cd python && $(PYTHON) -m pytest tests/test_api.py tests/test_query_and_rewriter.py -q
	cd go && go test -count=1 ./sql/...
	cd rust && cargo test --quiet --test sql_api --test query_and_rewriter

# Regenerate testdata/api from the Python reference implementation.
api-corpus:
	$(PYTHON) tools/api_cases.py --official 60

# The three example programs must print the same text in all three languages.
# `01_raw`, `02_high_level` and `03_rewrite` are diffed pairwise; any drift fails
# the target, which is what keeps the ports honest over time.
examples:
	@mkdir -p build/examples
	@$(PYTHON) examples/python/01_raw.py > build/examples/py1.txt
	@$(PYTHON) examples/python/02_high_level.py > build/examples/py2.txt
	@$(PYTHON) examples/python/03_rewrite.py > build/examples/py3.txt
	@cd examples/go && go run ./01_raw > ../../build/examples/go1.txt
	@cd examples/go && go run ./02_high_level > ../../build/examples/go2.txt
	@cd examples/go && go run ./03_rewrite > ../../build/examples/go3.txt
	@cd examples/rust && cargo run --quiet --bin 01_raw > ../../build/examples/rs1.txt
	@cd examples/rust && cargo run --quiet --bin 02_high_level > ../../build/examples/rs2.txt
	@cd examples/rust && cargo run --quiet --bin 03_rewrite > ../../build/examples/rs3.txt
	@for n in 1 2 3; do \
	  diff -u build/examples/py$$n.txt build/examples/go$$n.txt || { echo "example 0$$n: go drifts from python"; exit 1; }; \
	  diff -u build/examples/py$$n.txt build/examples/rs$$n.txt || { echo "example 0$$n: rust drifts from python"; exit 1; }; \
	done
	@echo "examples: python, go and rust print identical output"

# Tier 1: SQL extracted from the Doris FE parser unit tests (checked in).
test-official:
	cd python && $(PYTHON) -m pytest tests/test_official.py -q
	cd go && go test -run TestOfficialFECorpus -count=1 .
	cd rust && cargo test --quiet --test official

# Both tiers: regenerate the regression corpus from a Doris checkout into
# build/official, then compare the three runtimes.
official-baseline:
	$(PYTHON) tools/official_cases.py build --source fe --doris-root $(DORIS_ROOT)
	$(PYTHON) tools/official_cases.py baseline --source fe --doris-root $(DORIS_ROOT)
	$(PYTHON) tools/official_cases.py build --source regression --doris-root $(DORIS_ROOT) --outdir build/official
	$(PYTHON) tools/official_cases.py baseline --source regression --doris-root $(DORIS_ROOT) --outdir build/official

test-official-all: test-official
	$(PYTHON) tools/official_runner.py --source fe
	$(PYTHON) tools/official_runner.py --source regression --outdir build/official --skip-build

# Single-source version: VERSION ↔ pyproject.toml ↔ __init__.__version__ ↔ Cargo.toml.
# Optional TAG=python/vX.Y.Z (or go/v* / rust/v*) also validates the release tag.
check-version:
	$(PYTHON) tools/version.py check $(if $(TAG),--tag $(TAG),)

sync-version:
	$(PYTHON) tools/version.py sync

# Usage: make bump-version PART=patch|minor|major
bump-version:
	@test -n "$(PART)" || { echo "usage: make bump-version PART=patch|minor|major"; exit 1; }
	$(PYTHON) tools/version.py bump $(PART)

show-version:
	@$(PYTHON) tools/version.py show

# Point this clone at the shared hooks under .githooks/ (pre-commit / pre-push
# version checks). Local only — does not change other clones. See docs/release.md.
hooks-install:
	git config core.hooksPath .githooks
	@chmod +x .githooks/pre-commit .githooks/pre-push 2>/dev/null || true
	@echo "hooks installed: core.hooksPath=.githooks (pre-commit + pre-push version checks)"

# Pre-tag / pre-publish gate: version sync + Tier 1 + Tier 2 must be green.
# Tier 2 needs DORIS_ROOT (or an existing build/official regression baseline) and java.
# See docs/release.md — do not cut a go/v* / python/v* / rust/v* tag until this passes.
release-check: check-version test-official-all
	@echo "release-check OK: version + Tier 1 + Tier 2 passed; see docs/release.md before tagging"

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
