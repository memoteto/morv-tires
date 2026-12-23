"""Tyre and battery brands with the countries the owner's file confirms."""
from dataclasses import dataclass

from morv.core.text import norm_ar

# Raw rows of the owner's file (kind, brand, brand country, manufacturing countries); blank means unconfirmed.
_ROWS = (
    ('tire', 'آيريس', 'الجزائر', 'الجزائر'),
    ('tire', 'أبولو', 'الهند', 'الهند (مصانع العلامة)'),
    ('tire', 'أجيت', '', ''),
    ('tire', 'أدفانس', 'الصين', ''),
    ('tire', 'أرمسترونج', 'الولايات المتحدة', 'تايلاند'),
    ('tire', 'أريسون', '', ''),
    ('tire', 'أريكسا', '', ''),
    ('tire', 'أطلس', '', 'تايلاند'),
    ('tire', 'أفانتيك', '', ''),
    ('tire', 'أكيليس', '', 'إندونيسيا'),
    ('tire', 'النصر', '', ''),
    ('tire', 'إم آر إل', '', ''),
    ('tire', 'أوتاني', 'تايلاند', 'تايلاند (مصانع العلامة)'),
    ('tire', 'أوزاكا', '', 'تركيا'),
    ('tire', 'أوستون', '', 'تايلاند'),
    ('tire', 'أوفيشن', '', 'الصين'),
    ('tire', 'أونيكس', '', 'الصين'),
    ('tire', 'إيست مان', '', ''),
    ('tire', 'إيفر جرين', '', ''),
    ('tire', 'إيولس', 'الصين', ''),
    ('tire', 'بانثر', '', ''),
    ('tire', 'باور كينج', '', 'الهند'),
    ('tire', 'براكسنت', '', 'الصين'),
    ('tire', 'برلين', '', ''),
    ('tire', 'بريدجستون', 'اليابان', 'المجر، اليابان، بولندا، تايلاند، تركيا'),
    ('tire', 'بريموس', '', 'الصين'),
    ('tire', 'برينكس', '', ''),
    ('tire', 'بلاتين', '', ''),
    ('tire', 'بلاك هوك', 'الصين', 'الصين'),
    ('tire', 'بوتو', 'الصين', 'الصين'),
    ('tire', 'بوس واي', '', 'الصين'),
    ('tire', 'بي إف جودريتش', '', 'الولايات المتحدة'),
    ('tire', 'بي إل ستون', '', 'الهند، سريلانكا'),
    ('tire', 'بي كي تي', 'الهند', 'الهند (مصانع العلامة)'),
    ('tire', 'بيتلاس', 'تركيا', 'تركيا'),
    ('tire', 'بيراميدز', 'مصر', 'مصر'),
    ('tire', 'بيريللي', 'إيطاليا', 'ألمانيا، المكسيك، المملكة المتحدة، تركيا، رومانيا، مصر'),
    ('tire', 'تاون هول', '', ''),
    ('tire', 'ترافل ستار', '', ''),
    ('tire', 'ترانسميت', 'الصين', 'الصين'),
    ('tire', 'تراينجل', 'الصين', 'الصين (مصانع العلامة)'),
    ('tire', 'تشاو يانج', 'الصين', 'تايلاند'),
    ('tire', 'تورك', '', 'الصين'),
    ('tire', 'تورنادو', '', ''),
    ('tire', 'تويو', 'اليابان', 'اليابان'),
    ('tire', 'تيجار', '', ''),
    ('tire', 'تيجريس', '', 'مصر'),
    ('tire', 'تيرا كينج', '', 'الصين'),
    ('tire', 'تيربو', '', 'باكستان'),
    ('tire', 'تيرسيلو', '', ''),
    ('tire', 'ثندرر', '', 'تايلاند'),
    ('tire', 'جود تريب', '', 'الصين'),
    ('tire', 'جود رايد', 'الصين', 'تايلاند'),
    ('tire', 'جوديير', 'الولايات المتحدة', 'ألمانيا'),
    ('tire', 'جي تي راديال', 'إندونيسيا', 'إندونيسيا'),
    ('tire', 'جي كي تاير', 'الهند', 'الهند، المكسيك (مصانع العلامة)'),
    ('tire', 'دايموند باك', '', ''),
    ('tire', 'دبل كوين', 'الصين', 'الصين، تايلاند (مصانع العلامة)'),
    ('tire', 'دنلوب', 'المملكة المتحدة', 'اليابان'),
    ('tire', 'ديستون', 'تايلاند', 'تايلاند'),
    ('tire', 'ديلنتي', 'الصين', ''),
    ('tire', 'دينامو', '', 'الصين'),
    ('tire', 'رن جولد', '', ''),
    ('tire', 'رود إكس', 'الصين', 'الصين'),
    ('tire', 'رود تراك', '', ''),
    ('tire', 'رود وينج', '', ''),
    ('tire', 'رودستون', 'كوريا الجنوبية', 'كوريا الجنوبية'),
    ('tire', 'روفيلو', '', ''),
    ('tire', 'زيتيكس', 'الإمارات', 'الصين، تايلاند'),
    ('tire', 'سان فول', '', ''),
    ('tire', 'سايرون', '', ''),
    ('tire', 'سايلون', 'الصين', 'الصين'),
    ('tire', 'سبورت تراك', '', ''),
    ('tire', 'ستار ماكس', 'تركيا', ''),
    ('tire', 'سوبر ستون', '', 'تايلاند'),
    ('tire', 'سوميتومو', 'اليابان', 'اليابان'),
    ('tire', 'سونار', '', 'تايوان'),
    ('tire', 'سيات', 'الهند (أصل إيطالي)', 'الهند'),
    ('tire', 'سيفنز', '', ''),
    ('tire', 'طرزان', '', 'تايلاند'),
    ('tire', 'فاروس', '', 'مصر'),
    ('tire', 'فايرستون', 'الولايات المتحدة', ''),
    ('tire', 'فريدشتاين', '', ''),
    ('tire', 'فورتشن', '', ''),
    ('tire', 'فورسيوم', 'إندونيسيا', ''),
    ('tire', 'فولدا', 'ألمانيا', 'ألمانيا، فرنسا'),
    ('tire', 'فيدرال', '', ''),
    ('tire', 'كريستال', '', ''),
    ('tire', 'كندا', '', ''),
    ('tire', 'كندا', 'تايوان', 'تايوان (مصانع العلامة)'),
    ('tire', 'كوبر', 'الولايات المتحدة', ''),
    ('tire', 'كورديانت', '', ''),
    ('tire', 'كومهو', 'كوريا الجنوبية', 'فيتنام، كوريا الجنوبية'),
    ('tire', 'كونتيننتال', 'ألمانيا', 'ألمانيا'),
    ('tire', 'كي ستون', '', ''),
    ('tire', 'كينكس', '', ''),
    ('tire', 'لاسا', 'تركيا', 'تركيا، فيتنام'),
    ('tire', 'لاند سبايدر', '', ''),
    ('tire', 'لاند سيل', 'الصين', ''),
    ('tire', 'لانفيجاتور', '', ''),
    ('tire', 'لاوفن', 'كوريا الجنوبية', 'كوريا الجنوبية'),
    ('tire', 'لونج لايب', '', ''),
    ('tire', 'لونج مارش', 'الصين', 'الصين'),
    ('tire', 'لياو', '', 'الصين، تايلاند'),
    ('tire', 'لينج لونج', 'الصين', 'تايلاند'),
    ('tire', 'ماتادور', '', ''),
    ('tire', 'مارشال', 'كوريا الجنوبية', ''),
    ('tire', 'ماكسيس', 'تايوان', 'تايلاند'),
    ('tire', 'مايلستون', '', ''),
    ('tire', 'مونتريال', '', ''),
    ('tire', 'ميراج', '', 'الصين'),
    ('tire', 'ميشلان', 'فرنسا', 'إسبانيا، ألمانيا، المجر، إيطاليا، بولندا، تايلاند'),
    ('tire', 'مينيل', '', ''),
    ('tire', 'ناما', '', ''),
    ('tire', 'نانكانج', 'تايوان', 'تايوان (مصانع العلامة)'),
    ('tire', 'نوكيان', 'فنلندا', 'فرنسا'),
    ('tire', 'نيبون', '', ''),
    ('tire', 'نيكسن', 'كوريا الجنوبية', 'كوريا الجنوبية'),
    ('tire', 'نيو تيرا', '', ''),
    ('tire', 'نيو جول', '', 'الهند'),
    ('tire', 'هانكوك', 'كوريا الجنوبية', 'المجر، كوريا الجنوبية'),
    ('tire', 'هاي فلاي', '', 'الصين'),
    ('tire', 'هواقينو', '', 'الصين'),
    ('tire', 'ووتر فول', '', 'تركيا'),
    ('tire', 'ويست ليك', 'الصين', 'الصين، تايلاند (مصانع العلامة)'),
    ('tire', 'ويند فورس', '', ''),
    ('tire', 'ويندا', 'الصين', 'الصين'),
    ('tire', 'يوكوهاما', 'اليابان', 'تايلاند (مصانع العلامة)'),
    ('battery', 'أبولو', '', 'تركيا'),
    ('battery', 'أديكو', '', 'مصر (مصنع العلامة)'),
    ('battery', 'أطلس بي إكس', 'كوريا الجنوبية', ''),
    ('battery', 'إكسايد', '', ''),
    ('battery', 'النسر', '', 'مصر'),
    ('battery', 'إنرجايزر', 'الولايات المتحدة', 'إسبانيا'),
    ('battery', 'أونيفا', '', ''),
    ('battery', 'إيفركرافت', '', ''),
    ('battery', 'إيه سي ديلكو', 'الولايات المتحدة', 'السعودية'),
    ('battery', 'بريستولايت', '', 'مصر'),
    ('battery', 'بلاتين', 'تركيا', 'تركيا'),
    ('battery', 'بوش', 'ألمانيا', 'إسبانيا، ألمانيا'),
    ('battery', 'بيندكس', '', 'مصر (مصنع العلامة)'),
    ('battery', 'جي تي', '', 'مصر'),
    ('battery', 'جي فورس', 'مصر', 'مصر'),
    ('battery', 'جي ماكس جولد', '', ''),
    ('battery', 'دلتا فورس', '', 'مصر (مصنع العلامة)'),
    ('battery', 'دورانا', '', 'مصر'),
    ('battery', 'ديلكر', '', 'إسبانيا'),
    ('battery', 'روكيت', 'كوريا الجنوبية', ''),
    ('battery', 'ساميكس', '', 'مصر (مصنع العلامة)'),
    ('battery', 'سمارت ماركتيلي', '', 'مصر (مصنع العلامة)'),
    ('battery', 'سوبر جولف', '', 'مصر (مصنع العلامة)'),
    ('battery', 'سوبر جي إس', '', 'مصر (مصنع العلامة)'),
    ('battery', 'سورين', '', 'تركيا'),
    ('battery', 'سوليت', 'كوريا الجنوبية', ''),
    ('battery', 'سومو', '', 'مصر (مصنع العلامة)'),
    ('battery', 'سي إس بي', 'تايوان', ''),
    ('battery', 'شيلك', 'تركيا', 'تركيا'),
    ('battery', 'فارتا', 'ألمانيا', 'إسبانيا، ألمانيا'),
    ('battery', 'فولتير', 'مصر', 'مصر'),
    ('battery', 'كلورايد', 'مصر', 'مصر'),
    ('battery', 'كومو', '', 'مصر (مصنع العلامة)'),
    ('battery', 'كينجا', '', 'مصر'),
    ('battery', 'ماركتيلي', '', 'مصر (مصنع العلامة)'),
    ('battery', 'ماستر', '', 'مصر (مصنع العلامة)'),
    ('battery', 'ماكسيس', '', 'مصر (مصنع العلامة)'),
    ('battery', 'مايلستون', '', 'مصر (مصنع العلامة)'),
    ('battery', 'موتلو', 'تركيا', 'تركيا'),
    ('battery', 'هاسك', '', 'مصر'),
    ('battery', 'هامر', '', 'مصر (مصنع العلامة)'),
    ('battery', 'هانكوك', 'كوريا الجنوبية', 'كوريا الجنوبية'),
    ('battery', 'هوجل', 'تركيا', 'تركيا، مصر'),
    ('battery', 'هيلدن', 'تركيا', 'تركيا'),
    ('battery', 'وينر', '', 'بولندا'),
    ('battery', 'يواسا', 'اليابان', 'تركيا'),
    ('battery', 'يورو تك', '', 'مصر (مصنع العلامة)'),
    ('battery', 'ييجيت أكو', 'تركيا', 'تركيا'),
)

