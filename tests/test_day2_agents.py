"""Unit and integration tests for Day 2 agents: Correlation, Predictor, Advisor."""
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import schemas
from agents.advisor.agent import advise
from agents.correlation.agent import correlate
from agents.predictor.agent import predict
from graph import build_graph


class Day2AgentTests(unittest.TestCase):
    def test_correlation_groups_and_attributes_root_cause(self):
        base = pd.Timestamp("2017-05-16 00:00:00")
        anomalies = pd.DataFrame([
            {
                "anomaly_id": "a0000001",
                "scope": "window",
                "detector": "zscore",
                "source": "abnormal",
                "ts": base,
                "service": "nova-scheduler",
                "instance_id": None,
                "score": 5.0,
                "severity": "medium",
                "top_templates": [1],
                "evidence_line_nos": [10, 11],
            },
            {
                "anomaly_id": "a0000002",
                "scope": "instance",
                "detector": "iforest",
                "source": "abnormal",
                "ts": base + pd.Timedelta(minutes=3),
                "service": "nova-compute",
                "instance_id": "inst-1",
                "score": 12.0,
                "severity": "high",
                "top_templates": [2],
                "evidence_line_nos": [11, 12],
            },
            {
                "anomaly_id": "a0000003",
                "scope": "window",
                "detector": "latency",
                "source": "abnormal",
                "ts": base + pd.Timedelta(minutes=30),
                "service": "nova-api",
                "instance_id": None,
                "score": 6.0,
                "severity": "medium",
                "top_templates": [3],
                "evidence_line_nos": [20],
            },
        ])
        incidents = correlate(anomalies, window_minutes=10)
        self.assertEqual(len(incidents), 2)
        first = incidents.iloc[0]
        self.assertEqual(first["root_cause_service"], "nova-scheduler")
        self.assertEqual(first["severity"], "high")
        self.assertEqual(first["anomaly_ids"], ["a0000001", "a0000002"])
        self.assertEqual(first["evidence_line_nos"], [10, 11, 12])
        self.assertEqual(first["instance_ids"], ["inst-1"])

    def test_predictor_flags_elevated_risk_with_evidence(self):
        base = pd.Timestamp("2017-05-16 00:00:00")
        win_rows = []
        ev_rows = []
        line_no = 1
        for src in ("normal1", "abnormal"):
            for m in range(15):
                is_spike = src == "abnormal" and m >= 12
                n_err = 8 if is_spike else 0
                n_5xx = 5 if is_spike else 0
                p95 = 2.5 if is_spike else 0.1
                win_rows.append({
                    "win": base + pd.Timedelta(minutes=m),
                    "service": "nova-api",
                    "source": src,
                    "n_events": 10 + n_err,
                    "n_errors": n_err,
                    "n_4xx": 0,
                    "n_5xx": n_5xx,
                    "p50_resp": 0.1,
                    "p95_resp": p95,
                    "n_new_templates": 2 if is_spike else 0,
                })
                ev_rows.append({
                    "line_no": line_no,
                    "source": src,
                    "log_file": "nova-api.log",
                    "ts": base + pd.Timedelta(minutes=m),
                    "service": "nova-api",
                    "pid": 100,
                    "level": "ERROR" if is_spike else "INFO",
                    "component": "nova.api",
                    "request_id": None,
                    "instance_id": None,
                    "template_id": 2 if is_spike else 1,
                    "params": [],
                    "tag": "error" if is_spike else "info",
                    "lifecycle": None,
                    "http_method": "GET",
                    "http_path": "/v2/servers",
                    "http_status": 500 if is_spike else 200,
                    "resp_time": p95,
                    "is_failed_instance": bool(is_spike),
                })
                line_no += 1

        preds = predict(pd.DataFrame(win_rows), pd.DataFrame(ev_rows))
        self.assertFalse(preds.empty)
        self.assertTrue((preds["source"] == "abnormal").all())
        self.assertTrue(all(len(x) > 0 for x in preds["top_features"]))
        self.assertTrue(all(len(x) > 0 for x in preds["evidence_line_nos"]))

    def test_advisor_grounds_and_refuses_without_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            events_path = root / "events.parquet"
            events = pd.DataFrame([{
                "line_no": 42,
                "source": "abnormal",
                "log_file": "nova-api.log",
                "ts": pd.Timestamp("2017-05-16 00:05:00"),
                "service": "nova-api",
                "pid": 1,
                "level": "ERROR",
                "component": "nova.api",
                "request_id": None,
                "instance_id": "inst-1",
                "template_id": 9,
                "params": [],
                "tag": "error",
                "lifecycle": "spawn",
                "http_method": "POST",
                "http_path": "/v2/servers",
                "http_status": 503,
                "resp_time": 2.4,
                "is_failed_instance": True,
            }])
            schemas.write(events, "events", events_path)
            templates = pd.DataFrame([{
                "template_id": 9,
                "template": "HTTP 503 during spawn",
                "tag": "error",
                "lifecycle": "spawn",
                "count": 1,
                "first_seen": pd.Timestamp("2017-05-16 00:05:00"),
            }])
            incidents = pd.DataFrame([
                {
                    "incident_id": "inc00001",
                    "source": "abnormal",
                    "start_ts": pd.Timestamp("2017-05-16 00:05:00"),
                    "end_ts": pd.Timestamp("2017-05-16 00:05:00"),
                    "root_cause_service": "nova-api",
                    "affected_services": ["nova-api"],
                    "instance_ids": ["inst-1"],
                    "anomaly_ids": ["a0000001"],
                    "severity": "high",
                    "max_score": 9.5,
                    "evidence_line_nos": [42],
                },
                {
                    "incident_id": "inc00002",
                    "source": "abnormal",
                    "start_ts": pd.Timestamp("2017-05-16 00:10:00"),
                    "end_ts": pd.Timestamp("2017-05-16 00:10:00"),
                    "root_cause_service": None,
                    "affected_services": [],
                    "instance_ids": [],
                    "anomaly_ids": ["a0000002"],
                    "severity": "low",
                    "max_score": 1.0,
                    "evidence_line_nos": [],
                },
            ])
            adv = advise(incidents, str(events_path), templates)
            self.assertEqual(len(adv), 2)
            self.assertTrue(adv.iloc[0]["grounded"])
            self.assertEqual(adv.iloc[0]["cited_line_nos"], [42])
            self.assertIn("42", adv.iloc[0]["summary"])
            self.assertFalse(adv.iloc[1]["grounded"])
            self.assertIn("Insufficient", adv.iloc[1]["summary"])

    def test_full_five_agent_graph(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            failed = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
            (root / "anomaly_labels.txt").write_text(failed + "\n")

            def record(minute, instance, msg):
                return (
                    f"nova-api.log.1 2017-05-16 00:{minute:02d}:00.000 123 INFO nova.api "
                    f"[req-bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb] [instance: {instance}] {msg}\n"
                )

            normal = "".join(record(i, f"{i+1:08x}-0000-0000-0000-000000000000", "spawn complete") for i in range(12))
            (root / "openstack_normal1.log").write_text(normal)
            (root / "openstack_normal2.log").write_text(
                record(0, "cccccccc-cccc-cccc-cccc-cccccccccccc", "spawn complete")
            )
            (root / "openstack_abnormal.log").write_text(
                record(0, failed, "fatal exception timeout status: 500 time: 2.5")
            )
            out = root / "processed"
            out.mkdir()
            state = build_graph().invoke({
                "dataset": "OpenStack",
                "input_dir": str(root),
                "out_dir": str(out),
                "log": [],
            })
            for key in ("events_path", "anomalies_path", "incidents_path", "predictions_path", "advisories_path"):
                self.assertTrue(Path(state[key]).exists(), f"missing {key}")
            self.assertEqual(len(state["log"]), 5)


if __name__ == "__main__":
    unittest.main()
