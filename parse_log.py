"""Parse a single OpenStack log into Parquet."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from agents.parser.agent import run
from agents.parser.formats import SOURCES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log_file", type=Path, help="Path to an OpenStack-format log")
    parser.add_argument("--out", type=Path, default=Path("data/custom-parsed"),
                        help="Output directory (default: data/custom-parsed)")
    parser.add_argument("--walkthrough", action="store_true",
                        help="Export readable previews to the walkthrough subdirectory")
    args = parser.parse_args()
    log_file = args.log_file.resolve()
    if not log_file.is_file():
        parser.error(f"log file does not exist: {log_file}")
    if args.walkthrough and any((args.out / name).exists() for name in ("windows.parquet", "anomalies.parquet")):
        parser.error("--out contains detector results. Choose a separate directory for the custom log.")

    with TemporaryDirectory(prefix="logpulse-") as folder:
        input_dir = Path(folder)
        for name, source in SOURCES.items():
            path = input_dir / name
            if source == "normal1":
                path.symlink_to(log_file)
            else:
                path.touch()
        (input_dir / "anomaly_labels.txt").touch()
        try:
            result = run({"input_dir": input_dir, "out_dir": args.out})
        except (OSError, ValueError) as exc:
            parser.exit(1, f"Parsing failed: {exc}\n")

    print(result["log"][-1])
    print(f"Parsed records: {result['events_path']}")
    if args.walkthrough:
        from inspect_pipeline import export

        walkthrough = args.out / "walkthrough"
        try:
            export(args.out, walkthrough, limit=20, raw_dir=None, raw_log=log_file, anomaly_id=None)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"Walkthrough export failed: {exc}\n")
        print(f"Open {walkthrough / '00-start-here.txt'}")


if __name__ == "__main__":
    main()
