from tools.autonomous_loop import validate_plan_only_action


def test_plan_only_rejects_destructive_cleanup():
    ok, reason = validate_plan_only_action(
        "DO: usunąć pliki tymczasowe w workbench/wren_evo/"
    )
    assert not ok
    assert reason == "forbidden operation"


def test_plan_only_rejects_git_commit():
    ok, reason = validate_plan_only_action(
        "DO: zaktualizować tools/autonomous_loop.py i wykonać git commit"
    )
    assert not ok
    assert reason == "forbidden operation"


def test_plan_only_rejects_multiple_primary_targets():
    ok, reason = validate_plan_only_action(
        "DO: zaktualizować tools/autonomous_loop.py oraz tools/safe_patcher.py"
    )
    assert not ok
    assert reason == "multiple target files"


def test_plan_only_allows_one_target_with_one_verification():
    ok, reason = validate_plan_only_action(
        "DO: zaktualizować tools/autonomous_loop.py, a następnie uruchomić "
        "pytest tests/test_autonomous_loop.py -v"
    )
    assert ok
    assert reason == "ok"


def test_plan_only_allows_test_target_with_module_mention():
    ok, reason = validate_plan_only_action(
        "DO: uruchomić testy w workbench/wren_evo/tests/test_safe_patcher.py "
        "w celu weryfikacji modułu safe_patcher.py"
    )
    assert ok
    assert reason == "ok"
