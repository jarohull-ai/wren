"""Tests for tools/phrase_match.py — the forgiving plain-word
matcher (Nov 14, 2026). Bunny's sentences must land; negations
and topic-chat must not."""

from tools import phrase_match as pm

TALK = ("talk more", "i want to talk more", "chat with me",
        "keep talking", "talk to me more", "be more chatty")


def test_bunny_talk_more_mid_turn():
    assert pm.find_phrase(
        "talk to me more don't be so quiet", TALK,
        topic_guard=True)[0] == "talk to me more"


def test_bunny_talk_more_after_comma():
    assert pm.find_phrase(
        "don't be so quiet, talk to me more", TALK,
        topic_guard=True)[0] == "talk to me more"


def test_topic_chat_stays_chat():
    assert pm.find_phrase(
        "talk more about the fence", TALK,
        topic_guard=True) is None
    assert pm.find_phrase(
        "talk to me more about the fence", TALK,
        topic_guard=True) is None


def test_negation_refuses():
    assert pm.find_phrase("don't talk more", TALK,
                          topic_guard=True) is None
    assert pm.find_phrase("never talk more", TALK,
                          topic_guard=True) is None
    assert pm.find_phrase("I'm not asking you to talk more", TALK,
                          topic_guard=True) is None
    assert pm.find_phrase("don't be quiet", ("be quiet",),
                          topic_guard=True) is None


def test_single_word_needs_clause_edge():
    assert pm.find_phrase("we have enough food", ("enough",)) is None
    assert pm.find_phrase("stop the music", ("stop",)) is None
    assert pm.find_phrase("what's next", ("next",)) is None
    assert pm.find_phrase("please stop", ("stop",))[0] == "stop"
    assert pm.find_phrase("next please", ("next",))[0] == "next"
    # "enough" keeps the old endswith behaviour when asked for:
    # "I've had enough" fires, "we have enough food" does not.
    assert pm.find_phrase("I've had enough", ("enough",),
                          single_word="final")[0] == "enough"
    assert pm.find_phrase("we have enough food", ("enough",),
                          single_word="final") is None


def test_politeness_stripped():
    assert pm.strip_politeness(
        "can you open notepad for me") == "open notepad"
    assert pm.strip_politeness(
        "please read that again please") == "read that again"
    assert pm.strip_politeness(
        "wren, talk to me more") == "talk to me more"
    # Addressing Wren by name ("wren, ...") is politeness too.


def test_match_exact_needs_whole_turn():
    assert pm.match_exact("that's right please",
                          ("that's right", "correct"))
    assert pm.match_exact("prove it", ("prove it",))
    assert not pm.match_exact(
        "yeah that's right, the fence is blue",
        ("that's right",))
    assert not pm.match_exact("stop the music", ("stop",))


def test_word_boundaries():
    # "open" never fires inside "opened"; "talk" never inside "talking".
    assert pm.find_phrase("I opened the file yesterday",
                          ("open",), single_word="anywhere") is None
    assert pm.find_phrase("we were talking about the fence",
                          ("talk",), single_word="anywhere") is None


def test_is_follow_on_bare_verb_plus_pronoun():
    # V36 (doing test, Nov 18): "run it" / "do that" after a
    # real ask is a follow-on to what just ran, not a second
    # command of its own — the split must not name it missed.
    assert pm.is_follow_on("run it")
    assert pm.is_follow_on("do that")
    assert pm.is_follow_on("try it again")
    assert pm.is_follow_on("tell me what it says")
    assert pm.is_follow_on("show me")
    assert not pm.is_follow_on("open the pod bay doors")
    assert not pm.is_follow_on("tidy the desk")
    assert not pm.is_follow_on("run the backup")
    assert not pm.is_follow_on("tell me about Sam")


def test_is_greeting():
    # Mis-routing fix (Nov 20): a greeting is a greeting even
    # with "today" in it — never a search or a task.
    for text in ("how are you today", "how are you", "hi",
                 "hello", "hello there", "good morning",
                 "hey how's it going", "how are you doing today",
                 "how are you feeling today", "what's up"):
        assert pm.is_greeting(text), text
    for text in ("how are you going to cook eggs",
                 "what's the weather today",
                 "what's up with the hurricane",
                 "what are you doing today",
                 "how are you feeling about the election"):
        assert not pm.is_greeting(text), text


