import pytest


@pytest.mark.parametrize(
    "text,expected",
    [
        ("mujhe ek veg dosa chahie", "show 1 veg dosa"),
        ("mujhe ek veg dosa chahiye", "show 1 veg dosa"),
        ("mujhe ek veg dosa chaiye", "show 1 veg dosa"),
        ("mujhe dosa chahiye", "show dosa"),
        ("mujhe ek dosa order karna hai", "order 1 dosa"),
        ("ek masala dosa dena", "order 1 masala dosa"),
        ("mujhe do dosa chahiye", "show 2 dosa"),
        ("mujhe 300 rupees ke andar dosa chahiye", "show dosa within 300"),
        ("mujhe 500 rupaye tak veg dosa chahiye", "show veg dosa within 500"),
        ("mujhe spicy biryani chahiye", "show spicy biryani"),
        ("मुझे एक वेज डोसा चाहिए", "show 1 veg dosa"),
        ("मुझे दो मसाला डोसा चाहिए", "show 2 masala dosa"),
        ("मुझे ५०० रुपये के अंदर वेज डोसा चाहिए", "show veg dosa within 500"),
        ("mujhe jain dosa bina peanut", "show jain dosa without peanut"),
    ],
)
def test_request(text, expected):
    from backend.genie.language import normalize

    assert normalize(text, "hi-IN", True)[0] == expected
