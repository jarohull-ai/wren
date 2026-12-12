"""The talk-path fallback layer for Wren PC (Nov 15, 2026,
Stage 2) — the pieces both talk paths (main.py, gui/chat.py)
share, so the two copies cannot drift apart.

- YES_PHRASES / NO_PHRASES: the answers to a confirming
  question ("Did you mean ...?"). Only whole-turn answers
  count — "yes, open Chrome" is a new turn, not a yes.
- fuzzy_fallback(text, run, base): what runs when no
  deterministic door claimed the turn. Two layers, cheapest
  first (the research cascade, in deterministic form):
  1. Garbled proactive phrase: find_phrase_fuzzy over the
     proactive phrases. Distance 1 acts at once ("tock
     more" -> "talk more"); distance 2 asks first and
     stores the question in the dialogue state, so a "yes"
     next turn runs it.
  2. Paraphrase: score_paraphrase over the authored intents
     (plus her taught aliases). The "act" band acts at once;
     the "confirm" band asks first, same as above.
  ``run`` is a callable taking a canonical command and
  returning its reply (or None). The fallback returns
  (reply, acted_text): acted_text is the canonical that ran,
  or None when the fallback only asked a question — an ask
  is not an action, so the caller records nothing for it.
  Never raises.
"""

# Whole-turn answers to "Did you mean ...?" — kept tight
# on purpose: "yeah, do that" is a new turn, not a yes.
YES_PHRASES = (
    "yes", "yeah", "yep", "yes please", "please yes",
    "go ahead", "do it", "that's right", "that's it",
    "correct", "you got it",
)
NO_PHRASES = (
    "no", "nope", "no thanks", "not that", "no, not that",
    "wrong", "that's wrong", "not what i meant",
)


def fuzzy_fallback(text, run, base=None):
    """The fallback for a turn no door claimed. Returns
    (reply, acted_text_or_None). Never raises."""
    try:
        from tools import dialogue_state as _ds
        from tools import paraphrase as _para
        from tools import phrase_match as _pm
        from tools import proactive_state as _ps
        # 1. Garbled proactive phrase ("tock more").
        found = _pm.find_phrase_fuzzy(
            text, _ps.all_proactive_phrases(), topic_guard=True)
        if found is not None:
            phrase, _s, _e, dist = found
            canon = _ps.canonical_for_phrase(phrase)
            if canon is None:
                return None, None
            if dist <= 1:
                reply = run(canon)
                if reply is None:
                    return None, None
                return reply, canon
            _ds.set_pending(
                "fuzzy", "Did you mean %r?" % phrase, canon,
                heard=text or "", base=base)
            return "Did you mean %r?" % phrase, None
        # 2. Garbled switch name ("turn on voic"). The flip
        # door itself only matches exact names, so a garbled
        # name falls through to here. The vocabulary is
        # closed (the switch list), distance 1 acts at once,
        # distance 2 asks first. A corrected turn that names
        # a never-flippable switch still hits the flip door's
        # plain refusal — nothing is flipped by guessing.
        from tools import switch_flip as _flip
        _clean = _pm.strip_politeness_keep_case(text or "")
        _fm = _flip._FLIP_RE.search(_clean)
        if _fm is not None and not _pm.negated_before(
                _clean, _fm.start()):
            _name_text = _clean[_fm.end():].strip(
                " \t,;:.").strip()
            if _name_text:
                _names = set()
                for _k, _l in _flip._switch_entries():
                    _names |= _flip._match_names(_k, _l)
                _found = _pm.find_phrase_fuzzy(
                    _name_text, sorted(_names), topic_guard=False)
                if _found is not None:
                    _phrase, _s2, _e2, _dist = _found
                    _corrected = (_clean[:_fm.end()] + " " +
                                  _phrase).strip()
                    if _dist <= 1:
                        _reply = run(_corrected)
                        if _reply is None:
                            return None, None
                        return _reply, _corrected
                    _ds.set_pending(
                        "fuzzy",
                        "Did you mean %r?" % _corrected,
                        _corrected, heard=text or "", base=base)
                    return "Did you mean %r?" % _corrected, None
        # 3. Paraphrase of a known intent.
        scored = _para.score_paraphrase(text, base=base)
        if scored is not None:
            canon, _score, _margin, band = scored
            if band == "act":
                reply = run(canon)
                if reply is None:
                    return None, None
                return reply, canon
            _ds.set_pending(
                "paraphrase", "Did you mean %r?" % canon, canon,
                heard=text or "", base=base)
            return "Did you mean %r?" % canon, None
        return None, None
    except Exception:
        return None, None
