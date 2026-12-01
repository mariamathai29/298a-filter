import os

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS = list(range(1, 51))
RUNS = os.environ.get("EVALS_RUNS", os.path.join(HERE, "runs"))
FIGS = os.path.join(HERE, "figures")


def seeds(n):
    return SEEDS[:n]
