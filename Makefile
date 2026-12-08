# =============================================================================
# QUIRE-R1 Core — Makefile (Lightweight Native Runtime & Verification)
# =============================================================================

PYTHON ?= python3
LOCAL_BIN ?= $(HOME)/.local/bin
PREFIX_DIR := $(shell pwd)

.PHONY: help install uninstall test demo benchmark repl

help:
	@echo "QUIRE-R1 Core Targets:"
	@echo "  make install    Install quire-r1 CLI (~/.local/bin) & Python package"
	@echo "  make uninstall  Remove ~/.local/bin/quire-r1 and user-site .pth"
	@echo "  make demo       Run both example workloads with REV_STEP rewind check"
	@echo "  make benchmark  Run Float32 / Float64 vs 512-bit Quire benchmark"
	@echo "  make repl       Launch interactive QUIRE-R1 hardware shell"
	@echo "  make test       Run lightweight unit, rewind, and parity checks"

install:
	chmod +x install.sh
	./install.sh

uninstall:
	rm -f "$(LOCAL_BIN)/quire-r1"
	@if [ -n "$$PREFIX" ] && [ -f "$$PREFIX/bin/quire-r1" ]; then rm -f "$$PREFIX/bin/quire-r1"; fi
	@$(PYTHON) -c "import pathlib, site; p = pathlib.Path(site.getusersitepackages()) / 'quire_r1.pth'; p.unlink(missing_ok=True); print('Removed', p)"

demo:
	PYTHONPATH=. $(PYTHON) -m quire_r1 run examples/catastrophic_cancellation.qasm --rewind
	@echo ""
	PYTHONPATH=. $(PYTHON) -m quire_r1 run examples/rk4_harmonic.qasm --rewind

benchmark:
	PYTHONPATH=. $(PYTHON) -m quire_r1 benchmark

repl:
	PYTHONPATH=. $(PYTHON) -m quire_r1 repl

test:
	PYTHONPATH=. $(PYTHON) -m quire_r1 run examples/catastrophic_cancellation.qasm --rewind
	PYTHONPATH=. $(PYTHON) -m quire_r1 run examples/rk4_harmonic.qasm --rewind
	PYTHONPATH=. $(PYTHON) -m quire_r1 exec "LOAD_P R1, 4.0 && LOAD_P R2, 3.0 && EXT_OP R9, R1, R2, EXT_KINETIC_E" --rewind
	PYTHONPATH=. $(PYTHON) -c "from quire_r1 import QuireCoProcessor; c = QuireCoProcessor(); c.load_file('examples/catastrophic_cancellation.qasm'); c.run(); assert c.regs[6] == 0x00000000 and c.regs[7] == 0x40000000 and c.regs[8] == 0x00002BCE; c2 = QuireCoProcessor(); c2.load_file('examples/rk4_harmonic.qasm'); c2.run(); assert abs(c2.get_reg_float(10) - 1.0) < 1e-3; print('[PASS] All QUIRE-R1 runtime assertions passed!')"
