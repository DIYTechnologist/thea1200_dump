# ===========================================================================
#  decryptupdate/Makefile  —  THEA1200 .rup firmware decryptor
# ===========================================================================
#
#  Targets
#    make key       extract key.sexp from a NAND dump (NAND=...) or an
#                   updater binary (BIN=...).  Writes ./key.sexp
#    make verify    decrypt + check both oracles (version + signature);
#                   needs key.sexp and a .rup in this dir
#    make extract   decrypt AND write the 7 payload files into $(OUT)/
#    make all       key + extract  (the full pipeline)
#    make test      compare v1.0.3 against the unmounted NAND backup
#    make clean     remove generated files (key.sexp, $(OUT)/, *.sexp)
#    make help      this text
#
#  Variables (override on the command line or in the environment)
#    NAND   NAND dump / rootfs image to scan for the key
#           (default: ../rootfs-filesystem.img, else any *.img here)
#    BIN    updater binary to pull the key from (manhattan/skyline/hudson);
#           takes precedence over NAND for `make key`
#    RUP    the .rup to decrypt (default: the first *.rup in this dir)
#    KEY    key file (default: key.sexp)
#    OUT    output directory for `extract` (default: out)
#    PY     python interpreter (default: python3)
#
#  Examples
#    make key NAND=/path/to/nanddump.bin        # key from a raw NAND dump
#    make key BIN=/path/to/manhattan            # key from an updater binary
#    make verify                                # just check it decrypts
#    make extract                               # decrypt + write files to out/
#    make all NAND=nanddump.bin RUP=fw.rup      # full pipeline
#    make extract OUT=/tmp/rup-out RUP=fw.rup
# ===========================================================================

PY      ?= python3
NAND    ?= $(firstword $(wildcard ../rootfs-filesystem.img ../nanddump.bin nanddump.bin *.img))
BIN     ?=
RUP     ?= $(firstword $(wildcard *.rup))
KEY     ?= key.sexp
OUT     ?= out

RUPFLAGS =
ifdef BIN
  KEYARG = $(BIN)
else
  KEYARG = $(KEY)
endif

.PHONY: help key verify extract all clean test

help:
	@sed -n '2,31p' Makefile | sed 's/^# \{0,1\}//'

# ---- key extraction -------------------------------------------------------
key:
	@if [ -n "$(BIN)" ]; then \
		echo "[*] key from binary: $(BIN)"; \
		$(PY) extractkey.py "$(BIN)" "$(KEY)"; \
	elif [ -n "$(NAND)" ] && [ -f "$(NAND)" ]; then \
		echo "[*] scanning NAND dump: $(NAND)"; \
		$(PY) extractkey.py --scan "$(NAND)" "$(KEY)"; \
	else \
		echo "error: no key source." >&2; \
		echo "  set NAND=<nanddump|rootfs image>  or  BIN=<updater binary>" >&2; \
		echo "  (NAND default: $(or $(NAND),<none found>))" >&2; \
		exit 1; \
	fi
	@echo "[+] wrote $(KEY)"

# ---- decrypt + verify -----------------------------------------------------
verify: $(KEY)
	@if [ -z "$(RUP)" ] || [ ! -f "$(RUP)" ]; then \
		echo "error: no .rup found." >&2; \
		echo "  put a .rup in this dir, or set RUP=/path/to/file.rup" >&2; \
		exit 1; \
	fi
	@$(PY) dumprup.py "$(RUP)" "$(KEYARG)" . --verify-only

# ---- decrypt + extract files ---------------------------------------------
extract: $(KEY)
	@if [ -z "$(RUP)" ] || [ ! -f "$(RUP)" ]; then \
		echo "error: no .rup found." >&2; \
		echo "  put a .rup in this dir, or set RUP=/path/to/file.rup" >&2; \
		exit 1; \
	fi
	@$(PY) dumprup.py "$(RUP)" "$(KEYARG)" "$(OUT)"

# ---- full pipeline --------------------------------------------------------
all: key extract

# ---- auto-extract the key if missing (for verify/extract) -----------------
$(KEY):
	@if [ -n "$(BIN)" ]; then \
		echo "[*] $(KEY) missing -> extracting from $(BIN)"; \
		$(PY) extractkey.py "$(BIN)" "$(KEY)"; \
	elif [ -n "$(NAND)" ] && [ -f "$(NAND)" ]; then \
		echo "[*] $(KEY) missing -> scanning $(NAND)"; \
		$(PY) extractkey.py --scan "$(NAND)" "$(KEY)"; \
	else \
		echo "error: $(KEY) missing and no key source (NAND/BIN)." >&2; \
		exit 1; \
	fi

test:
	@$(PY) -B test_decryptupdate.py -v

clean:
	rm -rf "$(OUT)" "$(KEY)" *.sexp
	@echo "[+] clean"
