"""Tyre and battery brands with the countries the owner's catalogue documents, as suggestions."""
from dataclasses import dataclass

from morv.core.text import norm_ar

# Rows of the owner's catalogue: kind, brand, Arabic search name, proven brand country, countries documented
# for market models, countries declared worldwide (not proof for a model), suggested local factory, region.
# A blank cell means the catalogue does not state it; cells list several countries separated by a bar.
_ROWS = (
    ('battery', 'ACDelco', 'إيه سي ديلكو', '', 'السعودية', '', '', ''),
    ('battery', 'ADECO', 'أديكو', '', '', '', 'مصر', ''),
    ('battery', 'Apollo', 'أبولو', '', 'تركيا', '', '', ''),
    ('battery', 'ATLASBX', 'أطلس بي إكس', 'كوريا الجنوبية', '', '', '', ''),
    ('battery', 'Bendex', 'بيندكس', '', '', '', 'مصر', ''),
    ('battery', 'Bosch', 'بوش', '', 'إسبانيا | ألمانيا', '', '', ''),
    ('battery', 'Çelik Akü', 'شيلك', '', 'تركيا', '', '', ''),
    ('battery', 'Chloride', 'كلورايد', 'مصر', 'مصر', '', '', ''),
    ('battery', 'Como', 'كومو', '', '', '', 'مصر', ''),
    ('battery', 'CSB', 'سي إس بي', '', '', '', '', ''),
    ('battery', 'Delker', 'ديلكر', '', 'إسبانيا', '', '', ''),
    ('battery', 'Delta Force', 'دلتا فورس', '', '', '', 'مصر', ''),
    ('battery', 'Durana', 'دورانا', '', 'مصر', '', '', ''),
    ('battery', 'Energizer', 'إنرجايزر', 'الولايات المتحدة', 'إسبانيا', '', '', 'الاتحاد الأوروبي'),
    ('battery', 'Eurotech', 'يورو تك', '', '', '', 'مصر', ''),
    ('battery', 'Everkraft', 'إيفركرافت', '', '', '', '', ''),
    ('battery', 'Exide', 'إكسايد', '', '', '', '', ''),
    ('battery', 'G-FORCE', 'جي فورس', '', 'مصر', '', '', ''),
    ('battery', 'Gemax Gold', 'جي ماكس جولد', '', '', '', '', ''),
    ('battery', 'GT', 'جي تي', '', 'مصر', '', '', ''),
    ('battery', 'Hammer', 'هامر', '', '', '', 'مصر', ''),
    ('battery', 'Hankook', 'هانكوك', '', 'كوريا الجنوبية', '', '', ''),
    ('battery', 'Helden', 'هيلدن', '', 'تركيا', '', '', ''),
    ('battery', 'Hugel', 'هوجل', '', 'تركيا | مصر', '', '', ''),
    ('battery', 'Husk', 'هاسك', '', 'مصر', '', '', ''),
    ('battery', 'Kinga', 'كينجا', '', 'مصر', '', '', ''),
    ('battery', 'Marchitelli', 'ماركتيلي', '', '', '', 'مصر', ''),
    ('battery', 'Master', 'ماستر', '', '', '', 'مصر', ''),
    ('battery', 'Maxxis', 'ماكسيس', '', '', '', 'مصر', ''),
    ('battery', 'Milestone', 'مايلستون', '', '', '', 'مصر', ''),
    ('battery', 'Mutlu', 'موتلو', '', 'تركيا', '', '', ''),
    ('battery', 'NISR', 'النسر', '', 'مصر', '', '', ''),
    ('battery', 'Onyva', 'أونيفا', '', '', '', '', ''),
    ('battery', 'Platin', 'بلاتين', '', 'تركيا', '', '', ''),
    ('battery', 'Prestolite', 'بريستولايت', '', 'مصر', '', '', ''),
    ('battery', 'Rocket', 'روكيت', 'كوريا الجنوبية', '', '', '', ''),
    ('battery', 'SAMEX', 'ساميكس', '', '', '', 'مصر', ''),
    ('battery', 'Smart Marchitelli', 'سمارت ماركتيلي', '', '', '', 'مصر', ''),
    ('battery', 'Solite', 'سوليت', 'كوريا الجنوبية', '', '', '', ''),
    ('battery', 'Sorin', 'سورين', '', 'تركيا', '', '', ''),
    ('battery', 'Sumo', 'سومو', '', '', '', 'مصر', ''),
    ('battery', 'Super Golf', 'سوبر جولف', '', '', '', 'مصر', ''),
    ('battery', 'Super GS', 'سوبر جي إس', '', '', '', 'مصر', ''),
    ('battery', 'Varta', 'فارتا', '', 'إسبانيا | ألمانيا', '', '', 'الاتحاد الأوروبي'),
    ('battery', 'Volteer', 'فولتير', '', 'مصر', '', '', ''),
    ('battery', 'Winner', 'وينر', '', 'بولندا', '', '', 'الاتحاد الأوروبي'),
    ('battery', 'Yigit Aku', 'ييجيت أكو', '', 'تركيا', '', '', ''),
    ('battery', 'Yuasa', 'يواسا', '', 'تركيا', '', '', ''),
    ('tire', 'Achilles', 'أكيليس', '', 'إندونيسيا', '', '', ''),
    ('tire', 'Advance', 'أدفانس', '', '', '', '', ''),
    ('tire', 'Aeolus', 'إيولس', '', '', '', '', ''),
    ('tire', 'Agate', 'أجيت', '', '', '', '', ''),
    ('tire', 'Apollo', 'أبولو', '', '', '', '', ''),
    ('tire', 'Arexa', 'أريكسا', '', '', '', '', ''),
    ('tire', 'Arisun', 'أريسون', '', '', '', '', ''),
    ('tire', 'Armstrong', 'أرمسترونج', 'الولايات المتحدة', 'تايلاند', '', '', ''),
    ('tire', 'Atlas', 'أطلس', '', 'تايلاند', '', '', ''),
    ('tire', 'Austone', 'أوستون', '', 'تايلاند', '', '', ''),
    ('tire', 'Avantech', 'أفانتيك', '', '', '', '', ''),
    ('tire', 'Berlin', 'برلين', '', '', '', '', ''),
    ('tire', 'BFGoodrich', 'بي إف جودريتش', '', 'الولايات المتحدة', '', '', ''),
    ('tire', 'BKT', 'بي كي تي', '', '', '', '', ''),
    ('tire', 'Blackhawk', 'بلاك هوك', '', 'الصين', '', '', ''),
    ('tire', 'Bossway', 'بوس واي', '', 'الصين', '', '', ''),
    ('tire', 'BOTO', 'بوتو', '', 'الصين', '', '', ''),
    ('tire', 'Bridgestone', 'بريدجستون', 'اليابان', 'المجر | اليابان | بولندا | تايلاند | تركيا', '', '', ''),
    ('tire', 'Canada', 'كندا', '', '', '', '', ''),
    ('tire', 'CEAT', 'سيات', '', 'الهند', '', '', ''),
    ('tire', 'Chaoyang', 'تشاو يانج', 'الصين', 'تايلاند', '', '', ''),
    ('tire', 'Continental', 'كونتيننتال', 'ألمانيا', 'ألمانيا', '', '', ''),
    ('tire', 'Cooper', 'كوبر', '', '', '', '', ''),
    ('tire', 'Cordiant', 'كورديانت', '', '', '', '', ''),
    ('tire', 'Crystal', 'كريستال', '', '', '', '', ''),
    ('tire', 'Deestone', 'ديستون', '', 'تايلاند', '', '', ''),
    ('tire', 'Delinte', 'ديلنتي', '', '', '', '', ''),
    ('tire', 'Diamondback', 'دايموند باك', '', '', '', '', ''),
    ('tire', 'Double Coin', 'دبل كوين', 'الصين', '', 'الصين | تايلاند', '', ''),
    ('tire', 'Dunlop', 'دنلوب', 'المملكة المتحدة', 'اليابان', '', '', ''),
    ('tire', 'Dynamo', 'دينامو', '', 'الصين', '', '', ''),
    ('tire', 'Eastman', 'إيست مان', '', '', '', '', ''),
    ('tire', 'Evergreen', 'إيفر جرين', '', '', '', '', ''),
    ('tire', 'Faros', 'فاروس', '', 'مصر', '', '', ''),
    ('tire', 'Federal', 'فيدرال', '', '', '', '', ''),
    ('tire', 'Firestone', 'فايرستون', '', '', '', '', ''),
    ('tire', 'Forceum', 'فورسيوم', '', '', '', '', ''),
    ('tire', 'Fortune', 'فورتشن', '', '', '', '', ''),
    ('tire', 'Fulda', 'فولدا', '', 'ألمانيا | فرنسا', '', '', ''),
    ('tire', 'Goodride', 'جود رايد', '', 'تايلاند', '', '', ''),
    ('tire', 'Goodtrip', 'جود تريب', '', 'الصين', '', '', ''),
    ('tire', 'Goodyear', 'جوديير', 'الولايات المتحدة', 'ألمانيا', '', '', ''),
    ('tire', 'GT Radial', 'جي تي راديال', '', 'إندونيسيا', '', '', ''),
    ('tire', 'Hankook', 'هانكوك', 'كوريا الجنوبية', 'المجر | كوريا الجنوبية', '', '', ''),
    ('tire', 'Hifly', 'هاي فلاي', '', 'الصين', '', '', ''),
    ('tire', 'Huaqino', 'هواقينو', '', 'الصين', '', '', ''),
    ('tire', 'Iris', 'آيريس', '', 'الجزائر', '', '', ''),
    ('tire', 'JK Tyre', 'جي كي تاير', '', '', '', '', ''),
    ('tire', 'Kenda', 'كندا', '', '', '', '', ''),
    ('tire', 'Kenex', 'كينكس', '', '', '', '', ''),
    ('tire', 'Keystone', 'كي ستون', '', '', '', '', ''),
    ('tire', 'Kumho', 'كومهو', 'كوريا الجنوبية', 'فيتنام | كوريا الجنوبية', '', '', ''),
    ('tire', 'Landsail', 'لاند سيل', '', '', '', '', ''),
    ('tire', 'Landspider', 'لاند سبايدر', '', '', '', '', ''),
    ('tire', 'Lanvigator', 'لانفيجاتور', '', '', '', '', ''),
    ('tire', 'Lassa', 'لاسا', 'تركيا', 'تركيا | فيتنام', '', '', ''),
    ('tire', 'Laufenn', 'لاوفن', 'كوريا الجنوبية', 'كوريا الجنوبية', '', '', ''),
    ('tire', 'Leao', 'لياو', '', 'الصين | تايلاند', '', '', ''),
    ('tire', 'Linglong', 'لينج لونج', 'الصين', 'تايلاند', 'الصين | تايلاند', '', ''),
    ('tire', 'Long Libe', 'لونج لايب', '', '', '', '', ''),
    ('tire', 'Longmarch', 'لونج مارش', '', 'الصين', '', '', ''),
    ('tire', 'Marshal', 'مارشال', 'كوريا الجنوبية', '', '', '', ''),
    ('tire', 'Matador', 'ماتادور', '', '', '', '', ''),
    ('tire', 'Maxxis', 'ماكسيس', '', 'تايلاند', '', '', ''),
    ('tire', 'Michelin', 'ميشلان', 'فرنسا', 'إسبانيا | ألمانيا | المجر | إيطاليا | بولندا | تايلاند', '', '', ''),
    ('tire', 'Milestone', 'مايلستون', '', '', '', '', ''),
    ('tire', 'Minnell', 'مينيل', '', '', '', '', ''),
    ('tire', 'Mirage', 'ميراج', '', 'الصين', '', '', ''),
    ('tire', 'Montreal', 'مونتريال', '', '', '', '', ''),
    ('tire', 'MRL', 'إم آر إل', '', '', '', '', ''),
    ('tire', 'Nama', 'ناما', '', '', '', '', ''),
    ('tire', 'Nankang', 'نانكانج', 'تايوان', '', 'تايوان', '', ''),
    ('tire', 'Nasr', 'النصر', '', '', '', '', ''),
    ('tire', 'Neoterra', 'نيو تيرا', '', '', '', '', ''),
    ('tire', 'New Goal', 'نيو جول', '', 'الهند', '', '', ''),
    ('tire', 'Nexen', 'نيكسن', 'كوريا الجنوبية', 'كوريا الجنوبية', '', '', ''),
    ('tire', 'Nipon', 'نيبون', '', '', '', '', ''),
    ('tire', 'Nokian', 'نوكيان', '', 'فرنسا', '', '', ''),
    ('tire', 'Onyx', 'أونيكس', '', 'الصين', '', '', ''),
    ('tire', 'Otani', 'أوتاني', 'تايلاند', '', 'تايلاند', '', ''),
    ('tire', 'Ovation', 'أوفيشن', '', 'الصين', '', '', ''),
    ('tire', 'Ozaka', 'أوزاكا', '', 'تركيا', '', '', ''),
    ('tire', 'Panther', 'بانثر', '', '', '', '', ''),
    ('tire', 'Petlas', 'بيتلاس', '', 'تركيا', '', '', ''),
    ('tire', 'Pirelli', 'بيريللي', 'إيطاليا', 'ألمانيا | المكسيك | المملكة المتحدة | تركيا | رومانيا | مصر', '', '', ''),
    ('tire', 'Platin', 'بلاتين', '', '', '', '', ''),
    ('tire', 'PLSTONE', 'بي إل ستون', '', 'الهند | سريلانكا', '', '', ''),
    ('tire', 'Power King', 'باور كينج', '', 'الهند', '', '', ''),
    ('tire', 'Praxent', 'براكسنت', '', 'الصين', '', '', ''),
    ('tire', 'Primus', 'بريموس', '', 'الصين', '', '', ''),
    ('tire', 'Prinx', 'برينكس', '', '', '', '', ''),
    ('tire', 'Pyramids', 'بيراميدز', '', 'مصر', '', '', ''),
    ('tire', 'Roadstone', 'رودستون', 'كوريا الجنوبية', 'كوريا الجنوبية', '', '', ''),
    ('tire', 'Roadtrack', 'رود تراك', '', '', '', '', ''),
    ('tire', 'Roadwing', 'رود وينج', '', '', '', '', ''),
    ('tire', 'RoadX', 'رود إكس', '', 'الصين', '', '', ''),
    ('tire', 'Rovelo', 'روفيلو', '', '', '', '', ''),
    ('tire', 'Rungold', 'رن جولد', '', '', '', '', ''),
    ('tire', 'Sailun', 'سايلون', '', 'الصين', '', '', ''),
    ('tire', 'SIVNS', 'سيفنز', '', '', '', '', ''),
    ('tire', 'Sonar', 'سونار', '', 'تايوان', '', '', ''),
    ('tire', 'Sport Track', 'سبورت تراك', '', '', '', '', ''),
    ('tire', 'Starmaxx', 'ستار ماكس', '', '', '', '', ''),
    ('tire', 'Sumitomo', 'سوميتومو', '', 'اليابان', '', '', ''),
    ('tire', 'Sunfull', 'سان فول', '', '', '', '', ''),
    ('tire', 'Superstone', 'سوبر ستون', '', 'تايلاند', '', '', ''),
    ('tire', 'Syron', 'سايرون', '', '', '', '', ''),
    ('tire', 'Tarzan', 'طرزان', '', 'تايلاند', '', '', ''),
    ('tire', 'Tegrys', 'تيجريس', '', 'مصر', '', '', ''),
    ('tire', 'Tercelo', 'تيرسيلو', '', '', '', '', ''),
    ('tire', 'Terraking', 'تيرا كينج', '', 'الصين', '', '', ''),
    ('tire', 'Thunderer', 'ثندرر', '', 'تايلاند', '', '', ''),
    ('tire', 'Tigar', 'تيجار', '', '', '', '', ''),
    ('tire', 'Tornado', 'تورنادو', '', '', '', '', ''),
    ('tire', 'Torque', 'تورك', '', 'الصين', '', '', ''),
    ('tire', 'Townhall', 'تاون هول', '', '', '', '', ''),
    ('tire', 'Toyo', 'تويو', '', 'اليابان', '', '', ''),
    ('tire', 'Transmate', 'ترانسميت', 'الصين', 'الصين', '', '', ''),
    ('tire', 'Travelstar', 'ترافل ستار', '', '', '', '', ''),
    ('tire', 'Triangle', 'تراينجل', 'الصين', '', 'الصين', '', ''),
    ('tire', 'Turbo', 'تيربو', '', 'باكستان', '', '', ''),
    ('tire', 'Vredestein', 'فريدشتاين', '', '', '', '', ''),
    ('tire', 'Waterfall', 'ووتر فول', '', 'تركيا', '', '', ''),
    ('tire', 'Westlake', 'ويست ليك', '', '', '', '', ''),
    ('tire', 'Winda', 'ويندا', '', 'الصين', '', '', ''),
    ('tire', 'Windforce', 'ويند فورس', '', '', '', '', ''),
    ('tire', 'Yokohama', 'يوكوهاما', 'اليابان', '', 'تايلاند', '', ''),
    ('tire', 'Zeetex', 'زيتيكس', '', 'الصين | تايلاند', '', '', ''),
)
_SEPARATOR = "|"


