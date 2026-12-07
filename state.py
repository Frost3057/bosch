"""Shared LangGraph state. Agents pass file paths, not DataFrames."""
from typing import TypedDict


class PipelineState(TypedDict, total=False):
    dataset: str            # "OpenStack" (Day 2: "HDFS", "BGL")
    input_dir: str          # raw logs, e.g. data/raw
    out_dir: str            # processed outputs, e.g. data/processed
    # Filled in by agents:
    events_path: str
    templates_path: str
    instances_path: str
    windows_path: str
    anomalies_path: str
    incidents_path: str
    predictions_path: str
    advisories_path: str
    log: list[str]          # short human-readable notes from each agent