# Latin spellings, used only to find a brand while typing; the stored brand stays as written.
_LATIN = {
    'ميشلان': 'Michelin',
    'بيريللي': 'Pirelli',
    'بريدجستون': 'Bridgestone',
    'جوديير': 'Goodyear',
    'كونتيننتال': 'Continental',
    'هانكوك': 'Hankook',
    'يوكوهاما': 'Yokohama',
    'دنلوب': 'Dunlop',
    'فايرستون': 'Firestone',
    'كومهو': 'Kumho',
    'نيكسن': 'Nexen',
    'تويو': 'Toyo',
    'سوميتومو': 'Sumitomo',
    'كوبر': 'Cooper',
    'فولدا': 'Fulda',
    'نوكيان': 'Nokian',
    'ماكسيس': 'Maxxis',
    'لاوفن': 'Laufenn',
    'مارشال': 'Marshal',
    'بي إف جودريتش': 'BFGoodrich',
    'جي تي راديال': 'GT Radial',
    'سيات': 'Ceat',
    'جي كي تاير': 'JK Tyre',
    'أبولو': 'Apollo',
    'بي كي تي': 'BKT',
    'تراينجل': 'Triangle',
    'ويندا': 'Winda',
    'لاسا': 'Lassa',
    'بيتلاس': 'Petlas',
    'كورديانت': 'Cordiant',
    'فيدرال': 'Federal',
    'ماتادور': 'Matador',
    'دبل كوين': 'Double Coin',
    'ويست ليك': 'Westlake',
    'تشاو يانج': 'Chaoyang',
    'لينج لونج': 'Linglong',
    'لونج مارش': 'Long March',
    'سايلون': 'Sailun',
    'ميراج': 'Mirage',
    'هاي فلاي': 'Hifly',
    'نانكانج': 'Nankang',
    'جود رايد': 'Goodride',
    'زيتيكس': 'Zeetex',
    'كندا': 'Kenda',
    'رودستون': 'Roadstone',
    'أرمسترونج': 'Armstrong',
    'ديستون': 'Deestone',
    'أكيليس': 'Achilles',
    'ثندرر': 'Thunderer',
    'فارتا': 'Varta',
    'بوش': 'Bosch',
    'إكسايد': 'Exide',
    'إنرجايزر': 'Energizer',
    'إيه سي ديلكو': 'ACDelco',
    'أطلس بي إكس': 'Atlas BX',
    'سوليت': 'Solite',
    'كلورايد': 'Chloride',
    'موتلو': 'Mutlu',
    'يواسا': 'Yuasa',
    'ديلكر': 'Delkor',
    'ييجيت أكو': 'Yigit Aku',
}
_SEPARATOR = "\u060c"


