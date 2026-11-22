import pytest

from codeforge import IntentKind, parse_intent


@pytest.mark.parametrize(
    ("utterance", "topic"),
    [
        ("Bujji write a code on text to speach", "text to speach"),
        ("Hey Bujji, write python code for a todo list manager", "a todo list manager"),
        ("bujji please create a program to download youtube videos", "download youtube videos"),
        ("write a professional code on web scraping in python", "web scraping"),
        ("Can you build a CLI tool for renaming files?", "renaming files"),
        ("open vs code and write a code on a calculator", "a calculator"),
    ],
)
def test_write_extracts_topic(utterance: str, topic: str) -> None:
    intent = parse_intent(utterance)
    assert intent.kind is IntentKind.WRITE
    assert intent.topic == topic


def test_write_without_topic_is_still_write() -> None:
    intent = parse_intent("Bujji write a code")
    assert intent.kind is IntentKind.WRITE
    assert intent.topic == ""


@pytest.mark.parametrize(
    ("utterance", "kind"),
    [
        ("Bujji run the code", IntentKind.RUN),
        ("run it", IntentKind.RUN),
        ("execute the program", IntentKind.RUN),
        ("Bujji test the code", IntentKind.TEST),
        ("test it", IntentKind.TEST),
        ("run the tests", IntentKind.TEST),
        ("fix the error", IntentKind.FIX),
        ("bujji fix it", IntentKind.FIX),
        ("set up the environment", IntentKind.SETUP),
        ("install the dependencies", IntentKind.SETUP),
        ("confirm install", IntentKind.CONFIRM),
        ("yes go ahead", IntentKind.CONFIRM),
        ("open the project in vs code", IntentKind.OPEN),
        ("what's the weather", IntentKind.UNKNOWN),
        ("", IntentKind.UNKNOWN),
    ],
)
def test_command_intents(utterance: str, kind: IntentKind) -> None:
    assert parse_intent(utterance).kind is kind


def test_writing_a_test_runner_is_a_write_not_a_test() -> None:
    assert parse_intent("write a program to run the tests of my app").kind is IntentKind.WRITE
