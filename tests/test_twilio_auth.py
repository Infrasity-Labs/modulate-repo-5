from call_router.twilio_auth import compute_signature, make_stream_token, valid_signature, valid_stream_token

# The worked example from Twilio's request validation docs.
DOC_URL = "https://mycompany.com/myapp.php?foo=1&bar=2"
DOC_PARAMS = {
    "CallSid": "CA1234567890ABCDE",
    "Caller": "+14158675310",
    "Digits": "1234",
    "From": "+14158675310",
    "To": "+18005551212",
}


def test_matches_twilio_documented_example():
    assert compute_signature("12345", DOC_URL, DOC_PARAMS) == "GvWf1cFY/Q7PnoempGyD5oXAezc="


def test_signature_rejects_changed_params_url_and_token():
    sig = compute_signature("12345", DOC_URL, DOC_PARAMS)
    assert valid_signature("12345", DOC_URL, DOC_PARAMS, sig)
    assert not valid_signature("12345", DOC_URL, {**DOC_PARAMS, "Digits": "9999"}, sig)
    assert not valid_signature("12345", DOC_URL + "&x=1", DOC_PARAMS, sig)
    assert not valid_signature("other", DOC_URL, DOC_PARAMS, sig)
    assert not valid_signature("12345", DOC_URL, DOC_PARAMS, "")


def test_stream_token_is_bound_to_call_and_expires():
    token = make_stream_token("secret", "CA1", ttl_s=60, now=1000)
    assert valid_stream_token("secret", "CA1", token, now=1059)
    assert not valid_stream_token("secret", "CA2", token, now=1000)
    assert not valid_stream_token("other", "CA1", token, now=1000)
    assert not valid_stream_token("secret", "CA1", token, now=1061)


def test_malformed_stream_tokens_are_rejected():
    for token in ("", "abc", "123.", ".abc", "x.y", None):
        assert not valid_stream_token("secret", "CA1", token or "", now=0)
