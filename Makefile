# UniFile — developer convenience targets.
# `make help` lists everything. Cross-platform via `python -m` where possible.

PY ?= python

.PHONY: help install dev deps-check test cov lint typecheck docs audit format translations lock build build-smoke portable sdk release-audit release-contract complexity benchmark-search clean run

help:
	@echo "UniFile developer targets:"
	@echo "  install     Install package + core deps (editable)"
	@echo "  dev         Install with runtime + dev extras"
	@echo "  deps-check  Validate dependency manifest alignment"
	@echo "  test        Validate dependency manifests and run pytest"
	@echo "  cov         Run the 60% core-module coverage gate"
	@echo "  lint        Run ruff"
	@echo "  typecheck   Run strict mypy for public SDK/core engine contracts"
	@echo "  docs        Build the SDK API and tutorial docs"
	@echo "  translations Extract the English Qt catalog, compile locale catalogs, and validate safety labels"
	@echo "  audit       Run pip-audit against the local environment"
	@echo "  release-audit  Audit current ZIP/MSI/SDK artifacts with SBOM, licenses, vulnerabilities, and hashes"
	@echo "  release-contract Validate version surfaces and the documented CLI/API scan contract"
	@echo "  complexity    Enforce bounded main-window, worker, and controller module budgets"
	@echo "  benchmark-search  Measure bounded Tag Library search and cancellation on a disposable fixture"
	@echo "  format      Auto-fix ruff issues"
	@echo "  lock        Refresh requirements-windows.lock, the exact packages of the packaged app"
	@echo "  build       Clean, then build and smoke-test the app in a fresh environment made from the lock file"
	@echo "  build-smoke Smoke-test dist/UniFile/UniFile.exe and write SHA-256 sidecar"
	@echo "  portable    Build the self-contained portable ZIP from dist/UniFile, with its SHA-256 file"
	@echo "  sdk         Build the PyQt-free unifile-sdk wheel"
	@echo "  run         Launch the GUI"
	@echo "  clean       Remove build artefacts and caches"

install:
	$(PY) -m pip install -e .

dev:
	$(PY) -m pip install -e ".[full,media,ocr,dev]"

deps-check:
	$(PY) tools/check_dependency_manifests.py

test: deps-check
	$(PY) tools/run_tests.py

cov:
	$(PY) -m pytest --cov=unifile.classifier --cov=unifile.engine --cov=unifile.learning --cov=unifile.tagging.library --cov-fail-under=60 --cov-report=term-missing --cov-report=html --cov-report=json:build/core-coverage.json
	$(PY) tools/check_core_coverage.py build/core-coverage.json

lint:
	$(PY) -m ruff check unifile tests

typecheck:
	$(PY) -m mypy --strict

docs:
	$(PY) -m sphinx -W --keep-going docs build/docs

translations:
	$(PY) tools/i18n_catalog.py all

audit:
	$(PY) -m pip_audit --local

format:
	$(PY) -m ruff check --fix unifile tests

lock:
	uv pip compile pyproject.toml --extra full --extra onnx --extra build --python-version 3.12 --python-platform windows --generate-hashes --upgrade --custom-compile-command "make lock" -o requirements-windows.lock

build: clean
	$(PY) tools/build_app.py

build-smoke:
	$(PY) tools/smoke_pyinstaller_build.py

portable:
	$(PY) tools/build_portable_zip.py

sdk:
	$(PY) tools/build_sdk.py

release-audit:
	$(PY) tools/release_audit.py

release-contract:
	$(PY) tools/release_contract.py

complexity:
	$(PY) tools/complexity_contract.py

benchmark-search:
	$(PY) tools/benchmark_search.py

run:
	$(PY) run.py

clean:
	@$(PY) -c "import shutil, glob, os; [shutil.rmtree(p, ignore_errors=True) for p in ('build','dist','.pytest_cache','.ruff_cache','htmlcov')]; [shutil.rmtree(p, ignore_errors=True) for p in glob.glob('**/__pycache__', recursive=True)]; [os.remove(p) for p in glob.glob('**/*.pyc', recursive=True) if os.path.isfile(p)]"
