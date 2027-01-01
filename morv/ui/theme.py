"""Apply the theme to the whole application."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

from morv.ui.tokens import DARK, LAYOUT, LIGHT

# OFL Arabic fonts shipped with the app, so it never depends on what Windows has
FONTS_DIR = Path(__file__).with_name("fonts")
ASSETS_DIR = Path(__file__).with_name("assets")
BUNDLED = {"IBM Plex Sans Arabic": ["IBMPlexSansArabic-Regular.ttf", "IBMPlexSansArabic-Bold.ttf"],
           "Cairo": ["Cairo-Variable.ttf"]}
FONT_CHOICES = ["IBM Plex Sans Arabic", "Cairo", "Segoe UI", "Tahoma"]
DEFAULT_FONT = "IBM Plex Sans Arabic"
FONT_SIZES = (13, 14, 15, 16, 17, 18)
DEFAULT_SIZE = 14
_loaded = False


def load_bundled_fonts() -> None:
    global _loaded
    if _loaded:
        return
    for files in BUNDLED.values():
        for name in files:
            f = FONTS_DIR / name
            if f.exists():
                QFontDatabase.addApplicationFont(str(f))
    _loaded = True


def saved_font_size(text: str) -> int:
    """The stored size when it is one the settings page offers; anything else is damaged data."""
    try:
        size = int(text)
    except ValueError:
        return DEFAULT_SIZE
    return size if size in FONT_SIZES else DEFAULT_SIZE


def available_fonts() -> list[str]:
    load_bundled_fonts()
    families = set(QFontDatabase.families())
    return [f for f in FONT_CHOICES if f in families or f in BUNDLED]


def pick_font(px: int = DEFAULT_SIZE, family: str = DEFAULT_FONT) -> QFont:
    load_bundled_fonts()
    families = set(QFontDatabase.families())
    if family not in families:
        family = next((f for f in FONT_CHOICES if f in families), "")
    font = QFont(family) if family else QFont()
    font.setPixelSize(int(px))
    return font


def palette(t: dict) -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: "bg", QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "surface", QPalette.ColorRole.AlternateBase: "surface2",
        QPalette.ColorRole.Text: "text", QPalette.ColorRole.PlaceholderText: "muted",
        QPalette.ColorRole.Button: "surface", QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.Highlight: "select", QPalette.ColorRole.HighlightedText: "text",
        QPalette.ColorRole.ToolTipBase: "surface", QPalette.ColorRole.ToolTipText: "text",
        QPalette.ColorRole.Mid: "border", QPalette.ColorRole.Accent: "primary",
    }
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        for role, key in roles.items():
            p.setColor(group, role, QColor(t[key]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(t["muted"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(t["muted"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.PlaceholderText, QColor(t["muted"]))
    return p


def qss(t: dict) -> str:
    from morv.ui import icons
    # QSS takes arrow images only as files, so the theme colour is drawn into one per mode
    t = {"arrow": icons.svg_file("chevron_down", t["muted"]),
         "arrow_off": icons.svg_file("chevron_down", t["border_strong"]),
         "arrow_up": icons.svg_file("chevron_up", t["muted"]),
         "arrow_up_off": icons.svg_file("chevron_up", t["border_strong"]),
         "calendar": icons.svg_file("calendar", t["muted"]),
         "checkmark": icons.svg_file("check", t["on_primary"]),
         "checkmark_off": icons.svg_file("check", t["muted"]),
         "partial": icons.svg_file("checkbox_partial", t["on_primary"]),
         "partial_off": icons.svg_file("checkbox_partial", t["muted"]), **t}
    return f"""