@dataclass(frozen=True)
class BrandEntry:
    kind: str
    brand: str
    arabic: str
    brand_country: str      # only when the catalogue proves it; empty otherwise
    documented: tuple       # manufacturing countries documented for market models
    declared: tuple         # countries the maker declares worldwide: not proof for any model
    local: tuple            # a suggested local factory
    region: str

    @property
    def made_in(self) -> tuple:
        """Manufacturing countries to offer, best evidence first; none of them is ever filled in."""
        return tuple(dict.fromkeys([*self.documented, *self.local, *self.declared, *([self.region] if self.region else [])]))


def parse_countries(cell: str) -> tuple:
    """Countries of a catalogue cell, separated by a bar."""
    return tuple(c.strip() for c in (cell or "").split(_SEPARATOR) if c.strip())


def _build() -> dict:
    kinds = {"tire": {}, "battery": {}}
    for kind, brand, arabic, brand_country, documented, declared, local, region in _ROWS:
        kinds[kind][norm_ar(brand)] = BrandEntry(kind, brand, arabic, brand_country, parse_countries(documented),
                                                 parse_countries(declared), parse_countries(local), region)
    return kinds


_ENTRIES = _build()


def _by_arabic() -> dict:
    """Arabic search name to entry, only where the name belongs to one brand of the kind."""
    found = {}
    for kind, table in _ENTRIES.items():
        names = {}
        for entry in table.values():
            names.setdefault(norm_ar(entry.arabic), []).append(entry)
        found[kind] = {name: entries[0] for name, entries in names.items() if len(entries) == 1}
    return found


_BY_ARABIC = _by_arabic()


def find(kind: str, brand: str) -> BrandEntry | None:
    """The entry of a tyre or battery brand by its listed name or its unambiguous Arabic name."""
    key = norm_ar(brand)
    table = _ENTRIES.get(kind)
    if table is None or not key:
        return None
    return table.get(key) or _BY_ARABIC[kind].get(key)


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
    """Every country the catalogue names, once, sorted; regions are not countries."""
    found = set()
    for table in _ENTRIES.values():
        for entry in table.values():
            found.update(entry.documented, entry.declared, entry.local)
            if entry.brand_country:
                found.add(entry.brand_country)
    return tuple(sorted(found, key=norm_ar))


def search_key(value: str) -> str:
    """Text a brand is searched by: its own spelling plus its listed name and Arabic name."""
    parts = [norm_ar(value)]
    for kind in _ENTRIES:
        entry = find(kind, value)
        if entry:
            parts += [norm_ar(entry.brand), norm_ar(entry.arabic)]
    return " ".join(dict.fromkeys(p for p in parts if p))
