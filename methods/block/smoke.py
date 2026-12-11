"""Tiny artificial instance; writes in a temporary directory, never in the corpus."""

import csv
import itertools
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
import block
from validator import evaluate, load_instance, load_solution


def write(path, fields, contents):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(contents)


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        folder = Path(tmp)
        # Removing the expensive 0->3 trip requires splitting its 8 units across two
        # already paid bypasses. Each intermediate depot can handle only 4 of them.
        price = {(0, 3): 100, (0, 1): 10, (1, 3): 12, (0, 2): 10, (2, 3): 11}
        requests = [(0, 3, 8), (0, 1, 15), (1, 3, 15), (0, 2, 12), (2, 3, 13)]
        write(folder / "offices.csv", ["office_id", "transfer_price", "transfer_max"],
              [(0, 5, 5), (1, 1, 4), (2, 2, 4), (3, 4, 5)])
        write(folder / "reqs.csv", ["src", "dst", "volume"], requests)
        write(folder / "distance_matrix.csv", ["src", "dst", "price"],
              [(a, b, price.get((a, b), 500)) for a, b in itertools.permutations(range(4), 2)])
        seed = folder / "seed.csv"
        write(seed, ["src", "dst", "volume", "path_nodes"],
              [(a, b, q, [a, b]) for a, b, q in requests])
        instance = load_instance(folder)
        before = evaluate(*instance, load_solution(seed))
        assert before["feasible"] and before["cost"] == 143
        # Test both a global window and one free origin/destination. In the latter
        # case the optimizer must use spare capacity on trucks paid by frozen ODs.
        for side, groups in itertools.product(("source", "destination"), (0, 1)):
            out = folder / f"{side}{groups}.csv"
            block.main(["--instance", str(folder), "--input", str(seed), "--output", str(out),
                        "--seed", "1", "--groups", str(groups), "--side", side, "--moves", "12",
                        "--nodes", "1", "--steps", "1"])
            result = evaluate(*instance, load_solution(out))
            assert result["feasible"] and abs(result["cost"] - 55) <= 1e-8, result
        out = folder / "keep.csv"
        block.main(["--instance", str(folder), "--input", str(seed), "--output", str(out),
                    "--steps", "0"])
        assert seed.read_bytes() == out.read_bytes()
    print("Tiny synthetic test passed: source and destination models both split 0->3 at capacity.")


if __name__ == "__main__":
    main()