QWidget#side {{ background:{t['side']}; }}
QLabel#brand {{ color:#FFFFFF; font-size:{t['fs']+3}px; font-weight:700; }}
QToolButton#sideToggle {{ color:{t['side_text']}; background:transparent; border:0; border-radius:8px; padding:6px; }}
QToolButton#sideToggle:hover {{ background:{t['side_hover']}; }}
QListWidget#nav {{ background:{t['side']}; color:{t['side_text']}; border:0; outline:0; font-size:{t['fs']}px; }}
QListWidget#nav::item {{ height:40px; padding:0 10px; border-radius:8px; margin:2px 8px; }}
QListWidget#nav::item:hover {{ background:{t['side_hover']}; }}
QListWidget#nav::item:selected {{ background:{t['primary']}; color:{t['on_primary']}; }}
QWidget#sessionPanel {{ background:transparent; }}
QFrame#sideSeparator {{ background:{t['side_hover']}; border:0; }}
QLabel#sessionAvatar {{ background:{t['side_hover']}; border-radius:17px; }}
QLabel#sessionName {{ color:#FFFFFF; font-weight:600; }}
QLabel#sessionRole {{ color:{t['side_text']}; font-size:{t['fs']-1}px; }}
QToolButton#sessionButton {{ background:transparent; border:0; border-radius:8px; }}
QToolButton#sessionButton:hover {{ background:{t['side_hover']}; }}
QToolButton#sessionButton:focus {{ border:1px solid {t['side_text']}; }}
QWidget#topbar {{ background:{t['surface']}; border-bottom:1px solid {t['border']}; }}
QLabel#pageTitle {{ font-size:{t['fs']+6}px; font-weight:700; }}
QLabel#muted {{ color:{t['muted']}; }}
QLabel#invoiceColumnHeading {{ color:{t['text']}; font-weight:600; }}
QFrame#invoiceLineDivider {{ background:{t['border']}; border:0; }}
QLabel#loginLogo {{ background:{t['primary']}; color:{t['on_primary']}; border-radius:14px;
                   font-size:24px; font-weight:700; }}
QFrame#card {{ background:{t['surface']}; border:1px solid {t['border']}; border-radius:12px; }}
QLabel#printPreview {{ background:{t['surface2']}; border:1px solid {t['border']}; border-radius:12px;
                       padding:10px; }}
QLabel#alertBadge {{ background:{t['warn_soft']}; color:{t['warn']}; border-radius:9px; font-size:11px; font-weight:700; }}
QLabel#alertBadge[alertTone="bad"] {{ background:{t['danger_soft']}; color:{t['danger']}; }}
QLabel#alertGroup {{ background:{t['surface2']}; color:{t['muted']}; border-radius:6px; padding:5px 8px; font-weight:600; }}
QLabel#alertGroup[alertTone="bad"] {{ color:{t['danger']}; }}
QPushButton#alertRow {{ background:{t['surface']}; border:1px solid transparent; border-bottom:1px solid {t['border']}; border-radius:6px; padding:{LAYOUT['alert_padding']}px 4px; text-align:right; }}
QPushButton#alertRow:hover {{ background:{t['surface2']}; }}
QPushButton#alertRow:focus {{ border:1px solid {t['primary']}; }}
QPushButton#alertRow QLabel#alertTitle {{ font-weight:700; color:{t['text']}; }}
QPushButton#alertRow QLabel#alertAmount {{ color:{t['text']}; font-weight:600; }}
QPushButton#alertRow[alertTone="bad"] QLabel#alertAmount {{ color:{t['danger']}; }}
QToolButton#topButton {{ background:transparent; border:1px solid {t['border']}; border-radius:8px; padding:6px 10px; }}
QToolButton#topButton:hover {{ background:{t['surface2']}; }}
QLineEdit {{ background:{t['surface']}; border:1px solid {t['border_strong']}; border-radius:8px;
            min-height:{LAYOUT['form_input_min_height']}px; padding:0 10px; selection-background-color:{t['select']}; }}
QLineEdit:focus {{ border:2px solid {t['primary']}; }}
QLineEdit[invalid="true"] {{ border:1px solid {t['danger']}; }}
QPushButton {{ background:{t['surface']}; border:1px solid {t['border_strong']}; border-radius:8px;
              min-height:38px; padding:0 14px; }}
