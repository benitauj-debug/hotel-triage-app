from triage import ai


def test_parses_clean_json():
    out = ai.parse_classification('{"intent": "refund", "confidence": 0.93, "booking_ref": "BK1", "summary": "Double charge"}')
    assert out["intent"] == "refund"
    assert out["confidence"] == 0.93
    assert out["booking_ref"] == "BK1"


def test_parses_json_wrapped_in_text():
    out = ai.parse_classification('Sure! {"intent": "faq", "confidence": 0.8, "summary": "Breakfast"} Thanks')
    assert out["intent"] == "faq"


def test_unknown_intent_becomes_other():
    assert ai.parse_classification('{"intent": "give_free_money", "confidence": 1}')["intent"] == "other"


def test_confidence_is_clamped():
    assert ai.parse_classification('{"intent": "faq", "confidence": 7}')["confidence"] == 1.0
    assert ai.parse_classification('{"intent": "faq", "confidence": "high"}')["confidence"] == 0.0


def test_garbage_falls_back_to_safe_default():
    out = ai.parse_classification("I am not JSON at all")
    assert out == {**out, "intent": "other", "confidence": 0.0}
