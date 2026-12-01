#!/bin/sh
#   sh run_all.sh        (runs/ and figures/: gl_set.py)
set -e
cd "$(dirname "$0")"
for st in s1_const i1_const i1_long; do
    python3 run_plan.py $st && python3 analyse_plan.py $st
done
# LR scheduling for sysId, intCan
python3 run_plan.py s1_sched --fast 6 --slow 2 --switch 250,500,1000 && python3 analyse_plan.py s1_sched
python3 run_plan.py i1_sched --fast 5 --slow 3 --switch 500,1000,1500 && python3 analyse_plan.py i1_sched
for st in s2 s3 i3 i2; do
    python3 run_plan.py $st && python3 analyse_plan.py $st
done
echo "all stages done"
python3 make_figures.py