QPushButton#primary {{ background:{t['primary']}; color:{t['on_primary']}; border:0; font-weight:600; }}
QPushButton#primary:disabled {{ background:{t['border']}; color:{t['muted']}; }}
QPushButton#segment {{ min-height:34px; padding:0 12px; border-color:{t['border']}; color:{t['muted']}; }}
QPushButton#segment:checked {{ background:{t['primary_soft']}; color:{t['total_text']}; border-color:{t['primary']}; font-weight:600; }}
QPushButton#itemResult:checked {{ background:{t['primary_soft']}; border:1px solid {t['primary']}; }}
QPushButton#choice {{ text-align:left; padding:0 16px; }}
QPushButton#choice:checked {{ background:{t['primary_soft']}; border:2px solid {t['primary']}; color:{t['text']}; font-weight:600; }}
QPushButton#kpiTile {{ text-align:right; min-height:70px; border-radius:14px; padding:10px 14px; }}
QPushButton#kpiTile:hover {{ border-color:{t['primary']}; }}
QPushButton#kpiTile:checked {{ border:2px solid {t['primary']}; background:{t['primary_soft']}; }}
QLabel#cardTitleDanger {{ font-size:{t['fs']+1}px; font-weight:700; color:{t['danger']}; }}
QFrame#barFill {{ background:{t['primary']}; border-radius:4px; }}
QPushButton#qaTile {{ text-align:right; min-height:58px; border-radius:14px; padding:10px 14px; }}
QPushButton#qaTile:hover {{ border-color:{t['primary']}; }}
QPushButton#qaMain {{ text-align:right; min-height:58px; border-radius:14px; padding:10px 14px;
                     background:{t['primary']}; color:{t['on_primary']}; border:0; }}
QLabel#qaTitle {{ font-weight:600; }}
QLabel#qaSub {{ color:{t['muted']}; font-size:{t['fs']-1}px; }}
QPushButton#qaMain QLabel#qaTitle, QPushButton#qaMain QLabel#qaSub {{ color:{t['on_primary']}; }}
QLabel#qaIcon {{ background:{t['primary_soft']}; border-radius:10px; }}
QPushButton#qaMain QLabel#qaIcon {{ background:rgba(255,255,255,0.18); }}
QTableView {{ background:{t['surface']}; alternate-background-color:{t['surface2']}; border:0;
             gridline-color:{t['border']}; selection-background-color:{t['select']}; selection-color:{t['text']}; }}
QTableView::item {{ padding:0 10px; }}
QHeaderView {{ background:{t['surface2']}; }}
QHeaderView::section {{ background:{t['surface2']}; color:{t['muted']}; border:0;
                       border-bottom:1px solid {t['border']}; padding:0 8px; height:36px; font-weight:600; }}
QTableCornerButton::section {{ background:{t['surface2']}; border:0;
                              border-bottom:1px solid {t['border']}; }}
QLabel#cardTitle {{ font-size:{t['fs']+1}px; font-weight:700; }}
QLabel#chartTotal {{ font-size:{t['fs']+9}px; font-weight:700; color:{t['total_text']}; }}
QFrame#summarySection {{ border:0; border-bottom:1px solid {t['border']}; }}
QLabel#summarySectionTitle {{ font-size:{t['fs']+1}px; font-weight:700; }}
QFrame#summaryMetric, QFrame#summaryDetails {{ background:{t['surface2']};
                                                  border:1px solid {t['border']}; border-radius:10px; }}
QLabel#summaryMetricValue {{ font-size:{t['fs']+3}px; font-weight:700; }}
QFrame#summaryNote {{ background:{t['surface2']}; border:1px solid {t['border']};
                      border-radius:10px; }}
QTableView#summaryTable {{ background:{t['surface']}; border:1px solid {t['border']}; border-radius:8px; }}
QWidget#summaryAdaptiveTable {{ background:transparent; }}
QScrollArea#summaryCardsScroll {{ background:transparent; border:0; }}
QScrollBar:vertical {{
    width:8px; background:{t['surface2']}; border:0; margin:0; border-radius:4px;
}}
QScrollBar::handle:vertical {{
    background:{t['border_strong']}; min-height:28px; border-radius:4px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height:0; border:0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
QScrollBar:horizontal {{
    height:10px; background:{t['surface2']}; border:0; margin:0; border-radius:4px;
}}
QScrollBar::handle:horizontal {{
    background:{t['border_strong']}; min-width:28px; border-radius:4px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width:0; border:0;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background:transparent; }}
QWidget#summaryDetailRow {{ background:transparent; }}
QFrame#summaryRecord {{ background:{t['surface2']}; border:1px solid {t['border']};
                        border-radius:10px; }}
