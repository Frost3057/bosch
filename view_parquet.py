"""Print the first rows of a Parquet file."""
import argparse
from pathlib import Path

import pyarrow.parquet as pq


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Path to a Parquet file")
    parser.add_argument("--rows", type=int, default=10, help="Number of rows to print (default: 10)")
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows must be at least 1")
    if not args.file.is_file():
        parser.error(f"file does not exist: {args.file}")

    try:
        with pq.ParquetFile(args.file) as parquet:
            batch = next(parquet.iter_batches(batch_size=args.rows), None)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Could not read {args.file}: {exc}\n")
    if batch is None:
        print(f"{args.file}: no rows")
    else:
        print(batch.to_pandas().to_string(index=False))


if __name__ == "__main__":
    main()
