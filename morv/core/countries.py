"""One canonical Arabic name per country, with the Arabic and English spellings a shop writes it by."""
from morv.core.text import norm_ar

# canonical name -> other spellings (demonyms, English, common typing variants). Brand country and
# manufacturing country are different facts: this module only says whether two texts name the same country.
_ALIASES = {
    "الصين": ("صين", "صيني", "صينية", "china", "chinese", "prc"),
    "تايلاند": ("تيلاند", "تايلند", "تايلندا", "تايلاندا", "تايلاندي", "تايلندي", "تايلاندية", "تايلندية", "thailand", "thai"),
    "تركيا": ("türkiye", "turkiye", "تركي", "تركية", "turkey", "turkiye", "turkish"),
    "مصر": ("مصري", "مصرية", "egypt", "egyptian"),
    "اليابان": ("ياباني", "يابانية", "japan", "japanese"),
    # In the shop's supplier offers, unqualified Korea means South Korea by owner decision.
    "كوريا الجنوبية": ("كوريا", "كوري", "كورية", "korea", "korean", "كوري جنوبي", "كورية جنوبية",
                       "south korea", "south korean", "republic of korea"),
    "كوريا الشمالية": ("كوري شمالي", "كورية شمالية", "north korea", "north korean",
                       "democratic people's republic of korea"),
    "إندونيسيا": ("اندونيسيا", "اندونيسي", "اندونيسية", "indonesia", "indonesian"),
    "فيتنام": ("فيتنامي", "فيتنامية", "vietnam", "viet nam", "vietnamese"),
    "الهند": ("هندي", "هندية", "india", "indian"),
    "ألمانيا": ("المانيا", "الماني", "المانية", "germany", "german"),
    "فرنسا": ("فرنساوي", "فرنسي", "فرنسية", "france", "french"),
    "إيطاليا": ("ايطاليا", "ايطالي", "ايطالية", "italy", "italian"),
    "إسبانيا": ("اسبانيا", "اسباني", "اسبانية", "spain", "spanish"),
    "الولايات المتحدة": ("امريكا", "امريكي", "امريكاني", "امريكية", "اميركا", "الولايات المتحدة الامريكية", "usa", "us", "america",
                         "united states", "american"),
    "ماليزيا": ("ماليزي", "ماليزية", "malaysia", "malaysian"),
    "تايوان": ("تايواني", "تايوانية", "taiwan", "taiwanese"),
    "المجر": ("مجري", "هنغاريا", "هنجاريا", "hungary", "hungarian"),
    "بولندا": ("بولندي", "poland", "polish"),
    "رومانيا": ("روماني", "romania", "romanian"),
    "المملكة المتحدة": ("england", "بريطانيا", "بريطاني", "انجلترا", "uk", "united kingdom", "britain", "british"),
    "السعودية": ("سعودي", "المملكة العربية السعودية", "saudi arabia", "saudi"),
    "الإمارات": ("الامارات", "اماراتي", "الامارات العربية المتحدة", "uae", "emirates"),
    "المكسيك": ("مكسيكي", "mexico", "mexican"),
    "باكستان": ("باكستاني", "pakistan", "pakistani"),
    "سريلانكا": ("سري لانكا", "sri lanka"),
    "فنلندا": ("فنلندي", "finland", "finnish"),
    "الجزائر": ("جزائري", "algeria", "algerian"),
}



def _build() -> dict:
    table = {}
    for canonical, aliases in _ALIASES.items():
        for name in (canonical, *aliases):
            table[norm_ar(name)] = canonical
    return table


_TABLE = _build()
_AMBIGUOUS = {"us", "uk", "prc"}        # English words or codes that could mean something else


def canonical(text: str) -> str:
    """The canonical Arabic country name of a written country, or its normalised text when unknown."""
    key = norm_ar(text)
    if not key:
        return ""
    if key in _TABLE:
        return _TABLE[key]
    if key.startswith("ال") and key[2:] in _TABLE:  # drop the leading definite article
        return _TABLE[key[2:]]
    return key


def same(first: str, second: str) -> bool:
    """True when both texts are filled and name the same country in any listed spelling."""
    one, two = canonical(first), canonical(second)
    return bool(one) and one == two


def detectable() -> dict:
    """Recognisable offer spellings, with their definite forms; ambiguous Latin codes are left out."""
    found = {key: country for key, country in _TABLE.items() if key not in _AMBIGUOUS}
    for key, country in tuple(found.items()):
        if "\u0600" <= key[0] <= "\u06ff" and not key.startswith("ال"):
            found.setdefault(f"ال{key}", country)
    return found
