EXPS := hole probe spacecraft

.DEFAULT_GOAL := help

.PHONY: help compare_all

help:
	python3.11 scripts/benchmark.py --help

compare_all: $(addprefix compare_,$(EXPS))

compare_%:
	python3 scripts/compare_gprof.py \
	  --dir results/exp_$* \
	  --out gprof_compare_$*.png \
	  --top 10
