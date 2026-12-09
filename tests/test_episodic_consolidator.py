import time
import json
import pytest
from tools.episodic_consolidator import detect_contradictions, consolidate_memories

# --- Existing tests start here ---

def test_contradictions_negation_and_polarity():
    """Test for Rule 1/4: Negation mismatch."""
    mem_positive = {"id": "p1", "content": "Wren likes coffee.", "importance": 0.9, "access_count": 10, "created_at": time.time() - 3600}
    mem_negative = {"id": "n1", "content": "Wren does not like coffee.", "importance": 0.8, "access_count": 5, "created_at": time.time() - 3600}
    
    contradictions = detect_contradictions([mem_positive, mem_negative])
    assert len(contradictions) > 0, f"Expected contradictions, but found {len(contradictions)}"
    rule = contradictions[0][2]
    assert "Rule 1/4" in rule, f"Expected Rule 1/4, but got rule: {rule}"

def test_contradictions_state_opposition():
    """Test for Rule 2: Mutually exclusive state assignments."""
    mem_running = {"id": "r1", "content": "The system is running.", "importance": 0.8, "access_count": 5, "created_at": time.time() - 3600}
    mem_stopped = {"id": "s1", "content": "The system is stopped and inactive.", "importance": 0.7, "access_count": 2, "created_at": time.time() - 3600}
    
    contradictions = detect_contradictions([mem_running, mem_stopped])
    assert len(contradictions) > 0, f"Expected contradictions, but found {len(contradictions)}"
    rule = contradictions[0][2]
    assert "Rule 2" in rule, f"Expected Rule 2, but got rule: {rule}"