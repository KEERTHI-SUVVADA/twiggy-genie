"""Small, conservative food vocabulary. Translations never produce approval."""

import re
import unicodedata

from backend.contracts import food_spelling
from backend.genie.client import TurnError
from backend.genie.intent import YES, clean, quantity

WORDS = {
    "veg": "शाकाहारी वेज శాఖాహారం శాఖాహార వెజ్ shakahari",
    "jain": "जैन జైన్",
    "nonveg": "मांसाहारी नॉनवेज నాన్‌వెజ్ నాన్వెజ్",
    "eggetarian": "एगेटेरियन ఎగిటేరియన్",
    "biryani": "बिरयानी బిర్యానీ",
    "dosa": "डोसा दोसा దోసె దోస",
    "masala": "मसाला మసాలా",
    "mysore": "मैसूर మైసూర్",
    "paneer": "पनीर పనీర్",
    "rice": "चावल అన్నం",
    "idli": "इडली ఇడ్లీ",
    "chinese": "चाइनीज చైనీస్",
    "spicy": "तीखा तीखी मसालेदार కారం స్పైసీ teekha teekhi tikha kaaram",
    "mild": "हल्का తక్కువకారం",
    "dinner": "डिनर భోజనం డిన్నర్",
    "lunch": "लंच లంచ్",
    "breakfast": "नाश्ता అల్పాహారం",
    "meal": "खाना భోజనము khana",
    "dessert": "मिठाई मीठा తీపి స్వీట్ meetha mithai",
    "side": "स्टार्टर స్టార్టర్",
    "people": "लोग लोगों మంది log logon mandi",
    "1": "एक ఒక ek okati",
    "2": "दो రెండు do rendu",
    "3": "तीन మూడు teen moodu",
    "4": "चार నాలుగు chaar nalugu",
    "5": "पांच ఐదు paanch",
    "6": "छह ఆరు chhe",
    "rupees": "रुपये रुपए रुपया రూపాయలు రూపాయల రూపాయల్లో rupaye rupee rs",
    "within": "अंदर भीतर లోపు andar lopu tak तक",
    "minutes": "मिनट నిమిషాలు నిమిషాల minute min",
    "peanut": "मूंगफली मूँगफली వేరుశెనగ పల్లీలు moongfali mungfali palli",
    "dairy": "दूध పాలు doodh",
    "egg": "अंडा अंडे గుడ్డు anda",
    "soy": "सोया సోయా",
    "gluten": "ग्लूटेन గ్లూటెన్",
    "tree_nut": "काजू జీడిపప్పు",
    "shellfish": "झींगा రొయ్యలు",
    "exclude": "बिना नहीं एलर्जी లేకుండా వద్దు అలెర్జీ bina nahi lekunda vaddu",
    "order": "ऑर्डर ఆర్డర్ dena देना",
    "show": "दिखाओ చూపించు dikhao chupinchu",
    "": "मुझे चाहिए के की का में लिए करो है से और को मुझे నాకు కావాలి లో తో చేయి మరియు mujhe chahie chaiye chahiye karna करना चाहिये naaku naku kavali kaavali ke ki ka mein me karo hai se lo tho aur",
}
LEX = {w: key for key, words in WORDS.items() for w in words.split()}
ALL = {"peanut", "egg", "dairy", "soy", "gluten", "tree_nut", "shellfish"}
ASK = "Please restate the dish, budget and any restrictions. No change was made."


