#!/usr/bin/env python3
import json
import os
import tempfile
import time

class DynamicSelfImprovementPlanner:
    def __init__(self, storage_path=None):
        if storage_path:
            self.storage_path = storage_path
        else:
            self.storage_path = os.path.join(os.path.dirname(__file__), "dynamic_improvement_plan.json")
        
    def load_plan(self):
        if not os.path.exists(self.storage_path):
            return {"version": 1, "goals": [], "status": "initialized", "last_updated": time.time()}
        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[!] Error loading plan: {e}")
            return None

    def save_plan(self, plan_data):
        plan_data["last_updated"] = time.time()
        # Atomic write using temporary file in the same directory
        dir_name = os.path.dirname(os.path.abspath(self.storage_path))
        os.makedirs(dir_name, exist_ok=True)
        
        fd, temp_path = tempfile.mkstemp(dir=dir_name, prefix="plan_tmp_", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(plan_data, f, indent=2, ensure_ascii=False)
            os.replace(temp_path, self.storage_path)
            return True
        except Exception as e:
            print(f"[!] Error saving plan atomically: {e}")
            if os.path.exists(temp_path):
                os.remove(temp_path)
            return False

    def add_goal(self, description, priority="medium"):
        plan = self.load_plan()
        if plan is None:
            return False
        
        new_goal = {
            "id": len(plan["goals"]) + 1,
            "description": description,
            "priority": priority,
            "completed": False,
            "created_at": time.time()
        }
        plan["goals"].append(new_goal)
        return self.save_plan(plan)

def test_planner():
    print("=== TEST: Dynamic Self-Improvement Plan Storage ===")
    test_file = os.path.join(os.path.dirname(__file__), "test_plan_sandbox.json")
    
    # Cleanup any previous test artifact
    if os.path.exists(test_file):
        os.remove(test_file)
        
    planner = DynamicSelfImprovementPlanner(storage_path=test_file)
    
    # 1. Load initial empty/default state
    initial = planner.load_plan()
    print(f"[+] Initial plan loaded: {initial['status']}")
    assert initial["goals"] == [], "Initial goals should be empty"
    
    # 2. Add goals (Write test)
    print("[+] Adding test improvement goals...")
    assert planner.add_goal("Optimize memory retrieval heuristics", priority="high")
    assert planner.add_goal("Refine tool execution error handling", priority="medium")
    
    # 3. Read back and verify (Read test)
    updated = planner.load_plan()
    print(f"[+] Retrieved updated plan. Goal count: {len(updated['goals'])}")
    assert len(updated["goals"]) == 2, "Should have exactly 2 goals"
    assert updated["goals"][0]["description"] == "Optimize memory retrieval heuristics"
    
    # 4. Modify / Complete goal
    updated["goals"][0]["completed"] = True
    assert planner.save_plan(updated)
    
    final = planner.load_plan()
    assert final["goals"][0]["completed"] == True, "First goal should be marked completed"
    print("[+] Verification successful: Atomic read/write & mutation tests passed.")
    
    # Cleanup
    if os.path.exists(test_file):
        os.remove(test_file)
    print("=== ALL TESTS PASSED SUCCESSFULLY ===")

if __name__ == "__main__":
    test_planner()
