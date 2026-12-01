# Gate-level captures on the synthesized chip (cocotb).
#
#   make JOBS=<jobs.json> OUT_DIR=<dir>            run the jobs, no waveform
#   make JOBS=<jobs.json> OUT_DIR=<dir> DUMP=yes   ... and write tb.fst
#   (run_plan.py runs several at once, each with its own SIM_BUILD and
#   COCOTB_RESULTS_FILE)

SIM ?= icarus
TOPLEVEL_LANG ?= verilog
PDK_ROOT ?= $(PWD)/pdk
SIM_BUILD ?= sim_build/gl$(if $(filter yes,$(DUMP)),_dump,)

COMPILE_ARGS += -DGL_TEST -DFUNCTIONAL -DUSE_POWER_PINS -DSIM -DUNIT_DELAY=\#1
ifneq ($(DUMP),yes)
COMPILE_ARGS += -DNO_DUMP
endif
VERILOG_SOURCES += $(PDK_ROOT)/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog/primitives.v
VERILOG_SOURCES += $(PDK_ROOT)/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog/gf180mcu_fd_sc_mcu7t5v0.v
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v
VERILOG_SOURCES += $(abspath $(PWD)/../test/tb.v)
TOPLEVEL = tb

COCOTB_TEST_MODULES = capture_gl
COCOTB_RESULTS_FILE ?= $(OUT_DIR)/results.xml
export PYTHONPATH := $(PWD):$(abspath $(PWD)/../test):$(PYTHONPATH)
export JOBS
export OUT_DIR

include $(shell cocotb-config --makefiles)/Makefile.sim