# A full reply grammar. Never translate a selection into checkout consent.
def selection(text):
    t = " ".join(clean(text).replace("’", "'").strip("।").replace(",", " ").split())
    lead = re.match(
        r"^(?:yes|ok(?:ay)?|sure|haan?|han|thik hai|theek hai|हाँ|ठीक है|అవును|సరే|avunu|sare)(?: |$)",
        t,
    )
    if lead:
        t = t[lead.end() :]
        if t in {"", "please"}:
            return (None, None)
    t = t.removesuffix(" please")
    verb = re.match(
        r"^(?:i'll take|i want|let's go with|get me|choose|add|order|make|ఆర్డర్)(?: |$)",
        t,
    )
    if verb:
        t = t[verb.end() :]
    ordinal = re.fullmatch(r"(?:the )?(first|second|third|[123])(?: one)?", t)
    if ordinal and not (verb and verb[0].startswith("make ")):
        return ({"first": 1, "second": 2, "third": 3}.get(ordinal[1], ordinal[1]), None)
    count = re.fullmatch(r"(?:it |that )?(\d+|one|two|three|do|दो)(?: order karo)?", t)
    if count and (lead or verb):
        return (None, quantity("add " + LEX.get(count[1], count[1])))
    if (
        verb
        and (lead or t or verb[0].strip() in {"order", "add"})
        and t in {"", "karo", "cheyyi", "చేయండి"}
        or re.fullmatch(
            r"go ahead|that sounds good|(?:it|that|this)(?: one)?(?: to (?:my )?cart)?|(?:wahi|isko|यही|అదే|ade) (?:chahiye|chaiye|चाहिए|కావాలి|kavali|cart mein add karo)",
            t,
        )
    ):
        return (None, None)
    return None


def normalize(text, locale, voice):
    t = clean(text)
    if selection(t):
        return t, locale
    t = re.sub(r"^(?:ok(?:ay)?|yes|sure),? +(?=(?:order|show|find|add|get me) )", "", t)
    t = food_spelling(t)
    if t.startswith("remember "):
        return "@memory", locale
    if t.startswith("hindi mein batao "):
        locale = "hi-IN"
        t = t.removeprefix("hindi mein batao ")
    if t in {"telugu lo explain cheyyi", "hindi mein batao", "which meal is cheaper"}:
        return "@explain", (
            "te-IN"
            if t.startswith("telugu")
            else "hi-IN"
            if t.startswith("hindi")
            else locale
        )
    if t in YES and clean(text) != t:
        raise TurnError(ASK)
    if not re.search(
        r"[\u0900-\u097f\u0c00-\u0c7f]|\b(mujhe|chahiye|chaiye|chahie|dena|tak|karna|na?aku|kava+li|lopu|andar|bina|lekunda|vaddu|moongfali|shakahari|teekha|mandi|dikhao|nahi)\b",
        t,
    ):
        return t, locale
    t = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in t)
    if re.search(r"\d[.,]\d", t):
        raise TurnError(ASK)
    for phrase, replacement in {
        "दक्षिण भारतीय": "south indian",
        "दक्षिण भारत": "south indian",
        "దక్షిణ భారత": "south indian",
        "उत्तर भारतीय": "north indian",
        "ఉత్తర భారత": "north indian",
        "कम तीखा": "mild",
        "తక్కువ కారం": "mild",
        "रात का खाना": "dinner",
        "के अंदर": "within",
        "के लिए": "",
        "से कम": "under",
    }.items():
        t = t.replace(phrase, replacement)
    tokens = [
        LEX.get(x, x) for x in re.sub(r"[,.!?।]", " ", t.replace("₹", " ₹ ")).split()
    ]
    t = " ".join(x for x in tokens if x)
    if not t.isascii() and not t.replace("₹", "").isascii():
        raise TurnError(ASK)
    caps = []

    def amount(m):
        unit = " minutes" if m[3] == "minutes" else ""
        caps.append(("under " if "under" in m[0] else "within ") + m[2] + unit)
        return " "

    t = re.sub(
        r"(?:(under|within|₹)\s*)?(\d+)\s*(rupees|minutes)?\s*(?:within|under)?",
        lambda m: (
            amount(m)
            if m[1] or m[3] or m[0].strip().endswith(("within", "under"))
            else m[0]
        ),
        t,
    )
    words = t.split()
    exclusions = [w.rstrip("s") for w in words if w.rstrip("s") in ALL]
    if any(
        w in words for w in ["exclude", "without", "no", "allergy", "allergic", "avoid"]
    ):
        if not exclusions:
            raise TurnError(ASK)
        caps.append("without " + " and ".join(exclusions))
    elif exclusions:
        raise TurnError(ASK)
    allowed = {
        "veg",
        "vegetarian",
        "jain",
        "nonveg",
        "eggetarian",
        "biryani",
        "dosa",
        "masala",
        "mysore",
        "paneer",
        "rice",
        "idli",
        "chinese",
        "spicy",
        "mild",
        "dinner",
        "lunch",
        "breakfast",
        "meal",
        "dessert",
        "side",
        "people",
        "south",
        "north",
        "indian",
        "street",
        "food",
        "healthy",
        "seafood",
        "order",
        "show",
        "find",
        "plan",
        "suggest",
        "for",
        "and",
        "without",
        "no",
        "exclude",
        "allergy",
        "allergic",
        "avoid",
        "to",
        "please",
    }
    if any(
        w not in allowed and not w.isdigit() and w.rstrip("s") not in ALL for w in words
    ):
        raise TurnError(ASK)
    digits = [w for w in words if w.isdigit()]
    if len(digits) > 1 or ("people" in words and not digits):
        raise TurnError(ASK)
    meal = any(
        w in words for w in ("meal", "dinner", "lunch", "breakfast", "people", "side")
    )
    body = [
        w
        for w in words
        if w.rstrip("s") not in ALL
        and w
        not in [
            "order",
            "show",
            "find",
            "plan",
            "suggest",
            "for",
            "and",
            "without",
            "no",
            "exclude",
            "allergy",
            "allergic",
            "avoid",
            "to",
            "please",
            "people",
        ]
        and not w.isdigit()
    ]
    if {"mild", "spicy"} <= set(body) or (
        "nonveg" in body and set(body) & {"veg", "jain", "vegetarian", "eggetarian"}
    ):
        raise TurnError(ASK)
    if not body:
        raise TurnError(ASK)
    prefix = "plan meal" if meal else "order" if "order" in words else "show"
    if digits:
        if meal:
            body.extend(["for", digits[0], "people"])
        else:
            prefix += " " + digits[0]
    return " ".join([prefix, *body, *caps]), locale


