from data.http_client import backoff_seconds


def test_backoff_uses_retry_after_but_caps_it():
    assert backoff_seconds(0, None, base=1.0, cap=20.0) == 1.0
    assert backoff_seconds(1, None, base=1.0, cap=20.0) == 2.0
    assert backoff_seconds(2, None, base=1.0, cap=20.0) == 4.0
    # The old bot slept a flat 45s inside the shared loop. This caps that.
    assert backoff_seconds(0, 45, base=1.0, cap=20.0) == 20.0
    assert backoff_seconds(3, 2, base=1.0, cap=20.0) == 2.0