QLabel#summaryRecordLabel {{ color:{t['muted']}; }}
QLabel#summaryRecordTitle {{ font-size:{t['fs']+1}px; font-weight:700; }}
QLabel#summaryRecordValue {{ font-size:{t['fs']+1}px; font-weight:600; }}
QPushButton#danger {{ color:{t['danger']}; border-color:{t['danger']}; }}
QPushButton#success {{ color:{t['success']}; border-color:{t['success']}; }}
/* Shared feedback: keep border widths and geometry unchanged. */
QPushButton:enabled:hover {{ background:{t['surface2']}; border-color:{t['primary']}; }}
QPushButton:enabled:pressed {{ background:{t['primary_soft']}; border-color:{t['primary']}; }}
QPushButton:enabled:focus {{ border-color:{t['primary']}; }}
QPushButton#primary:enabled:hover, QPushButton#primaryLarge:enabled:hover,
QPushButton#qaMain:enabled:hover {{ background:{t['primary_hover']}; }}
QPushButton#danger:enabled:hover, QPushButton#dangerLink:enabled:hover {{
    background:{t['danger_soft']}; border-color:{t['danger']}; }}
QPushButton#success:enabled:hover {{ background:{t['success_soft']}; border-color:{t['success']}; }}
QPushButton#segment:checked, QPushButton#choice:checked,
QPushButton#itemResult:checked {{ background:{t['primary_soft']}; }}
QPushButton#primary:enabled:focus, QPushButton#primaryLarge:enabled:focus,
QPushButton#qaMain:enabled:focus {{ background:{t['primary_hover']}; }}
QPushButton#primary:enabled:pressed, QPushButton#primaryLarge:enabled:pressed,
QPushButton#qaMain:enabled:pressed {{ background:{t['primary_pressed']}; }}
QToolButton:enabled:hover {{ background:{t['surface2']}; }}
QToolButton:enabled:pressed {{ background:{t['primary_soft']}; }}
QPushButton:disabled, QPushButton#danger:disabled, QPushButton#dangerLink:disabled,
QPushButton#success:disabled {{ color:{t['muted']}; border-color:{t['border']}; }}
QFrame#centralToast {{ background:{t['surface']}; border:1px solid {t['border_strong']}; border-radius:10px; }}
QFrame#centralToast[toastLevel="success"] {{ border-color:{t['success']}; }}
QLabel#toastTitle {{ font-weight:700; color:{t['text']}; }}
QLabel#toastDetails {{ color:{t['muted']}; }}
QToolButton#toastClose {{ background:transparent; border:0; border-radius:5px; }}
QToolButton#toastClose:hover {{ background:{t['surface2']}; }}
QProgressBar#toastProgress {{ background:{t['surface2']}; border:0; border-radius:2px; }}
QProgressBar#toastProgress::chunk {{ background:{t['primary']}; border-radius:2px; }}
QProgressBar#toastProgress[toastLevel="success"]::chunk {{ background:{t['success']}; }}
QLabel#fieldError {{ color:{t['danger']}; font-weight:600; }}
QLabel[financialTone="neutral"] {{ color:{t['muted']}; }}
QLabel[financialTone="danger"] {{ color:{t['danger']}; }}
QLabel[financialTone="warn"] {{ color:{t['warn']}; }}
QLabel[financialTone="success"] {{ color:{t['success']}; }}
QLabel#noticeError {{ background:{t['danger_soft']}; color:{t['danger']}; border-radius:8px; padding:8px 12px; }}
QLabel#noticeSuccess {{ background:{t['success_soft']}; color:{t['success']}; border-radius:8px; padding:8px 12px; }}
QLabel#noticeWarn {{ background:{t['warn_soft']}; color:{t['warn']}; border-radius:8px; padding:8px 12px; }}
QLabel#guidanceHeadline {{ font-size:17px; font-weight:700; }}
QLabel#guidanceHeadline[kind="error"] {{ color:{t['danger']}; }}
QLabel#guidanceHeadline[kind="warning"] {{ color:{t['warn']}; }}
QLabel#guidanceHeadline[kind="info"] {{ color:{t['total_text']}; }}
QLabel#guidanceSubject {{ font-weight:700; }}
QFrame#guidanceTile, QFrame#guidanceRows {{ background:{t['surface2']}; border:1px solid {t['border']}; border-radius:8px; }}
QFrame#guidanceTile[emphasis="true"] {{ background:{t['danger_soft']}; border-color:{t['danger']}; }}
QLabel#guidanceTileValue, QLabel#guidanceRowValue {{ font-size:16px; font-weight:700; }}
QFrame#guidanceTile[emphasis="true"] QLabel#guidanceTileValue, QLabel#guidanceRowValue[emphasis="true"] {{ color:{t['danger']}; }}
QFrame#guidanceRule {{ background:{t['border']}; border:0; }}
QFrame#guidanceAction {{ background:{t['primary_soft']}; border-radius:8px; }}
QFrame#guidanceNotes {{ background:{t['warn_soft']}; border-radius:8px; }}
QLabel#pillOk {{ background:{t['success_soft']}; color:{t['success']}; border-radius:14px; padding:4px 12px; max-height:28px; }}
QLabel#pillWarn {{ background:{t['warn_soft']}; color:{t['warn']}; border-radius:14px; padding:4px 12px; max-height:28px; }}
QLabel#pillDanger {{ background:{t['danger_soft']}; color:{t['danger']}; border-radius:14px; padding:4px 12px; max-height:28px; font-weight:600; }}
QLabel#costUp {{ color:{t['danger']}; font-size:{t['fs']-2}px; }}
QLabel#costDown {{ color:{t['success']}; font-size:{t['fs']-2}px; }}
QPushButton#stepperBtn {{ min-width:28px; max-width:28px; min-height:28px; max-height:28px;
                         padding:0; font-weight:700; }}