def describe(state, locale):
    options = state.get("plans") or state.get("options") or []
    if not options:
        raise TurnError(ASK)
    costs = [
        x["total"]
        if "total" in x
        else x["match"]["price"] * state.get("selection_count", 1)
        for x in options
    ]
    i = costs.index(min(costs))
    return {
        "hi-IN": "दिखाए गए विकल्पों में सबसे कम कीमत",
        "te-IN": "చూపిన వాటిలో తక్కువ ధర",
        "en-IN": "Lowest displayed price",
    }[locale] + f" · #{i + 1} · ₹{costs[i]}"


def localize(reply, locale, events):
    if locale == "en-IN":
        return reply

    def say(h, t):
        return h if locale == "hi-IN" else t

    data = {e["name"]: e["data"] for e in events}
    if "order_placed" in data:
        return (
            say("ऑर्डर हो गया", "ఆర్డర్ పూర్తయింది") + f" · ₹{data['order_placed']['total']}"
        )
    if "preview" in data:
        p = data["preview"]
        return f"₹{p['cart']['total']} · " + (
            say("दूसरी पुष्टि ज़रूरी है।", "రెండవ నిర్ధారణ అవసరం.")
            if data["confirmation_required"]["stage"] == 2
            else say("ऑर्डर जाँचें और बटन से पुष्टि करें।", "ఆర్డర్ చూసి బటన్‌తో నిర్ధారించండి.")
        )
    if "order_status" in data:
        return say("ऑर्डर की स्थिति", "ఆర్డర్ స్థితి") + " · " + data["order_status"]["status"]
    if reply == ASK:
        return say(
            "कृपया व्यंजन, बजट और परहेज़ स्पष्ट करें।", "వంటకం, బడ్జెట్, ఆహార పరిమితులు స్పష్టంగా చెప్పండి."
        )
    if "alternative" in data:
        return (
            say(
                "मूल अनुरोध पूरा नहीं हुआ। विकल्प जाँचें।",
                "అసలు అభ్యర్థన సరిపోలలేదు. ప్రత్యామ్నాయాలు చూడండి.",
            )
            + " "
            + reply
        )
    for key in ("plans", "choices", "comparison"):
        if data.get(key):
            x = data[key][0]
            price = (
                x["total"]
                if key == "plans"
                else x["match"]["price"]
                if key == "choices"
                else x["price"]
            )
            return (
                say("विकल्प देखें। पहले विकल्प की कीमत", "ఎంపికలు చూడండి. మొదటి ఎంపిక ధర")
                + f" ₹{price}. "
                + say("कौन सा चाहिए?", "ఏది కావాలి?")
            )
    return say("कृपया जाँचें।", "దయచేసి పరిశీలించండి.") + " " + reply
