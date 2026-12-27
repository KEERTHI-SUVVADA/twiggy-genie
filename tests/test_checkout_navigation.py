"""Checkout navigation must never authorize an order."""

import pytest

from backend.genie.dialogue import checkout_request, consent
from backend.genie.intent import clean


@pytest.mark.parametrize(
    "message",
    [
        "Proceed to checkout",
        "Please continue to checkout.",
        "Can we go to checkout?",
        "Take me to the checkout, please!",
        "I'm ready to check out",
        "Let's proceed with checkout now",
        "Go to checkout",
    ],
)
def test_checkout_navigation_never_approves(message):
    assert checkout_request(clean(message))
    assert not consent(message)
