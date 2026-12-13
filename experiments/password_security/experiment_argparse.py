"""Experiment with Python command-line arguments."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backend 101 CLI experiment."
    )

    parser.add_argument(
        "--mode",
        choices=["sequential", "concurrent", "both"],
        default="sequential",
        help="Select benchmark execution mode.",
    )

    parser.add_argument(
        "--iterations",
        type=int,
        default=100,
        help="Number of measured operations.",
    )

    parser.add_argument(
        "--workers",
        type=int,
        nargs="+",
        default=[1, 2, 4, 8],
        help="Concurrent worker configurations.",
    )

    args = parser.parse_args()

    print(f"Mode: {args.mode}")
    print(f"Iterations: {args.iterations}")
    print(f"Workers: {args.workers}")


if __name__ == "__main__":
    main()