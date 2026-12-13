import unittest
from pathlib import Path
import json
import sys
import tempfile
import os

# Dodanie katalogu workbench do ścieżki
sys.path.append(str(Path(__file__).parent))

import mini_agi_analyzer

class TestMiniAgiAnalyzer(unittest.TestCase):
    
    def test_analyze_byte_structure(self):
        entropy_summary = mini_agi_analyzer.analyze_byte_structure()
        self.assertIsInstance(entropy_summary, list)
        self.assertGreater(len(entropy_summary), 0)
        
        # Sprawdzamy klucze w słowniku wynikowym
        item = entropy_summary[0]
        self.assertIn("file", item)
        self.assertIn("size_bytes", item)
        self.assertIn("unique_bytes", item)
        self.assertIn("entropy_ratio", item)
        self.assertIn("sha256", item)

    def test_compute_advanced_metrics(self):
        sample_entropy = [
            {"file": "test1.md", "size_bytes": 100, "unique_bytes": 50, "entropy_ratio": 0.35, "sha256": "abc123456789"},
            {"file": "test2.md", "size_bytes": 200, "unique_bytes": 80, "entropy_ratio": 0.40, "sha256": "def456789012"}
        ]
        metrics = mini_agi_analyzer.compute_advanced_metrics(sample_entropy)
        self.assertIsInstance(metrics, dict)
        self.assertIn("memory_retrieval_efficiency", metrics)
        self.assertIn("consolidation_drift", metrics)
        self.assertIn("index_integrity_status", metrics)
        
        self.assertGreaterEqual(metrics["memory_retrieval_efficiency"], 0.0)
        self.assertLessEqual(metrics["memory_retrieval_efficiency"], 1.0)
        self.assertEqual(metrics["index_integrity_status"], "VERIFIED")

    def test_analyze_memory_logs_default(self):
        summary = mini_agi_analyzer.analyze_memory_logs()
        self.assertIsInstance(summary, dict)
        self.assertIn("total_log_entries", summary)
        self.assertIn("action_frequencies", summary)
        self.assertIn("outcome_breakdown", summary)
        self.assertIn("success_rate", summary)
        self.assertIn("temporal_span_seconds", summary)

    def test_analyze_memory_logs_list_input(self):
        sample_logs = [
            {"action": "research", "outcome": "success", "at": 1000.0},
            {"action": "code", "outcome": "failed", "at": 1050.0},
            {"action": "research", "outcome": "completed", "at": 1100.0}
        ]
        summary = mini_agi_analyzer.analyze_memory_logs(sample_logs)
        self.assertEqual(summary["total_log_entries"], 3)
        self.assertEqual(summary["action_frequencies"]["research"], 2)
        self.assertAlmostEqual(summary["success_rate"], 2 / 3, places=4)
        self.assertEqual(summary["temporal_span_seconds"], 100.0)

    def test_analyze_memory_logs_file_input(self):
        sample_logs = [
            {"action": "test", "outcome": "success", "at": 10.0}
        ]
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".json") as tf:
            json.dump(sample_logs, tf)
            tf_path = tf.name

        try:
            summary = mini_agi_analyzer.analyze_memory_logs(tf_path)
            self.assertEqual(summary["total_log_entries"], 1)
            self.assertEqual(summary["success_rate"], 1.0)
        finally:
            if os.path.exists(tf_path):
                os.remove(tf_path)

    def test_analyze_memory_logs_malformed_json(self):
        summary = mini_agi_analyzer.analyze_memory_logs("invalid json string here")
        self.assertIsInstance(summary, dict)
        self.assertEqual(summary["total_log_entries"], 0)

    def test_simulate_self_modification_normal(self):
        initial_state = {
            "generation": 3,
            "mutation_rate": 0.1,
            "fitness_score": 0.85,
            "self_adaptive_parameters": {"dynamic_routing": "standard"}
        }
        result = mini_agi_analyzer.simulate_self_modification(initial_state)
        self.assertEqual(result["generation"], 4)
        self.assertGreater(result["fitness_score"], 0.85)
        self.assertEqual(result["self_adaptive_parameters"]["dynamic_routing"], "optimized")

    def test_simulate_self_modification_malformed_json_string(self):
        malformed_json = "{ 'generation': 5, invalid_json }"
        result = mini_agi_analyzer.simulate_self_modification(malformed_json)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["generation"], 2)

    def test_simulate_self_modification_non_dict_json(self):
        list_json = "[1, 2, 3]"
        result = mini_agi_analyzer.simulate_self_modification(list_json)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["generation"], 2)

    def test_simulate_self_modification_invalid_type(self):
        result = mini_agi_analyzer.simulate_self_modification(12345)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["generation"], 2)

    def test_generate_structured_report(self):
        entropy_data = [{"file": "test.md", "size_bytes": 10, "unique_bytes": 5, "entropy_ratio": 0.3, "sha256": "123456"}]
        advanced_metrics = {"memory_retrieval_efficiency": 0.9, "consolidation_drift": 0.01, "index_integrity_status": "VERIFIED"}
        meta_state = {"generation": 2, "fitness_score": 0.9}
        memory_log_summary = {"total_log_entries": 1, "success_rate": 1.0}

        report = mini_agi_analyzer.generate_structured_report(
            entropy_data, advanced_metrics, meta_state, memory_log_summary, output_filename="test_structured_report.json"
        )
        self.assertIsInstance(report, dict)
        self.assertEqual(report["report_version"], "2.0")
        self.assertIn("components", report)
        self.assertIn("byte_structure_analysis", report["components"])
        self.assertIn("memory_log_analysis", report["components"])

        # Clean up test report file
        report_file = mini_agi_analyzer.WORKBENCH_DIR / "test_structured_report.json"
        if report_file.is_file():
            report_file.unlink()

if __name__ == "__main__":
    unittest.main()
