"""Shop identity, contact lines, tax ids and print preferences, stored in the settings table."""
import re
import shutil
from dataclasses import dataclass, fields
from pathlib import Path

from morv.core.money import to_latin
from morv.infra import paths, settings
from morv.infra.db.connection import transaction
from morv.infra.users import audit, require

LOGO_FILE = "shop_logo.png"
PAPERS = ("a4", "a5", "r80", "r58")
_PHONE = re.compile(r"^01[0-9]{9}$")
_IDENTITY_TEXT = ("name", "activity", "phone", "phone2", "whatsapp", "address", "hours", "website",
                  "tax_id", "commercial_register", "legal_kind", "owner_name", "legal_name",
                  "company_form", "representative_name", "representative_role")
_IDENTITY_FLAGS = ("tax_registered",)
_PRINT_TEXT = ("thanks", "policy", "paper", "printer")
_PRINT_FLAGS = ("show_logo", "show_whatsapp", "show_hours", "show_policy")
_TEXT = _IDENTITY_TEXT + _PRINT_TEXT
_FLAGS = _IDENTITY_FLAGS + _PRINT_FLAGS


@dataclass
class Shop:
    name: str = ""
    activity: str = ""               # one line under the shop name on printed documents
    phone: str = ""
    phone2: str = ""
    whatsapp: str = ""
    address: str = ""
    hours: str = ""
    website: str = ""
    tax_registered: bool = False     # gates the tax ids and the VAT line on printed documents
    tax_id: str = ""
    commercial_register: str = ""
    thanks: str = ""
    policy: str = ""
    show_logo: bool = True
    show_whatsapp: bool = True
    show_hours: bool = True
    show_policy: bool = True
    paper: str = "a4"
    printer: str = ""
    legal_kind: str = ""  # do not infer legal status for existing installations
    owner_name: str = ""
    legal_name: str = ""
    company_form: str = ""
    representative_name: str = ""
    representative_role: str = ""

    @property
    def logo_path(self) -> Path | None:
        p = paths.data_dir() / LOGO_FILE
        return p if p.exists() else None

    @property
    def initial(self) -> str:
        """Stands in for a missing logo image, as the approved design does."""
        return (self.name.strip()[:1] or "م")


class ShopError(ValueError):
    """Invalid shop data, with a message fit to show."""


def load(con) -> Shop:
    out = Shop()
    for name in _TEXT:
        setattr(out, name, settings.get(con, f"shop.{name}", getattr(out, name)))
    for name in _FLAGS:
        raw = settings.get(con, f"shop.{name}", "")
        if raw:
            setattr(out, name, raw == "1")
    return out


def validate(name: str, phone: str) -> tuple[str, str]:
    name = (name or "").strip()
    phone = to_latin((phone or "").strip()).replace(" ", "")
    if not name:
        raise ShopError("اسم المحل مطلوب")
    if not _PHONE.match(phone):
        raise ShopError("رقم الهاتف 11 رقمًا يبدأ بـ 01")
    return name, phone


def check(name: str, phone: str, address: str) -> tuple[str, str, str]:
    name, phone = validate(name, phone)
    address = (address or "").strip()
    if address and to_latin(address).isdigit():
        raise ShopError("العنوان لا يكون رقمًا فقط")
    return name, phone, address


def _trim(data: Shop, names) -> None:
    for name in names:
        setattr(data, name, (getattr(data, name) or "").strip())


def _clean_identity(out: Shop) -> None:
    _trim(out, _IDENTITY_TEXT)
    out.name, out.phone, out.address = check(out.name, out.phone, out.address)
    for name, label in (("phone2", "الهاتف الثاني"), ("whatsapp", "رقم واتساب")):
        value = to_latin(getattr(out, name)).replace(" ", "")
        if value and not _PHONE.match(value):
            raise ShopError(f"{label} 11 رقمًا يبدأ بـ 01")
        setattr(out, name, value)
    out.tax_id = to_latin(out.tax_id)
    out.commercial_register = to_latin(out.commercial_register)
    if not out.tax_registered:
        out.tax_id = ""
    _clean_legal(out)


def _clean_legal(out: Shop) -> None:
    if out.legal_kind not in ("", "individual", "company"):
        raise ShopError("نوع المنشأة غير معروف")
    if out.legal_kind == "individual":
        if not out.owner_name:
            raise ShopError("اسم صاحب المنشأة مطلوب")
        out.legal_name = out.company_form = ""
    elif out.legal_kind == "company":
        if not all((out.legal_name, out.company_form, out.representative_name, out.representative_role)):
            raise ShopError("اسم الشركة وشكلها القانوني واسم الممثل وصفته مطلوبة")
        out.owner_name = ""
    else:
        out.owner_name = out.legal_name = out.company_form = ""
        out.representative_name = out.representative_role = ""
    if bool(out.representative_name) != bool(out.representative_role):
        raise ShopError("اسم المفوض بالتوقيع وصفته مطلوبان معًا")


# Fixed v1 contract identity format; future settings additions must not change its decoder.
_SELLER_TEXT = ("name", "activity", "phone", "phone2", "whatsapp", "address", "hours", "website",
                "tax_id", "commercial_register", "legal_kind", "owner_name", "legal_name",
                "company_form", "representative_name", "representative_role")