@dataclass(frozen=True)
class BrandEntry:
    kind: str
    brand: str
    brand_country: str      # empty when the file does not confirm it
    made_in: tuple          # manufacturing countries named by the file
    general: bool           # the file describes the brand's factories in general, not one product

    @property
    def auto_made_in(self) -> str:
        """The one country that may be filled automatically: a single, plainly confirmed one."""
        return self.made_in[0] if len(self.made_in) == 1 and not self.general else ""


def parse_countries(raw: str) -> tuple[tuple, bool]:
    """Split a manufacturing cell into countries and whether it carries a general note in brackets."""
    text = (raw or "").strip()
    general = "(" in text
    text = text.split("(")[0]
    return tuple(c.strip() for c in text.split(_SEPARATOR) if c.strip()), general


def _brand_country(raw: str) -> str:
    text = (raw or "").strip()
    return "" if "(" in text else text      # a bracketed note means the file does not state it plainly


def _merge(first: BrandEntry, second: BrandEntry) -> BrandEntry:
    """Same brand twice in the file: keep what is stated; a conflict is left unconfirmed."""
    def pick(a, b):
        return a or b if not (a and b and a != b) else ""

    made_in = first.made_in if not second.made_in or first.made_in == second.made_in else (
        second.made_in if not first.made_in else ())
    general = first.general or second.general
    return BrandEntry(first.kind, first.brand, pick(first.brand_country, second.brand_country), made_in, general)


