"""Aggregate the private diagnostic service's container enter/exit records."""

import json
from pathlib import Path

import modal

B = Path(__file__).resolve().parents[1]


def main():
    volume = modal.Volume.from_name("risk-aware-part-b-models")
    lifetimes = []
    for entry in volume.listdir("usage"):
        if entry.path.endswith(".json"):
            row = json.loads(b"".join(volume.read_file(entry.path)))
            if row["gpu"] != "L40S" or row["exit"] <= row["enter"]:
                raise ValueError(f"Invalid usage record {entry.path}")
            lifetimes.append(row)
    if not lifetimes:
        raise ValueError("No GPU lifetime records found")
    seconds = sum(row["exit"] - row["enter"] for row in lifetimes)
    rate = json.loads((B / "results/gpu_t5.json").read_text())["rate_usd_per_second"]
    record = {
        "lifetimes": sorted(lifetimes, key=lambda row: row["enter"]),
        "seconds": seconds,
        "rate_usd_per_second": rate,
        "gpu_usd": seconds * rate,
        "source": "https://modal.com/pricing",
        "scope": "All recorded lifetimes of the dedicated Part B Qwen service, including T5. GPU component at list price, including startup and idle time between enter and exit.",
    }
    (B / "results/gpu_dev.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"{len(lifetimes)} containers, {seconds:.2f} GPU seconds, USD {seconds*rate:.4f}")


if __name__ == "__main__":
    main()