QPushButton#stepperBtn[percentToggle="true"]:checked {{ background:{t['primary_soft']};
                         color:{t['total_text']}; border-color:{t['primary']}; }}
QLabel#keybox {{ font-family:'Courier New',monospace; font-size:22px; font-weight:700; letter-spacing:2px;
                 background:{t['surface2']}; border:2px dashed {t['border_strong']}; border-radius:12px; padding:16px; }}
QWidget#wizSide {{ background:{t['side']}; }}
QLabel#wizStep {{ color:{t['side_text']}; padding:8px 12px; border-radius:8px; }}
QLabel#wizStepCur {{ color:#FFFFFF; background:{t['side_hover']}; font-weight:600; padding:8px 12px; border-radius:8px; }}
QLabel#wizStepDone {{ color:{t['success']}; padding:8px 12px; border-radius:8px; }}
QLabel#wizBrand {{ color:#FFFFFF; font-size:18px; font-weight:700; }}
QTabWidget::pane {{ border:1px solid {t['border']}; border-radius:12px; background:{t['surface']}; top:-1px; }}
QTabBar::tab {{ padding:8px 16px; margin:0 2px; border:1px solid transparent; border-bottom:0;
                border-top-left-radius:8px; border-top-right-radius:8px; color:{t['muted']}; }}
QTabBar::tab:selected {{ background:{t['surface']}; border-color:{t['border']}; color:{t['text']}; font-weight:600; }}
QComboBox {{ background:{t['surface']}; border:1px solid {t['border_strong']}; border-radius:8px; min-height:{LAYOUT['form_input_min_height']}px;
             padding-left:24px; padding-right:8px; }}
QComboBox#invoicePriceReference {{ background:{t['primary_soft']}; color:{t['total_text']}; font-weight:600; }}
QComboBox::drop-down {{ subcontrol-origin:padding; subcontrol-position:center left; width:20px; border:0;
                       background:transparent; }}
QComboBox::down-arrow {{ image:url({t.get('arrow', '')}); width:12px; height:12px; }}
QComboBox::down-arrow:disabled {{ image:url({t.get('arrow_off', '')}); }}
QComboBox QAbstractItemView {{ background:{t['surface']}; selection-background-color:{t['select']}; border:1px solid {t['border']}; }}
QComboBox#statementFilter {{ padding-left:30px; padding-right:10px; }}
QComboBox#statementFilter::drop-down {{ subcontrol-origin:border; subcontrol-position:top left;
                                       width:26px; border:0; background:transparent; }}
QComboBox#statementFilter::down-arrow {{ image:none; width:10px; height:10px; }}
QTableView#checkedList::indicator, QCheckBox::indicator {{ width:16px; height:16px; border:1px solid {t['muted']};
                       border-radius:4px; background:{t['surface']}; }}
