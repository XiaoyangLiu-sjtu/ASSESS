import argparse
from pathlib import Path
from src.hover import ExtractorPool
from src.evaluator import *
import transted
import utils


# Lean configuration
NUM_SERVERS = 10
HOME_DIR = os.path.expanduser("~")
LEAN_PATH = f"{HOME_DIR}/.elan/bin/lean"
LEAN_WORKSPACE = f"{HOME_DIR}/dv_mathlib/4_9_0_rc1"


def test_benchmark_codes(args):
    benchmark = args.benchmark
    benchmark_file = f"benchmark/{benchmark}.json"
    benchmark_len = len(utils.read_json(benchmark_file))

    standard_runners = {
        "identity_match": {"name": "Identity Match", "task": lambda: IdentityMatch(benchmark).identity_match()},
        "typecheck": {"name": "Typecheck", "task": lambda: Typecheck(benchmark).typecheck()},
        "bleu": {"name": "BLEU", "task": lambda: BLEU(benchmark).bleu()},
        "majority_voting": {"name": "Majority Voting", "task": lambda: MajorityVoting(benchmark).majority_voting()},
        "definitional_equality": {"name": "Definitional Equality", "task": lambda: DefinitionalEquality(benchmark).definitional_equality()},
        "beq": {"name": "BEq", "task": lambda: BEq(benchmark).beq()}
    }
    for key, runner in standard_runners.items():
        if getattr(args, key):
            utils.run_and_time(name=runner["name"], num_queries=benchmark_len, task_function=runner["task"])

    if getattr(args, "ted_similarity"):
        def ted_similarity_task():
            with ExtractorPool(num_workers=NUM_SERVERS, lean_bin=LEAN_PATH, mathlib_path=LEAN_WORKSPACE) as pool:
                utils.ted_benchmark_codes(pool, benchmark)
        utils.run_and_time(name="TED Similarity", num_queries=benchmark_len, task_function=ted_similarity_task)
        
    if getattr(args, "transted_similarity"):
        def transted_similarity_task():
            log_file = Path(f"experiment/{benchmark}/transted_similarity/record.log")
            log = utils.create_log(log_file)
            transted.log = log
            transted.benchmark = benchmark            
            transted.main(benchmark, args.search_tree_size)
        utils.run_and_time(name="TransTED Similarity", num_queries=benchmark_len, task_function=transted_similarity_task)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", type=str, default="EPLA-miniF2F", help="the benchmark to be evaluated, i.e. EPLA-miniF2F or EPLA-ProofNet")
    parser.add_argument("--search_tree_size", type=int, default=32, help="the max size of the search tree")
    parser.add_argument("--identity_match", action="store_true")
    parser.add_argument("--typecheck", action="store_true")
    parser.add_argument("--bleu", action="store_true")
    parser.add_argument("--majority_voting", action="store_true")
    parser.add_argument("--definitional_equality", action="store_true")
    parser.add_argument("--beq", action="store_true")
    parser.add_argument("--ted_similarity", action="store_true")
    parser.add_argument("--transted_similarity", action="store_true")    

    args = parser.parse_args()
    test_benchmark_codes(args)
    