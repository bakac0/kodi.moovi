PYTHON ?= python3

.PHONY: build test

build:
	$(PYTHON) -B build_kodi_addon.py

test:
	$(PYTHON) -B -m unittest discover -s tests -v
