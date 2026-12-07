# Wrappers around the cross-platform gate. Windows without make: run the python commands directly.
.PHONY: verify verify-fresh test
verify:
	python scripts/verify_all.py --here
verify-fresh:
	python scripts/verify_all.py
test:
	python -m pytest -q
