"""Which saved models, alone or averaged, read drawings best that none of them has seen?

    python -m training.contest saved.third.pt saved.fourth.pt saved.pt

Every combination is scored on three groups, so that a model cannot win by getting better at one
kind of drawing and forgetting another. "a+b" is the mean answer of two models, which costs the
time of both. "a~b" is one model with the mean of their weights, which costs nothing extra, but
only works for models that were trained on from one another.
"""

import argparse
from itertools import combinations

import torch
from torch.utils.data import DataLoader

from .net import CLASSES, Net
from .train import HARD, HARD_REAL, HERE, REAL, SCAN, SHEETS, Crops


def groups(count: int) -> dict[str, list]:
    """The drawings that ``train.run`` always keeps out of the practice."""
    files = sorted(SHEETS.glob("*[0-9].png"), key=lambda p: int(p.stem))
    flats = [f for f in files if REAL <= int(f.stem) < HARD]
    tough = [f for f in files if HARD <= int(f.stem) < SCAN]
    kept = {
        "real flats": flats[:40],
        "hard real flats": [f for f in tough if int(f.stem) >= HARD_REAL][:80],
        "invented, awkward": tough[:80],
    }
    return {name: list(DataLoader(Crops(found, 7 + n, count), batch_size=8))
            for n, (name, found) in enumerate(kept.items())}


def answers(weights: dict, tests: dict) -> dict[str, list]:
    net = Net()
    net.load_state_dict(weights)
    net.eval()
    with torch.no_grad():
        return {name: [torch.sigmoid(net(x)).half() for x, _ in test]
                for name, test in tests.items()}


def overlap(parts: list, test: list) -> list[float]:
    both, either = torch.zeros(4), torch.zeros(4)
    for guess, (_, goal) in zip(parts, test):
        on, counts, goal = guess > 0.5, goal[:, 4:] > 0, goal[:, :4] > 0
        both += (on & goal & counts).sum((0, 2, 3))
        either += ((on | goal) & counts).sum((0, 2, 3))
    return (both / either.clamp(min=1)).tolist()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("nets", nargs="+")
    parser.add_argument("--count", type=int, default=240, help="pieces of drawing per group")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--blend", action="store_true", help="also average the weights of pairs")
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    tests = groups(args.count)
    slow = {n: torch.load(HERE / n, weights_only=True)["slow"] for n in args.nets}
    short = {n: n.removeprefix("saved.").removesuffix(".pt") or "new" for n in args.nets}
    seen = {short[n]: answers(weights, tests) for n, weights in slow.items()}
    entries = {"+".join(names): [seen[n] for n in names]
               for size in range(1, len(seen) + 1) for names in combinations(seen, size)}
    if args.blend:
        for a, b in combinations(args.nets, 2):
            mixed = {k: (v + slow[b][k]) / 2 if v.is_floating_point() else v
                     for k, v in slow[a].items()}
            entries[f"{short[a]}~{short[b]}"] = [answers(mixed, tests)]
    table = []
    for name, members in entries.items():
        rows = {}
        for group, test in tests.items():
            mean = [sum(m[group][i].float() for m in members) / len(members)
                    for i in range(len(test))]
            rows[group] = overlap(mean, test)
        table.append((sum(map(sum, rows.values())) / 12, name, rows))
    for total, name, rows in sorted(table, reverse=True):
        print(f"{total:.4f}  {name}")
        for group, values in rows.items():
            print(f"        {group:18}", "  ".join(
                f"{part} {v:.3f}" for part, v in zip(CLASSES, values)))


if __name__ == "__main__":
    main()
