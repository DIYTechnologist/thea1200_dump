.DEFAULT_GOAL := help
.NOTPARALLEL:
export PYTHONDONTWRITEBYTECODE := 1

PYTHON ?= .venv/bin/python
RUN ?= runs/default
OUT ?= image
PORT ?= /dev/ttyUSB0
ENDING ?= cr
PACE_MS ?= 10
SUDO ?= sudo

# Paths to scripts and the interpreter must survive changing to the run directory.
root := $(CURDIR)
py := "$(abspath $(PYTHON))" -B
uart := --port "$(PORT)" --ending "$(ENDING)" --pace-ms "$(PACE_MS)"
dump_modes := probe first resume stop extend-prefix stop-prefix
diagnostics := diagnostic tail edge narrow
host_modes := protect extract protect-prefix extract-prefix
offline_modes := verify verify-prefix
rebuild_modes := rebuild rebuild-prefix

.PHONY: help setup test disks $(dump_modes) $(diagnostics) $(host_modes) $(offline_modes) $(rebuild_modes)
help:
	@printf '%s\n' \
	  'THEA1200 logical backup. Run each step separately. See README.md.' \
	  '  setup         create .venv and install PySerial' \
	  '  test          run offline tests with a synthetic image' \
	  '  diagnostic    check version twice over UART' \
	  '  probe         record one removable USB drive and test a read' \
	  '  first         DESTRUCTIVE: confirm and copy only the first 8 MiB' \
	  '  resume        confirm, revalidate and copy remaining chunks' \
	  '  stop          stop USB after a full dump' \
	  '  disks         list Linux disks and mount points' \
	  '  protect       set verified USB device read-only (DISK=...)' \
	  '  extract       verify, extract and hash (DISK=...)' \
	  '  verify        check local image, splits, SHA256 and filesystem' \
	  '  rebuild, rebuild-prefix  re-extract from IMAGE=... into a fresh OUT=...' \
	  '  tail, edge, narrow START=... END=...    read-only NAND diagnostics' \
	  '  extend-prefix DESTRUCTIVE: append verified 2.75 MiB recovery range' \
	  '  stop-prefix, protect-prefix, extract-prefix, verify-prefix  partial backup' \
	  'Defaults: RUN=$(RUN) OUT=$(OUT) PORT=$(PORT) ENDING=$(ENDING) PACE_MS=$(PACE_MS)'

setup:
	python3 -m venv .venv
	.venv/bin/python -m pip install -r requirements.txt

test:
	$(py) -m unittest -v

disks:
	lsblk -b -o PATH,VENDOR,MODEL,SERIAL,TRAN,RM,SIZE,LOG-SEC,RO,TYPE,MOUNTPOINTS

$(diagnostics) $(dump_modes): | run-dir
.PHONY: run-dir
run-dir:
	@mkdir -p -- "$(RUN)"

diagnostic:
	cd "$(RUN)" && $(py) "$(root)/diagnostic.py" $(uart)

$(dump_modes):
	cd "$(RUN)" && $(py) "$(root)/thea1200_dump.py" $@ $(uart)

tail edge:
	cd "$(RUN)" && $(py) "$(root)/check_tail.py" $(uart) $(if $(filter edge,$@),--edge)

narrow:
	@test -n "$(START)" && test -n "$(END)" || { echo 'Set START and END in hexadecimal'; exit 2; }
	cd "$(RUN)" && $(py) "$(root)/check_tail.py" $(uart) --narrow "$(START)" "$(END)"

$(host_modes):
	@case "$(DISK)" in /dev/?*) ;; *) echo 'Specify DISK=/dev/... for the whole USB disk'; exit 2;; esac
	cd "$(RUN)" && $(SUDO) $(py) "$(root)/extract.py" $(if $(findstring prefix,$@),--prefix) \
	  $(if $(findstring protect,$@),--protect) --output "$(OUT)" "$(DISK)"

$(offline_modes):
	cd "$(RUN)" && $(py) "$(root)/extract.py" --verify $(if $(findstring prefix,$@),--prefix) --output "$(OUT)"

$(rebuild_modes):
	@test -n "$(IMAGE)" || { echo 'Set IMAGE to a saved .bin file'; exit 2; }
	cd "$(RUN)" && $(py) "$(root)/extract.py" --from-image "$(abspath $(IMAGE))" $(if $(findstring prefix,$@),--prefix) --output "$(OUT)"
