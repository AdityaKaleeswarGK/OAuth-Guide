import pytest

from oauth_guide.guide import Gate, Gates, clean_citations, cited_notes, majority, proven_gates, slugify, verdict_for

NAMES = list(Gates.model_fields)


def gates(**answers):
    return Gates(**{n: Gate(answer=answers.get(n, "unknown"), notes=[1]) for n in NAMES})


@pytest.mark.parametrize(
    "answers, verdict",
    [
        ({"supports_oauth": "no"}, "No OAuth found"),
        ({"supports_oauth": "yes", "blocked_for_new_company": "yes", "security_assessment": "yes"}, "Probably blocked"),
        ({"supports_oauth": "yes", "security_assessment": "yes", "review_before_customers": "yes"}, "Long approval"),
        ({"supports_oauth": "yes", "self_serve": "yes", "review_before_customers": "yes"}, "Build now, approval later"),
        ({"supports_oauth": "yes", "self_serve": "yes"}, "No review found"),
        ({"supports_oauth": "yes", "review_before_customers": "no"}, "Ready today"),
        ({"supports_oauth": "yes"}, "Not enough evidence"),
        ({}, "Not enough evidence"),
    ],
)
def test_verdict_rules(answers, verdict):
    assert verdict_for(gates(**answers)) == verdict


def test_answers_without_real_notes_do_not_count():
    assert proven_gates(gates(supports_oauth="yes"), {1}).supports_oauth.answer == "yes"
    assert proven_gates(gates(supports_oauth="yes"), {2, 3}).supports_oauth.answer == "unknown"


def test_citations():
    assert cited_notes("a [3] b [3, 7] c [x]") == [3, 7]
    assert clean_citations("a [3, 99] b [99]", {3}) == "a [3] b "


def test_slugs_are_safe_for_addresses_and_file_names():
    assert slugify("Zoho CRM™ / Books") == "zoho-crm-books"
    assert slugify("../../etc") == "etc"
    assert slugify("日本") == "app"


def test_the_verdict_follows_the_majority():
    def vote(answer, note):
        return Gates(**{name: Gate(answer=answer, notes=[note]) for name in Gates.model_fields})

    won = majority([vote("yes", 1), vote("no", 2), vote("yes", 3)]).security_assessment
    assert won.answer == "yes" and won.notes == [1, 3]
    assert majority([vote("yes", 1), vote("no", 2), vote("unknown", 3)]).self_serve.answer == "unknown"
