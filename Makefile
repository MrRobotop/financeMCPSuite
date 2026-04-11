.PHONY: install test lint fmt serve-strategy serve-pnl serve-risk clean

install:
	pip install -e ".[dev]"

test:
	pytest tests/ -v

test-fast:
	pytest tests/ -q

lint:
	ruff check .

fmt:
	ruff format .

fmt-check:
	ruff format --check .

serve-strategy:
	python -m mcp_servers.strategy_metadata.server

serve-pnl:
	python -m mcp_servers.pnl_history.server

serve-risk:
	python -m mcp_servers.risk_attribution.server

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -name "*.pyc" -delete
	rm -f finance_data.db
