BUNDLE_NAME ?= capitalcom-mcp-dev.mcpb

.PHONY: install test cov lint fmt typecheck run e2e check snapshot wiki wiki-check wiki-publish lock lock-check bundle bundle-smoke audit

install:
	pip install -e ".[dev]"

test:
	pytest -q

cov:
	pytest --cov=capital_mcp --cov-report=term-missing

lint:
	ruff check capital_mcp tests scripts

fmt:
	ruff format capital_mcp tests scripts

typecheck:
	mypy capital_mcp scripts

run:
	capitalcom-mcp run

e2e:
	CAP_MCP_E2E=1 pytest -m e2e -v

check: lint typecheck test

snapshot: ## regenerate the frozen goldens (API surface; the error-code, CLI and settings goldens only ever gain entries)
	UPDATE_SNAPSHOT=1 pytest tests/test_api_surface_snapshot.py tests/test_error_code_snapshot.py tests/test_cli_surface_snapshot.py tests/test_settings_snapshot.py -q

wiki: ## regenerate the wiki reference pages into wiki/
	python3 scripts/gen_wiki.py

wiki-check: ## fail if the committed wiki reference pages are stale
	@tmp=$$(mktemp -d); \
	python3 scripts/gen_wiki.py $$tmp >/dev/null; \
	rc=0; \
	for f in Tools-Reference Resources-Reference Prompts-Reference Configuration-Reference Error-Reference; do \
	  diff -u wiki/$$f.md $$tmp/$$f.md || rc=1; \
	done; \
	rm -rf $$tmp; \
	if [ $$rc -ne 0 ]; then echo "wiki reference is STALE — run 'make wiki' and commit"; exit 1; fi; \
	echo "wiki reference pages up to date"

wiki-publish: ## sync wiki/*.md to the LIVE GitHub wiki (publishes immediately)
	bash scripts/publish_wiki.sh

lock: ## re-resolve and rewrite uv.lock
	uv lock

lock-check: ## fail if uv.lock is out of date with pyproject.toml
	uv lock --check

bundle: ## stage the install bundle from uv.lock, validate its manifest and pack it into build/
	python3 scripts/build_bundle.py --out build/bundle
	npm ci --ignore-scripts --prefix ci/mcpb
	ci/mcpb/node_modules/.bin/mcpb validate build/bundle/manifest.json
	ci/mcpb/node_modules/.bin/mcpb pack build/bundle build/$(BUNDLE_NAME)

bundle-smoke: ## unpack build/$(BUNDLE_NAME) and start it the way a client does
	rm -rf "build/bundle dir"
	python3 -m zipfile -e build/$(BUNDLE_NAME) "build/bundle dir"
	python3 scripts/smoke_bundle.py "build/bundle dir" --tools 42

audit: ## audit the runtime tree of uv.lock (blocks), then report advisories in the development tools (warnings)
	uv run --locked --group release python3 scripts/audit_lock.py
	uv run --locked --group release python3 scripts/audit_lock.py --report-all