QTableView#checkedList::indicator:unchecked:enabled:hover, QCheckBox::indicator:unchecked:enabled:hover, QTableView#checkedList::indicator:unchecked:enabled:focus, QCheckBox::indicator:unchecked:enabled:focus {{
    border-color:{t['primary']}; background:{t['surface2']}; }}
QTableView#checkedList::indicator:checked, QCheckBox::indicator:checked {{ background:{t['primary']}; border-color:{t['primary']};
                               image:url({t.get('checkmark', '')}); }}
QTableView#checkedList::indicator:indeterminate, QCheckBox::indicator:indeterminate {{ background:{t['primary']}; border-color:{t['primary']};
                                     image:url({t.get('partial', '')}); }}
QTableView#checkedList::indicator:checked:enabled:hover, QCheckBox::indicator:checked:enabled:hover, QTableView#checkedList::indicator:indeterminate:enabled:hover, QCheckBox::indicator:indeterminate:enabled:hover {{
    background:{t['primary_hover']}; border-color:{t['primary_hover']}; }}
QTableView#checkedList::indicator:disabled, QCheckBox::indicator:disabled {{ background:{t['surface2']}; border-color:{t['border']}; }}
QTableView#checkedList::indicator:checked:disabled, QCheckBox::indicator:checked:disabled {{ image:url({t.get('checkmark_off', '')}); }}
QTableView#checkedList::indicator:indeterminate:disabled, QCheckBox::indicator:indeterminate:disabled {{ image:url({t.get('partial_off', '')}); }}
QListWidget#userList {{ background:{t['surface']}; border:1px solid {t['border']}; border-radius:10px; }}
QListWidget#userList::item {{ padding:10px; border-radius:8px; }}
QListWidget#userList::item:selected {{ background:{t['primary_soft']}; color:{t['text']}; }}
QDateEdit#statementDate, QDateEdit#dateEdit {{ background:{t['surface']}; color:{t['text']};
                              border:1px solid {t['border_strong']}; border-radius:8px;
                              min-height:{LAYOUT['form_input_min_height']}px; padding:0 8px 0 28px; }}
QDateEdit#statementDate:focus, QDateEdit#dateEdit:focus {{ border:2px solid {t['primary']}; }}
QDateEdit#statementDate::drop-down, QDateEdit#dateEdit::drop-down {{ subcontrol-origin:border; subcontrol-position:top left;
                                     width:26px; border:0; background:transparent; }}
QDateEdit#statementDate::down-arrow {{ image:none; width:10px; height:10px; }}
QDateEdit#dateEdit::down-arrow {{ image:url({t.get('calendar', '')}); width:14px; height:14px; }}
QCalendarWidget#statementCalendar, QCalendarWidget#dateCalendar {{ background:{t['surface']}; }}
QCalendarWidget#statementCalendar QWidget#qt_calendar_navigationbar, QCalendarWidget#dateCalendar QWidget#qt_calendar_navigationbar {{ background:{t['surface2']}; }}
QCalendarWidget#statementCalendar QToolButton, QCalendarWidget#dateCalendar QToolButton {{ color:{t['text']}; background:{t['surface2']};
                                                   border:0; min-height:0; max-height:30px;
                                                   padding:0 4px; }}
QCalendarWidget QTableView::item {{ padding:0; }}
QMenu {{ background:{t['surface']}; color:{t['text']}; border:1px solid {t['border_strong']};
         border-radius:8px; padding:4px; }}
QMenu::item {{ padding:7px 18px; border-radius:6px; }}
QMenu::item:selected {{ background:{t['primary']}; color:{t['on_primary']}; }}
QMenu::item:disabled {{ color:{t['muted']}; }}
/* Qt starts menu text at the item content edge plus its icon column.
   Align the compact record icon to that same content edge, not the padding edge. */
QMenu#compactRecordMenu::icon {{ subcontrol-origin:content; }}
QPushButton::menu-indicator {{ subcontrol-position:left center; subcontrol-origin:padding; left:10px; }}
QCalendarWidget QSpinBox#qt_calendar_yearedit {{ background:{t['surface']}; color:{t['text']}; min-width:64px;
                                              border:1px solid {t['border_strong']}; border-radius:6px;
                                              selection-background-color:{t['primary']}; }}
