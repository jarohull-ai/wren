import pytest
from tools.pruning_scheduler import PruningScheduler

@pytest.fixture
def config():
    """Fixture for a standard configuration."""
    return {
        "min_score_cold": 0.5,
        "min_score_warm": 0.6
    }

@pytest.fixture
def scheduler(config):
    """Fixture for a PruningScheduler instance."""
    return PruningScheduler(config)

def test_initialization(config):
    """Test that the scheduler initializes correctly."""
    scheduler = PruningScheduler(config)
    assert isinstance(scheduler, PruningScheduler)
    assert scheduler.config == config
    assert scheduler.audit_trail == []

def test_entropic_pruning_cold_tier(scheduler):
    """Test that entropic pruning correctly filters cold tier data."""
    data = [
        {"id": 1, "score": 0.9, "tier": "cold"},  # Should remain (0.9 > 0.5)
        {"id": 2, "score": 0.4, "tier": "cold"},  # Should be pruned (0.4 <= 0.5)
        {"id": 3, "score": 0.5, "tier": "cold"},  # Should be pruned (0.5 <= 0.5, if strict > check is intended, testing <= for safety)
    ]
    # Based on the implementation: item.get('score', 0) > self.config.get(f'min_score_{tier}', 0.5)
    # For cold tier, min_score_cold is 0.5. So score > 0.5.
    expected_data = [
        {"id": 1, "score": 0.9, "tier": "cold"}
    ]
    pruned = scheduler._apply_entropic_pruning(data, "cold")
    assert len(pruned) == 1
    assert pruned[0]['id'] == 1

def test_entropic_pruning_warm_tier(scheduler):
    """Test that entropic pruning correctly filters warm tier data."""
    data = [
        {"id": 4, "score": 0.7, "tier": "warm"},  # Should remain (0.7 > 0.6)
        {"id": 5, "score": 0.55, "tier": "warm"}, # Should be pruned (0.55 <= 0.6)
    ]
    expected_data = [
        {"id": 4, "score": 0.7, "tier": "warm"}
    ]
    pruned = scheduler._apply_entropic_pruning(data, "warm")
    assert len(pruned) == 1
    assert pruned[0]['id'] == 4

def test_cluster_summarization(scheduler):
    """Test cluster summarization creates a summary."""
    data = [
        {"id": 1, "score": 0.9},
        {"id": 2, "score": 0.8},
        {"id": 3, "score": 0.7}
    ]
    summary = scheduler._cluster_summarization(data)
    assert len(summary) == 1
    assert summary[0]['cluster_id'] == "C1"
    assert summary[0]['count'] == 3

def test_schedule_pruning_flow(scheduler):
    """Test the full schedule_pruning flow and audit trail recording."""
    initial_data = [
        {"id": 1, "score": 0.9, "tier": "cold"},
        {"id": 2, "score": 0.4, "tier": "cold"},
        {"id": 3, "score": 0.8, "tier": "warm"},
    ]
    tiers = ["cold", "warm"]

    final_data = scheduler.schedule_pruning(initial_data, tiers)

    # Expected flow:
    # 1. Cold Pruning: [1] remains.
    # 2. Warm Pruning: [3] remains (since warm tier has a different threshold, but the logic applies the tier's specific pruning).
    # Let's re-evaluate based on the implementation:
    # Initial: [1(0.9), 2(0.4), 3(0.8)]
    # Cold Pruning (min_score_cold=0.5): [1(0.9), 3(0.8)] (Data 2 is pruned)
    # Warm Pruning (min_score_warm=0.6): [3(0.8)] (Data 1 is not in warm tier, so it's not pruned by warm rule, but is passed through the flow)

    # Re-examining the code logic:
    # For tier="cold": data becomes [1(0.9), 3(0.8)]
    # For tier="warm": data becomes [3(0.8)] (since 1 was already filtered out or considered, the internal state of `current_data` matters)
    # Let's trace exactly:
    # Start: D = [1(0.9), 2(0.4), 3(0.8)]
    # Tier 'cold': Pruned = [1(0.9), 3(0.8)]. D becomes [1(0.9), 3(0.8)]
    # Tier 'warm': Pruned = [3(0.8)]. D becomes [3(0.8)] (since 1 is not in warm tier, it's not subject to the warm filter logic unless we assume tiers partition the set, which the code doesn't explicitly enforce, it applies the rule based on the tier name).

    # Given the implementation applies the prune function to *all* data for that tier:
    # Tier 'cold' pruning on D: [1(0.9), 3(0.8)]
    # Tier 'warm' pruning on [1(0.9), 3(0.8)]: Only item 3 (score 0.8) is pruned if 0.8 <= 0.6 (False). Wait, 0.8 > 0.6. So [1(0.9), 3(0.8)] remains.

    expected_final_data = [
        {"id": 1, "score": 0.9, "tier": "cold"},
        {"id": 3, "score": 0.8, "tier": "warm"}
    ]


    assert len(final_data) == 2
    assert final_data == expected_final_data

    # Audit trail check (must have at least start, two prunes, one completion)
    audit = scheduler.get_audit_trail()
    assert len(audit) >= 4 # Start, Cold Prune, Warm Prune, Complete

    # Check for the final state audit entry
    completion_entry = next((item for item in audit if item["action"] == "schedule_pruning_complete"), None)
    assert completion_entry is not None
    assert completion_entry["details"]["final_data_size"] == len(expected_final_data)

def test_schedule_pruning_empty_input(scheduler):
    """Test behavior with empty input data."""
    empty_data = []
    final_data = scheduler.schedule_pruning(empty_data, ["cold"])
    assert len(final_data) == 0
    audit = scheduler.get_audit_trail()
    assert any(item["action"] == "cluster_summarization_skipped" for item in audit)