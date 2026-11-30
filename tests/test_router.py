# covers: F4, P1
"""Rule-based intent router (F4)."""

import pytest

from veda.agent.router import extract_path, route


@pytest.mark.parametrize("text,intent", [
    ("what's eating my disk?", "disk_usage"),
    ("What is taking up space on my laptop", "disk_usage"),
    ("disk usage", "disk_usage"),
    ("show me the biggest files", "largest_files"),
    ("clean junk", "clean_junk"),
    ("please clear temp files", "clean_junk"),
    ("free up some space", "clean_junk"),
    ("any junk on my pc?", "find_junk"),
    ("show removable files", "find_junk"),
    ("find duplicates", "find_duplicates"),
    ("old files I haven't touched", "find_old_files"),
    ("check disk health", "disk_health"),
    ("smart status", "disk_health"),
    ("how hot is my cpu", "temperatures"),
    ("startup apps", "startup_apps"),
    ("top processes", "top_processes"),
    ("what's using my ram?", "top_processes"),
    ("kill notepad", "kill_process"),
    ("end task chrome.exe", "kill_process"),
    ("system health", "system_health"),
    ("how is my pc doing", "system_health"),
    ("How was my computer doing?", "system_health"),  # real Whisper output for "How is my computer doing?"
    ("how's the laptop", "system_health"),
    ("what is eating my disc?", "disk_usage"),  # Whisper small spells it "disc"
    ("how much free space do I have", "disk_usage"),
    ("What's eating my dish?", "disk_usage"),  # quiet-mic mishearings measured with Whisper
    ("please clean jump", "clean_junk"),
    ("battery?", "system_health"),
    ("yes, do it", "confirm"),
    ("go ahead", "confirm"),
    ("confirm again", "confirm_again"),
    ("yes really", "confirm_again"),
    ("no", "cancel"),
    ("cancel that", "cancel"),
    ("undo that", "undo"),
    ("help", "help"),
])
def test_phrases_map_to_intents(text, intent):
    assert route(text).name == intent


@pytest.mark.parametrize("text", ["", "   ", "write me a poem about rain", "who won the match yesterday"])
def test_unmatched_goes_to_llm(text):
    assert route(text) is None


def test_long_sentence_starting_with_ok_is_not_an_approval():
    assert route("ok so what's eating my disk on this machine today?").name == "disk_usage"


def test_arguments_are_extracted():
    assert route("what's eating my D drive").args == {"path": "D:\\"}
    assert route(r"largest files in C:\Users\me\Videos").args == {"path": r"C:\Users\me\Videos"}
    assert route('find duplicates in "D:\\My Photos"').args == {"path": "D:\\My Photos"}
    assert route("old files older than 90 days").args == {"days": 90}
    assert route("top processes by cpu").args == {"sort": "cpu"}
    assert route("kill process notepad.exe").args == {"target": "notepad.exe"}
    assert route("kill 1234").args == {"target": "1234"}


def test_extract_path_variants():
    assert extract_path("scan drive e") == "E:\\"
    assert extract_path("what about d:") == "D:\\"
    assert extract_path("no path here") is None


@pytest.mark.parametrize("text", ["mute yourself", "Just mute yourself currently because I'm working", "mute",
                                  "please mute", "mute the mic", "go mute", "turn off the microphone"])
def test_mute_phrases(text):
    intent = route(text)
    assert intent and intent.name == "smalltalk" and intent.args == {"kind": "mute"}


@pytest.mark.parametrize("text", ["unmute", "what is mute", "mutex"])
def test_mute_phrases_do_not_overmatch(text):
    intent = route(text)
    assert not (intent and intent.args.get("kind") == "mute")