def test_is_knowledge_howto():
    # Mis-routing fix (Nov 20): a knowledge "how to" asks the
    # brain to TELL something it may know — never a skill
    # request or a task. A "how to" naming a build or a
    # computer task stays a task.
    for text in ("how to cook eggs",
                 "hey can you tell me how to cook eggs?",
                 "how do I boil an egg", "how do I tie my shoes",
                 "how do I change a tire",
                 "how would I change a flat tire",
                 "how would I boil an egg",
                 "how could I change a tire",
                 "how might I boil an egg",
                 "how does a refrigerator work",
                 "how do I make pancakes",
                 "if you were going to cook eggs how would you "
                 "do it?",
                 "well if you were going to cook eggs how would "
                 "you do it?",
                 "how do I use the web search",
                 "how do I fix my sink"):
        assert pm.is_knowledge_howto(text), text
    for text in ("how do I convert pdf to text?",
                 "how do I sort my photos",
                 "how would I sort my photos",
                 "how could I sort my photos",
                 "how do I make a website",
                 "how would I make a website",
                 "how might I make a website",
                 "how do I make a video",
                 "how do I change my password",
                 "teach me how to use the Tasks screen",
                 "how are you today",
                 "what's the weather today",
                 "what's happening with the hurricane today",
                 "write a program that sorts my photos"):
        assert not pm.is_knowledge_howto(text), text


def test_is_social():
    # Mis-routing fix (Nov 20): a social / emotional question
    # is for the brain to answer as a person would — never a
    # skill request, never a web search, never a program.
    for text in ("will you be my friend?",
                 "will you be my best friend?",
                 "can you be my friend?", "are you my friend?",
                 "do you like me?", "do you love me?",
                 "are you happy?", "are you lonely?",
                 "can we talk?", "can I talk to you",
                 "I love you", "I'm sad", "I feel sad",
                 "I'm feeling lonely",
                 "tell me something nice",
                 "say something kind"):
        assert pm.is_social(text), text
    for text in ("will you remind me to call mum",
                 "can you be my alarm",
                 "do you like pizza", "I love pizza",
                 "are you able to watch my screen",
                 "are you going to the store",
                 "tell me something about the fence",
                 "how to cook eggs", "how are you today",
                 "what's happening with the hurricane today"):
        assert not pm.is_social(text), text


def test_is_plain_chat():
    # Mis-routing fix (Nov 20, round 2): plain chat the embedder
    # keeps shortlisting for actions — "what are you doing"
    # grounds at 0.275, "what did you do today" days at 0.373,
    # "I got a new job" plans at 0.403. Every one of these is
    # plain talk, never an action ask.
    for text in ("how was your day", "how was your day today",
                 "how was your day going",
                 "what did you do today",
                 "what are you doing", "what are you doing right now",
                 "what should I do today", "what should I do",
                 "what should I do about my printer",
                 "can you see me", "can you hear me",
                 "I got a new job", "I got a new job today",
                 "I got a promotion", "guess what",
                 "tell me a story", "tell me a joke",
                 "nice weather today", "nice weather tomorrow",
                 "lovely weather today", "it's nice weather today",
                 "awful weather today"):
        assert pm.is_plain_chat(text), text
    for text in ("how was your day at work",
                 "what are you doing with that file",
                 "what did you do with my file",
                 "what should we do today",
                 "can you see the screen",
                 "can you hear the music",
                 "handle my work for the day",
                 "look up the weather",
                 "how do I change a tire",
                 "weather today",
                 "what's the weather today",
                 "is the weather nice today",
                 "nice weather today, isn't it",
                 "I got a new job, remind me to call mum",
                 "I got a new job and a puppy for my birthday"):
        assert not pm.is_plain_chat(text), text


def test_is_creative_writing():
    # Mis-routing fix (Nov 20, round 2): a creative-writing ask
    # is the brain's work — "write me a poem" never gets the
    # program offer and never shortlists a plan / workbench
    # action. Writing code stays a task.
    for text in ("can you write me a poem", "write me a poem",
                 "write me a story", "compose a song for me",
                 "write a haiku about rain",
                 "write me a letter to mum",
                 "please write me a joke"):
        assert pm.is_creative_writing(text), text
    for text in ("write a program to sort my files",
                 "write a script to back up my photos",
                 "write a program that adds two numbers",
                 "make a program that adds two numbers",
                 "how to cook eggs", "how are you today",
                 "write me a shopping list"):
        assert not pm.is_creative_writing(text), text