def _build() -> dict:
    kinds = {"tire": {}, "battery": {}}
    for kind, brand, brand_country, made_in in _ROWS:
        countries, general = parse_countries(made_in)
        entry = BrandEntry(kind, brand, _brand_country(brand_country), countries, general)
        key = norm_ar(brand)
        kinds[kind][key] = _merge(kinds[kind][key], entry) if key in kinds[kind] else entry
    return kinds


_ENTRIES = _build()
_BY_ALIAS = {norm_ar(latin): norm_ar(arabic) for arabic, latin in _LATIN.items()}
_LATIN_OF = {norm_ar(arabic): norm_ar(latin) for arabic, latin in _LATIN.items()}


def find(kind: str, brand: str) -> BrandEntry | None:
    """The entry of a tyre or battery brand by its listed name or Latin spelling; none for other kinds."""
    key = norm_ar(brand)
    table = _ENTRIES.get(kind)
    if table is None or not key:
        return None
    return table.get(key) or table.get(_BY_ALIAS.get(key, ""))


def listed_name(brand: str) -> str:
    """The listed spelling of a brand written in any listed way, or empty."""
    for kind in _ENTRIES:
        if entry := find(kind, brand):
            return entry.brand
    return ""


def names(kind: str) -> tuple:
    """Listed brand names of a kind; an accessory may use any listed brand."""
    tables = [_ENTRIES[kind]] if kind in _ENTRIES else list(_ENTRIES.values())
    seen = {}
    for table in tables:
        for key, entry in table.items():
            seen.setdefault(key, entry.brand)
    return tuple(seen.values())


def countries() -> tuple:
    """Every country the file names, once, sorted."""
    found = set()
    for table in _ENTRIES.values():
        for entry in table.values():
            found.update(entry.made_in)
            if entry.brand_country:
                found.add(entry.brand_country)
    return tuple(sorted(found, key=norm_ar))


def search_key(value: str) -> str:
    """Text a brand is searched by: its own spelling plus the listed name and Latin spelling."""
    parts = [norm_ar(value)]
    for kind in _ENTRIES:
        entry = find(kind, value)
        if entry:
            listed = norm_ar(entry.brand)
            parts += [listed, _LATIN_OF.get(listed, "")]
    return " ".join(dict.fromkeys(p for p in parts if p))