def identity_snapshot(data: Shop) -> dict:
    """Capture identity only, never printer preferences or logo files."""
    return {name: getattr(data, name) for name in (*_SELLER_TEXT, "tax_registered")}


def valid_identity_snapshot(data) -> bool:
    return (isinstance(data, dict)
            and set(data) == set((*_SELLER_TEXT, "tax_registered"))
            and all(isinstance(data[name], str) for name in _SELLER_TEXT)
            and type(data["tax_registered"]) is bool
            and data["legal_kind"] in ("", "individual", "company"))


def seller_fields(data: Shop) -> tuple[tuple[str, str], ...]:
    if data.legal_kind == "individual":
        rows = (("صاحب المنشأة", data.owner_name), ("الاسم التجاري", data.name),
                ("نوع المنشأة", "منشأة فردية"))
    elif data.legal_kind == "company":
        rows = (("اسم الشركة", data.legal_name), ("الشكل القانوني", data.company_form))
        if data.name and data.name != data.legal_name:
            rows += (("الاسم التجاري", data.name),)
    else:
        rows = (("الاسم التجاري", data.name), ("الهوية القانونية", "لم تحدد"))
    if data.legal_kind and data.representative_name:
        rows += (("يمثلها" if data.legal_kind == "company" else "المفوض بالتوقيع", data.representative_name),
                 ("الصفة", data.representative_role))
    rows += (("العنوان", data.address), ("الهاتف", data.phone))
    if data.commercial_register:
        rows += (("السجل التجاري", data.commercial_register),)
    if data.tax_registered and data.tax_id:
        rows += (("الرقم الضريبي", data.tax_id),)
    return rows


def _clean_print(out: Shop) -> None:
    _trim(out, _PRINT_TEXT)
    if out.paper not in PAPERS:
        out.paper = "a4"


def clean(data: Shop) -> Shop:
    """Trims every line, checks the optional numbers, and refuses tax ids without registration."""
    out = Shop(**{f.name: getattr(data, f.name) for f in fields(Shop)})
    _clean_identity(out)
    _clean_print(out)
    return out


def _put_fields(con, data: Shop, text_names, flag_names) -> None:
    for name in text_names:
        settings.put(con, f"shop.{name}", getattr(data, name))
    for name in flag_names:
        settings.put(con, f"shop.{name}", "1" if getattr(data, name) else "0")


def put(con, data: Shop) -> None:
    _put_fields(con, data, _TEXT, _FLAGS)


def save(con, by, data: Shop) -> Shop:
    require(con, by, "settings.edit", ShopError)
    data = clean(data)
    with transaction(con):
        put(con, data)
    return load(con)


def _save_section(con, by, data: Shop, cleaner, text_names, flag_names, detail: str) -> Shop:
    with transaction(con):
        require(con, by, "settings.edit", ShopError)
        draft = Shop(**{name: getattr(data, name) for name in (*text_names, *flag_names)})
        cleaner(draft)
        _put_fields(con, draft, text_names, flag_names)
        audit(con, by, "shop.save", detail=detail)
        saved = load(con)
    return saved


def save_identity(con, by, data: Shop) -> Shop:
    return _save_section(con, by, data, _clean_identity, _IDENTITY_TEXT, _IDENTITY_FLAGS, "identity")


def save_print(con, by, data: Shop) -> Shop:
    return _save_section(con, by, data, _clean_print, _PRINT_TEXT, _PRINT_FLAGS, "printing")


def _park(dest: Path, parked: Path) -> bool:
    try:
        dest.replace(parked)
    except FileNotFoundError:
        return False
    return True


def save_logo(con, by, src_path) -> Path:
    """Swaps the file in before the commit: a failed swap or commit keeps the old logo and no audit line."""
    dest = paths.data_dir() / LOGO_FILE
    temp = dest.with_name(dest.name + ".new")
    parked = dest.with_name(dest.name + ".old")
    parked_old = installed = False
    try:
        shutil.copyfile(src_path, temp)
        try:
            with transaction(con):
                require(con, by, "settings.edit", ShopError)
                audit(con, by, "shop.logo", detail="تغيير الشعار")
                parked_old = _park(dest, parked)
                temp.replace(dest)
                installed = True
        except BaseException:
            if parked_old:
                parked.replace(dest)
            elif installed:
                dest.unlink(missing_ok=True)
            raise
        try:
            parked.unlink(missing_ok=True)
        except OSError:                     # The change is done and audited; the next change replaces the leftover
            pass
    finally:
        temp.unlink(missing_ok=True)
    return dest


def remove_logo(con, by) -> None:
    dest = paths.data_dir() / LOGO_FILE
    parked = dest.with_name(dest.name + ".old")
    try:
        dest.replace(parked)
    except FileNotFoundError:
        return
    try:
        with transaction(con):
            require(con, by, "settings.edit", ShopError)
            audit(con, by, "shop.logo", detail="إزالة الشعار")
    except BaseException:
        parked.replace(dest)
        raise
    parked.unlink(missing_ok=True)