QCalendarWidget QSpinBox#qt_calendar_yearedit::up-button, QCalendarWidget QSpinBox#qt_calendar_yearedit::down-button {{
    width:0; border:0; }}
QDateEdit#dateEdit::up-button, QDateEdit#dateEdit::down-button {{ width:0; border:0; }}
QCalendarWidget#statementCalendar QAbstractItemView, QCalendarWidget#dateCalendar QAbstractItemView {{ background:{t['surface']}; color:{t['text']};
                                                        selection-background-color:{t['primary']};
                                                        selection-color:{t['on_primary']}; }}
QLabel#statementCustomerName {{ font-size:{t['fs']+2}px; font-weight:700; }}
QFrame#statementKpiCard {{ background:{t['surface2']}; border:1px solid {t['border']};
                           border-radius:10px; }}
QLabel#statementKpiValue {{ font-size:{t['fs']+3}px; font-weight:700; }}
QLabel#statementSectionTitle, QLabel#statementEmptyTitle {{ font-weight:700; }}
QFrame#modalFrame {{ background:{t['surface']}; border:1px solid {t['border_strong']}; border-radius:14px; }}
QWidget#modalHeader {{ background:{t['surface2']}; border-top-left-radius:14px; border-top-right-radius:14px; border-bottom:1px solid {t['border']}; }}
QLabel#modalTitle {{ font-size:{t['fs']+2}px; font-weight:700; }}
QWidget#modalBody {{ background:{t['surface']}; }}
QWidget#modalFooter {{ background:{t['surface2']}; border-top:1px solid {t['border']}; border-bottom-left-radius:14px; border-bottom-right-radius:14px; }}
QScrollArea {{ background:transparent; border:0; }}
QScrollArea#previewScroll {{ background:transparent; border:0; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QSpinBox {{ background:{t['surface']}; color:{t['text']}; border:1px solid {t['border_strong']};
            border-radius:8px; min-height:{LAYOUT['form_input_min_height']}px; padding:0 10px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin:border; width:26px;
    border-left:1px solid {t['border_strong']}; }}
QSpinBox::up-button {{ subcontrol-position:top left; border-bottom:1px solid {t['border_strong']};
                               border-top-left-radius:7px; }}
QSpinBox::down-button {{ subcontrol-position:bottom left; border-bottom-left-radius:7px; }}
QSpinBox::up-arrow {{ image:url({t.get('arrow_up', '')}); width:10px; height:10px; }}
QSpinBox::down-arrow {{ image:url({t.get('arrow', '')}); width:10px; height:10px; }}
QSpinBox::up-arrow:disabled {{ image:url({t.get('arrow_up_off', '')}); }}
QSpinBox::down-arrow:disabled {{ image:url({t.get('arrow_off', '')}); }}
QPlainTextEdit {{ background:{t['surface']}; color:{t['text']}; border:1px solid {t['border_strong']}; border-radius:8px; padding:6px 10px; }}
QToolTip {{ background:{t['surface']}; color:{t['text']}; border:1px solid {t['border_strong']};
            border-radius:6px; padding:4px 8px; }}
QWidget#cardHead {{ background:transparent; border:0; border-bottom:1px solid {t['border']}; }}
QLabel#fieldLabel {{ color:{t['muted']}; font-size:{t['fs']}px; font-weight:600; }}
QLineEdit:read-only {{ background:{t['surface2']}; border-style:dashed; border-color:{t['border_strong']}; }}
QFrame#infoStrip {{ background:{t['surface2']}; border:1px solid {t['border']}; border-radius:10px; }}
QLabel#chip {{ background:{t['surface2']}; color:{t['muted']}; border:1px solid {t['border']}; border-radius:6px;
               padding:2px 8px; font-size:{t['fs']-2}px; }}
QLabel#kbd {{ background:{t['surface2']}; color:{t['muted']}; border:1px solid {t['border']}; border-radius:5px;
              padding:1px 6px; font-size:{t['fs']-3}px; }}
QLabel#kbdOnPrimary {{ background:rgba(255,255,255,0.18); color:{t['on_primary']}; border:1px solid rgba(255,255,255,0.45);
                       border-radius:5px; padding:1px 6px; font-size:{t['fs']-3}px; }}
