import unittest
from pathlib import Path
import json
import sys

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
        # Powinno obsłużyć błąd bez wyjątku i zwrócić domyślny stan ze zmodyfikowaną generacją/fitness
        result = mini_agi_analyzer.simulate_self_modification(malformed_json)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["generation"], 2) # Domyślny start 1 + 1 po mutacji

    def test_simulate_self_modification_non_dict_json(self):
        list_json = "[1, 2, 3]"
        result = mini_agi_analyzer.simulate_self_modification(list_json)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["generation"], 2)

    def test_simulate_self_modification_invalid_type(self):
        result = mini_agi_analyzer.simulate_self_modification(12345)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["generation"], 2)

if __name__ == "__main__":
    unittest.main()
