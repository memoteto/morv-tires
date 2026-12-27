"""One canonical Arabic name per country, with the Arabic and English spellings a shop writes it by."""
from morv.core.text import norm_ar

# canonical name -> other spellings (demonyms, English, common typing variants). Brand country and
# manufacturing country are different facts: this module only says whether two texts name the same country.
_ALIASES = {
    "الصين": ("صيني", "صينية", "china", "chinese", "prc"),
    "تايلاند": ("تايلند", "تايلندا", "تايلاندا", "تايلاندي", "تايلندي", "تايلاندية", "تايلندية", "thailand", "thai"),
    "تركيا": ("تركي", "تركية", "turkey", "turkiye", "turkish"),
    "مصر": ("مصري", "مصرية", "egypt", "egyptian"),
    "اليابان": ("ياباني", "يابانية", "japan", "japanese"),
    "كوريا الجنوبية": ("كوري جنوبي", "كورية جنوبية", "south korea", "south korean", "republic of korea"),
    # A bare "Korea" does not say which one, so it is its own country text and never equals South Korea.
    "كوريا": ("كوري", "كورية", "korea", "korean"),
    "إندونيسيا": ("اندونيسيا", "اندونيسي", "اندونيسية", "indonesia", "indonesian"),
    "فيتنام": ("فيتنامي", "فيتنامية", "vietnam", "viet nam", "vietnamese"),
    "الهند": ("هندي", "هندية", "india", "indian"),
    "ألمانيا": ("المانيا", "الماني", "المانية", "germany", "german"),
    "فرنسا": ("فرنسي", "فرنسية", "france", "french"),
    "إيطاليا": ("ايطاليا", "ايطالي", "ايطالية", "italy", "italian"),
    "إسبانيا": ("اسبانيا", "اسباني", "اسبانية", "spain", "spanish"),
    "الولايات المتحدة": ("امريكا", "امريكي", "امريكية", "اميركا", "الولايات المتحدة الامريكية", "usa", "us", "america",
                         "united states", "american"),
    "ماليزيا": ("ماليزي", "ماليزية", "malaysia", "malaysian"),
    "تايوان": ("تايواني", "تايوانية", "taiwan", "taiwanese"),
    "المجر": ("مجري", "هنغاريا", "هنجاريا", "hungary", "hungarian"),
    "بولندا": ("بولندي", "poland", "polish"),
    "رومانيا": ("روماني", "romania", "romanian"),
    "المملكة المتحدة": ("بريطانيا", "بريطاني", "انجلترا", "uk", "united kingdom", "britain", "british"),
    "السعودية": ("سعودي", "المملكة العربية السعودية", "saudi arabia", "saudi"),
    "الإمارات": ("الامارات", "اماراتي", "الامارات العربية المتحدة", "uae", "emirates"),
    "المكسيك": ("مكسيكي", "mexico", "mexican"),
    "باكستان": ("باكستاني", "pakistan", "pakistani"),
    "سريلانكا": ("سري لانكا", "sri lanka"),
    "فنلندا": ("فنلندي", "finland", "finnish"),
    "الجزائر": ("جزائري", "algeria", "algerian"),
}


# A bare "Korea" is not recognised in an offer line: it stays unresolved text for the user to settle.
_UNSPECIFIC = {"كوريا"}


def _build() -> dict:
    table = {}
    for canonical, aliases in _ALIASES.items():
        for name in (canonical, *aliases):
            table[norm_ar(name)] = canonical
    return table


_TABLE = _build()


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
    """Spellings safe to recognise inside an offer line, mapped to the canonical country.

    Short codes ("us", "uk", "uae") and an unspecific "Korea" are left out: too easily other words or unclear.
    """
    return {key: country for key, country in _TABLE.items() if len(key) > 3 and country not in _UNSPECIFIC}