QPushButton#link {{ background:transparent; border:0; color:{t['total_text']}; min-height:28px; padding:0 6px; font-weight:600; }}
QPushButton#dangerLink {{ background:transparent; border:0; color:{t['danger']}; padding:0 8px; }}
QFrame#segBar {{ background:{t['surface2']}; border:1px solid {t['border']}; border-radius:10px; }}
QPushButton#tab {{ background:transparent; border:0; border-radius:8px; min-height:34px; padding:0 14px; color:{t['muted']}; }}
QPushButton#tab:checked {{ background:{t['surface']}; color:{t['text']}; border:1px solid {t['border']}; font-weight:600; }}
QPushButton#quickChip {{ min-height:30px; padding:0 10px; border-color:{t['border']}; font-size:{t['fs']-1}px; }}
QToolButton#stepBtn {{ background:{t['surface']}; border:1px solid {t['border_strong']}; border-radius:8px;
                       min-width:34px; min-height:36px; }}
QFrame#totalBox {{ background:{t['primary_soft']}; border:0; border-radius:10px; }}
QPushButton#totalBox {{ background:{t['primary_soft']}; border:1px solid transparent; border-radius:10px; padding:0; }}
QPushButton#totalBox:enabled:hover, QPushButton#totalBox:enabled:focus {{ border-color:{t['primary']}; }}
QLabel#totalLabel {{ color:{t['total_text']}; font-size:{t['fs']+2}px; font-weight:700; }}
QLabel#totalValue {{ color:{t['total_text']}; font-size:{t['fs']+3}px; font-weight:700; }}
QFrame#invoiceSummaryPane, QFrame#invoiceFooter {{
    background:{t['surface']}; border:1px solid {t['border']}; border-radius:12px;
}}
QFrame#invoiceSummaryPane QFrame#card, QFrame#invoiceSummaryPane QFrame#invoiceFooter {{
    background:transparent; border:0;
}}
QFrame#invoiceFooter QPushButton[invoiceAction="true"] {{ min-height:34px; padding:0 10px; }}
QFrame#invoiceFooter QPushButton#primary[shortcutBadge="true"] {{ padding-right:48px; }}
QWidget#invoiceSummaryBody QLineEdit:disabled {{
    color:{t['muted']}; placeholder-text-color:{t['muted']};
}}
QFrame#payBox {{ background:{t['surface2']}; border:1px solid {t['border']}; border-radius:10px; }}
QFrame#tradeInRow {{ background:{t['warn_soft']}; border:1px solid {t['border']}; border-radius:10px; }}
QFrame#oldBatteryRow {{ background:{t['warn_soft']}; border:0; border-radius:8px; }}
QFrame#changeBox {{ background:{t['success_soft']}; border:0; border-radius:8px; }}
QLabel#changeLabel {{ color:{t['success']}; font-size:{t['fs']+1}px; font-weight:700; }}
QLabel#changeValue {{ color:{t['success']}; font-size:{t['fs']+4}px; font-weight:700; }}
QComboBox#payMethod {{ min-height:{LAYOUT['form_input_min_height']}px; padding-left:24px; padding-right:10px; font-weight:600; }}
QPushButton#primaryLarge {{ background:{t['primary']}; color:{t['on_primary']}; border:0; border-radius:10px;
                           min-height:54px; font-size:{t['fs']+4}px; font-weight:700; }}
QPushButton#primaryLarge:disabled {{ background:{t['border']}; color:{t['muted']}; }}
"""


def current_colors() -> dict:
    from PySide6.QtWidgets import QApplication
    return getattr(QApplication.instance(), "_morv_theme_colors", LIGHT)


def colors(dark: bool) -> dict:
    return DARK if dark else LIGHT


def apply(app, dark: bool = False, font_family: str = DEFAULT_FONT, font_size: int = DEFAULT_SIZE) -> dict:
    t = dict(colors(dark))
    t["fs"] = int(font_size)
    app._morv_theme_colors = t
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setFont(pick_font(font_size, font_family))
    app.setPalette(palette(t))
    app.setStyleSheet(qss(t))
    from morv.ui.control_feedback import install
    from morv.ui.spin_guard import install as guard_spin_boxes
    install(app, t)
    guard_spin_boxes(app)
    return t
