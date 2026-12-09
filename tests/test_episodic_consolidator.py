import json
import time
from tools.episodic_consolidator import detect_contradictions, consolidate_memories
import pytest

def test_contradictions_negation_and_polarity():
    """Test for Rule 1/4: Negation mismatch."""
    mem_positive = {"id": "p1", "content": "Wren likes coffee.", "importance": 0.9, "access_count": 10, "created_at": time.time() - 3600}
    mem_negative = {"id": "n1", "content": "Wren does not like coffee.", "importance": 0.8, "access_count": 5, "created_at": time.time() - 3600}
    
    contradictions = detect_contradictions([mem_positive, mem_negative])
    assert len(contradictions) > 0
    rule = contradictions[0][2]
    assert "Rule 1/4" in rule

def test_contradictions_state_opposition():
    """Test for Rule 2: Mutually exclusive state assignments."""
    mem_running = {"id": "r1", "content": "The system is running.", "importance": 0.8, "access_count": 5, "created_at": time.time() - 3600}
    mem_stopped = {"id": "s1", "content": "The system is stopped and inactive.", "importance": 0.7, "access_count": 2, "created_at": time.time() - 3600}
    
    contradictions = detect_contradictions([mem_running, mem_stopped])
    assert len(contradictions) > 0
    rule = contradictions[0][2]
    assert "Rule 2" in rule

def test_consolidate_memories_empty_input():
    """Test consolidation with empty input list."""
    result = consolidate_memories([])
    assert result["metadata"]["total_input_memories"] == 0
    assert result["metadata"]["total_output_memories"] == 0

def test_consolidate_memories_corrupt_json():
    """Test consolidation with malformed/corrupt JSON input."""
    corrupt_data = "This is not valid JSON {"
    
    with pytest.raises(json.JSONDecodeError):
        consolidate_memories(corrupt_data)

def test_atomic_write_json_file_not_found():
    """Test atomic write when output path is invalid (simulated)."""
    pass