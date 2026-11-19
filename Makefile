install:
	pip install -e ".[test]"
run:
	PYTHONPATH=src python -m agency_os
test:
	PYTHONPATH=src pytest
