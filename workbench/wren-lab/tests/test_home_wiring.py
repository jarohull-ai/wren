"""Tests for the home wiring (Nov 14 sweep fix): the recipe,
stock and translation halves of tools/home.py had no path in
— no chat words, no step tool. What is proven here:

  * a pasted Cooklang recipe reads back its ingredients,
    timers and cookware; a named recipe file reads the same
    way; a missing recipe file is a plain refusal;
  * a meal-plan file turns into a shopping list, pantry taken
    from the stock list, every line marked draft;
  * the stock list lists, adds, sets a quantity, and reports
    what is stale — and never deletes anything;
  * a translation request names the language and refuses
    plainly when the Argos pair is not installed (Argos is
    NOT installed in the sandbox — the refusal path is the
    honest one here; a live translation is device-gated);
  * the same turns answer in both talk paths, and ordinary
    chat falls through.

All file use is in temp dirs. The stock store lives under
the test tree (base=tmp_path); the CLI path passes the live
tree, so its tests only read — writes go through the GUI
path with a tmp store.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import home as home  # noqa: E402
import main as mainmod  # noqa: E402

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True}

RECIPE = ("#bowl\n"
          "Mix @flour{500%g} and @water{300%ml} in the bowl.\n"
          "Let it rest ~rest{60%minutes}, then bake "
          "~bake{30%minutes}.\n")


def _gui_paths(tmp_path):
    """GUI paths whose tree base is the tmp dir: the stock
    store lands under tmp/self/, never the live tree."""
    return {"store": str(tmp_path / "self" / "memories.json")}


def _gui_turn(tmp_path, text):
    return chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths=_gui_paths(tmp_path))


# --- Recipes ---------------------------------------------------------

def test_recipe_pasted_cooklang_reads_back():
    reply = home.handle_chat_turn(RECIPE)
    assert reply is not None
    assert "flour" in reply and "500" in reply
    assert "water" in reply and "300" in reply
    assert "rest" in reply and "60" in reply
    assert "bake" in reply and "30" in reply
    assert "bowl" in reply


def test_recipe_without_markers_is_not_a_recipe_turn():
    assert home.handle_chat_turn(
        "what should I cook tonight?") is None


def test_recipe_file_reads_back(tmp_path):
    path = tmp_path / "bread.cooklang"
    path.write_text(RECIPE, encoding="utf-8")
    reply = home.handle_chat_turn(
        "parse this recipe %s" % path)
    assert reply is not None
    assert "Recipe: bread" in reply
    assert "flour" in reply


def test_recipe_missing_file_says_so():
    reply = home.handle_chat_turn(
        "parse this recipe nosuch.cooklang")
    assert reply is not None
    assert "can't find" in reply.lower()


def test_shopping_list_from_plan(tmp_path):
    (tmp_path / "sourdough.cooklang").write_text(
        "Mix @flour{500%g} and @water{300%ml}.\n",
        encoding="utf-8")
    plan = tmp_path / "meal-plan.txt"
    plan.write_text("Monday: sourdough\n", encoding="utf-8")
    reply = home.handle_chat_turn(
        "shopping list from %s" % plan, base=str(tmp_path))
    assert reply is not None
    assert "flour" in reply and "500" in reply
    assert "draft" in reply.lower()


def test_shopping_list_pantry_covers_it(tmp_path):
    (tmp_path / "sourdough.cooklang").write_text(
        "Mix @flour{500%g}.\n", encoding="utf-8")
    plan = tmp_path / "meal-plan.txt"
    plan.write_text("Monday: sourdough\n", encoding="utf-8")
    stock = tmp_path / "self"
    stock.mkdir()
    (stock / "stock.json").write_text(json.dumps([
        {"product": "flour", "quantity": 1000, "unit": "g"}]),
        encoding="utf-8")
    reply = home.handle_chat_turn(
        "shopping list from %s" % plan, base=str(tmp_path))
    assert reply is not None
    assert "Nothing to buy" in reply


def test_shopping_list_missing_recipe_says_so(tmp_path):
    plan = tmp_path / "meal-plan.txt"
    plan.write_text("Monday: sourdough\n", encoding="utf-8")
    reply = home.handle_chat_turn(
        "shopping list from %s" % plan, base=str(tmp_path))
    assert reply is not None
    assert "sourdough" in reply
    assert "no recipe file" in reply.lower()


# --- Stock -----------------------------------------------------------

def test_stock_empty_list(tmp_path):
    reply = home.handle_chat_turn(
        "what do I have", base=str(tmp_path))
    assert reply is not None
    assert "empty" in reply.lower()


def test_stock_add_and_list_in_gui_path(tmp_path):
    reply = _gui_turn(tmp_path, "add 2 kg flour to my stock")
    assert reply is not None
    assert "Added to stock" in reply
    assert "flour" in reply
    reply = _gui_turn(tmp_path, "show my stock")
    assert reply is not None
    assert "flour" in reply and "2" in reply


def test_stock_add_without_a_quantity_asks(tmp_path):
    reply = home.handle_chat_turn(
        "add flour to my stock", base=str(tmp_path))
    assert reply is not None
    assert "How much" in reply


def test_stock_set_quantity(tmp_path):
    home.handle_chat_turn("add 2 kg flour to my stock",
                          base=str(tmp_path))
    reply = home.handle_chat_turn("set flour to 0",
                                  base=str(tmp_path))
    assert reply is not None
    assert "now 0" in reply
    reply = home.handle_chat_turn("show my stock",
                                  base=str(tmp_path))
    assert "flour: 0" in reply


def test_stock_forgiving_phrasing(tmp_path):
    # Forgiving (Nov 14): politeness around the stock request
    # lands, and a negation before the verb refuses it.
    reply = home.handle_chat_turn(
        "can you add 2 kg flour to my stock please",
        base=str(tmp_path))
    assert reply is not None
    assert "Added to stock" in reply
    assert home.handle_chat_turn(
        "don't add 2 kg sugar to my stock",
        base=str(tmp_path)) is None
    reply = home.handle_chat_turn("show my stock please",
                                  base=str(tmp_path))
    assert reply is not None
    assert "flour" in reply.lower()
    assert "sugar" not in reply.lower()


def test_stock_stale_reports_and_never_deletes(tmp_path):
    (tmp_path / "self").mkdir(exist_ok=True)
    (tmp_path / "self" / "stock.json").write_text(json.dumps([
        {"product": "milk", "quantity": 1, "unit": "l",
         "best_before": "2020-01-01"},
        {"product": "flour", "quantity": 2, "unit": "kg"}]),
        encoding="utf-8")
    reply = home.handle_chat_turn("what is stale",
                                  base=str(tmp_path))
    assert reply is not None
    assert "milk" in reply
    assert "not deleted" in reply.lower()
    # Still there after the report.
    reply = home.handle_chat_turn("show my stock",
                                  base=str(tmp_path))
    assert "milk" in reply and "flour" in reply


# --- Translation -----------------------------------------------------

def test_translation_refuses_plainly_without_the_pair():
    # Argos is not installed in the sandbox, so no pair is
    # installed for any language — the refusal names that,
    # never a guessed translation.
    reply = home.handle_chat_turn(
        "translate 'bonjour' to English")
    assert reply is not None
    assert "isn't installed" in reply
    assert "English" in reply or "english" in reply


def test_translation_unknown_language_says_so():
    reply = home.handle_chat_turn(
        "translate 'hello' to Klingon")
    assert reply is not None
    assert "don't know the language" in reply


def test_translation_plain_chat_falls_through():
    assert home.handle_chat_turn(
        "I need to translate this for work") is None


# --- Both talk paths -------------------------------------------------

def test_recipe_in_cli_path(tmp_path):
    path = tmp_path / "bread.cooklang"
    path.write_text(RECIPE, encoding="utf-8")
    reply = mainmod._handle_command_turn(
        "parse this recipe %s" % path, fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON))
    assert reply is not None
    assert "flour" in reply


def test_stock_list_in_cli_path_is_read_only():
    # The CLI path passes the live tree as base, so this test
    # only reads: the live stock list is empty or listed, and
    # nothing is written.
    reply = mainmod._handle_command_turn(
        "show my stock", fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(ON))
    assert reply is not None
    assert "Stock" in reply or "empty" in reply.lower()


def test_ordinary_chat_falls_through_in_both_paths(tmp_path):
    # "tell me about the weather" used to be the probe here, but
    # it is NOT ordinary chat any more: a weather ask is claimed
    # by the research door in both paths (see test_writing.py —
    # "Both paths agree"). The old probe also fed the two paths
    # different switch states — the CLI half got this file's
    # hand-made ON (network on) while the GUI half reads the live
    # switches file (network off) — and the do-channel's research
    # refusal follows whichever switches it was given, so the two
    # halves answered differently. In production both halves read
    # the same file, so they agree; the test must not manufacture
    # a disagreement. A genuine ordinary-chat turn falls through
    # in both.
    assert mainmod._handle_command_turn(
        "What is the meaning of life?", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON)) is None
    assert _gui_turn(tmp_path, "What is the meaning of life?") is None
