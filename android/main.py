"""BierAlarm app (Android / iPhone): the dashboard card of the Home Assistant integration as an app.

Same sections as bieralarm-card.js: header with alarm pill, best prices, radius map,
search and market chips, deals per 20-bottle crate, "Benachrichtigen bei" with price
alarm and beer chips grouped by brand, and a diagnosis when a source fails.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import math
import os
import threading
import webbrowser

from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.factory import Factory
from kivy.graphics import Color, Ellipse, Line, Rectangle, RoundedRectangle
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.properties import BooleanProperty, ColorProperty, ListProperty, NumericProperty, ObjectProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.checkbox import CheckBox
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.screenmanager import FadeTransition, Screen, ScreenManager
from kivy.uix.textinput import TextInput
from kivy.uix.togglebutton import ToggleButton
from kivy.uix.widget import Widget
from kivy.utils import get_color_from_hex as hexc, platform

from fetcher import ALL_STORES, Fetcher, promo_text, store_name
from bieralarm.models import group_promos
from bieralarm.const import BILLA_REGIONS, LIDL_REGIONS

try:
    from bieralarm import VERSION  # written by sync_core.py from manifest.json
except ImportError:  # pragma: no cover - sources not synced
    VERSION = "dev"

logging.getLogger("pypdf").setLevel(logging.ERROR)

HERE = os.path.dirname(os.path.abspath(__file__))
LabelBase.register(name="mdi", fn_regular=os.path.join(HERE, "fonts", "materialdesignicons.ttf"))

# Material Design Icons (the same icons as the card in Home Assistant)
ICON = {
    "bottle": "\U000F1071", "bottle_outline": "\U000F1363", "bell_ring": "\U000F009E", "bell_outline": "\U000F009C",
    "bell_ring_outline": "\U000F009F", "magnify": "\U000F0349", "close": "\U000F0156", "minus": "\U000F0374",
    "plus": "\U000F0415", "home": "\U000F02DC", "home_marker": "\U000F05F8", "store": "\U000F04DC",
    "store_search": "\U000F18D2", "refresh": "\U000F0450", "cog": "\U000F0493", "chevron_down": "\U000F0140",
    "chevron_up": "\U000F0143", "sale": "\U000F046F", "eye_off": "\U000F06D1",
}

# Home Assistant dark theme + the card's colours
BG, CARD, SEC, DIV = "#111111", "#1c1c1c", "#282828", "#2f2f2f"
TXT, TXT2, ORANGE, GREEN, WARN, RED = "#e1e1e1", "#9e9e9e", "#e65100", "#2e7d32", "#ef6c00", "#c62828"
STORE_COLORS = {
    "penny": "#c62828", "lidl": "#0050aa", "mpreis": "#6d4c41", "billa": "#f9a825",
    "billa_plus": "#e65100", "interspar": "#c8102e", "hofer": "#1d3c78",
}
ALL = "Alle"
AUTO_REFRESH = timedelta(hours=3)
MAX_ROWS = 40


def euro(value: float | None) -> str:
    return "–" if value is None else f"€ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def num(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def short_date(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d.%m.")
    except ValueError:
        return None


def fit(label: Label) -> Label:
    """Let a label wrap/shorten inside its own size."""
    label.bind(size=lambda w, s: setattr(w, "text_size", s))
    return label


KV = """
#:import hexc kivy.utils.get_color_from_hex

<Txt@Label>:
    color: hexc('#e1e1e1')
    size_hint_y: None
    text_size: self.width, None
    height: self.texture_size[1]
    halign: 'left'

<SecLabel>:
    size_hint_y: None
    height: dp(22)
    Label:
        text: root.text.upper()
        font_size: '11sp'
        color: hexc('#9e9e9e')
        size_hint_x: None
        width: self.texture_size[0]
    Label:
        text: root.right_text
        font_size: '12sp'
        color: hexc('#9e9e9e')
        text_size: self.size
        halign: 'right'
        valign: 'middle'
    Label:
        font_name: 'mdi'
        text: root.chevron
        font_size: '18sp'
        color: hexc('#9e9e9e')
        size_hint_x: None
        width: dp(22) if root.chevron else 0

<Section>:
    orientation: 'vertical'
    size_hint_y: None
    height: self.minimum_height
    padding: dp(16), dp(12)
    spacing: dp(8)
    canvas.before:
        Color:
            rgba: hexc('#2f2f2f')
        Rectangle:
            texture: app.white
            pos: self.x, self.top - 1
            size: self.width, 1

<RoundBox>:
    # Frames are drawn as two filled shapes (frame colour, then the box inset by 1 px), not as lines:
    # some phones draw stray lines for many rounded Line instructions.
    canvas.before:
        Color:
            rgba: self.outline
        RoundedRectangle:
            texture: app.white
            pos: self.pos
            size: self.size
            radius: [max(min(self.radius, self.width / 2 - 0.5, self.height / 2 - 0.5), 0)]
        Color:
            rgba: hexc('#1c1c1c') if self.outline[3] > 0 else (0, 0, 0, 0)
        RoundedRectangle:
            texture: app.white
            pos: self.x + 1, self.y + 1
            size: max(self.width - 2, 0), max(self.height - 2, 0)
            radius: [max(min(self.radius - 1, self.width / 2 - 1.5, self.height / 2 - 1.5), 0)]
        Color:
            rgba: self.bg
        RoundedRectangle:
            texture: app.white
            pos: (self.x + 1, self.y + 1) if self.outline[3] > 0 else self.pos
            size: (max(self.width - 2, 0), max(self.height - 2, 0)) if self.outline[3] > 0 else self.size
            radius: [max(min(self.radius - (1 if self.outline[3] > 0 else 0), self.width / 2 - 1.5, self.height / 2 - 1.5), 0)]

<IconButton>:
    font_name: 'mdi'
    font_size: '22sp'
    color: hexc('#e1e1e1')
    size_hint: None, None
    size: dp(40), dp(40)

<Stepper>:
    size_hint: None, None
    size: dp(132), dp(38)
    bg: hexc('#282828')
    outline: hexc('#2f2f2f')
    radius: dp(12)
    padding: dp(2)
    IconButton:
        text: app.mdi('minus')
        size: dp(34), dp(34)
        font_size: '18sp'
        disabled: root.value <= root.lo
        opacity: 0.35 if self.disabled else 1
        on_release: root.step(-1)
    Label:
        text: root.display
        bold: True
        font_size: '14sp'
        color: hexc('#e65100') if root.pending else hexc('#e1e1e1')
    IconButton:
        text: app.mdi('plus')
        size: dp(34), dp(34)
        font_size: '18sp'
        disabled: root.value >= root.hi
        opacity: 0.35 if self.disabled else 1
        on_release: root.step(1)

<Chip>:
    orientation: 'vertical'
    size_hint_y: None
    height: dp(74) if self.pic else dp(58)
    padding: dp(4), dp(6)
    spacing: dp(1)
    radius: dp(12)
    bg: (0.9, 0.32, 0, 0.14) if self.on else hexc('#282828')
    outline: hexc('#e65100') if self.on else hexc('#2f2f2f')

<StatBox>:
    orientation: 'vertical'
    Label:
        text: root.em
        font_size: '12sp'
        color: hexc('#9e9e9e')
        size_hint_y: None
        height: dp(16)
    Label:
        text: root.big
        font_size: '19sp'
        bold: True
        color: hexc('#e65100') if root.accent else hexc('#e1e1e1')
        size_hint_y: None
        height: dp(28)
        text_size: self.width, None
        halign: 'center'
        shorten: True
    Label:
        text: root.small
        font_size: '11sp'
        color: hexc('#9e9e9e')
        size_hint_y: None
        height: dp(16)
        text_size: self.width, None
        halign: 'center'
        shorten: True
        shorten_from: 'right'

<Heading@Label>:
    size_hint_y: None
    height: dp(30)
    font_size: '11sp'
    color: hexc('#9e9e9e')
    text_size: self.size
    halign: 'left'
    valign: 'bottom'

<Field@TextInput>:
    multiline: False
    size_hint_y: None
    height: dp(44)
    font_size: '15sp'
    padding: dp(10), dp(12)
    background_normal: ''
    background_active: ''
    background_color: hexc('#282828')
    foreground_color: hexc('#e1e1e1')
    cursor_color: hexc('#e65100')
    hint_text_color: hexc('#777777')

<FlatButton@Button>:
    size_hint_y: None
    height: dp(44)
    font_size: '15sp'
    bold: True
    background_normal: ''
    background_down: ''
    background_color: hexc('#282828')
    color: hexc('#e1e1e1')

<MainScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: 0, app.safe_top, 0, app.safe_bottom
        canvas.before:
            Color:
                rgba: hexc('#111111')
            Rectangle:
                texture: app.white
                pos: self.pos
                size: self.size
        ScrollView:
            id: scroll
            do_scroll_x: False
            bar_width: dp(3)
            BoxLayout:
                id: page
                orientation: 'vertical'
                size_hint_y: None
                height: self.minimum_height
                padding: dp(8), dp(8), dp(8), dp(16)
                RoundBox:
                    id: card
                    orientation: 'vertical'
                    size_hint_y: None
                    height: self.minimum_height
                    bg: hexc('#1c1c1c')
                    radius: dp(14)
                Txt:
                    text: 'BierAlarm ' + app.version
                    font_size: '11sp'
                    color: hexc('#9e9e9e')
                    halign: 'center'
                    padding: 0, dp(12)

<SettingsScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: 0, app.safe_top, 0, app.safe_bottom
        canvas.before:
            Color:
                rgba: hexc('#111111')
            Rectangle:
                texture: app.white
                pos: self.pos
                size: self.size
        BoxLayout:
            size_hint_y: None
            height: dp(56)
            padding: dp(8), dp(8)
            spacing: dp(4)
            IconButton:
                text: app.mdi('close')
                on_release: app.show_main()
            Label:
                text: 'Einstellungen'
                bold: True
                font_size: '19sp'
                text_size: self.size
                halign: 'left'
                valign: 'middle'
                color: hexc('#e1e1e1')
        ScrollView:
            do_scroll_x: False
            BoxLayout:
                id: form
                orientation: 'vertical'
                size_hint_y: None
                height: self.minimum_height
                padding: dp(16), dp(4), dp(16), dp(24)
                spacing: dp(8)
                Heading:
                    text: 'MÄRKTE'
                GridLayout:
                    id: stores
                    cols: 2
                    spacing: dp(6)
                    size_hint_y: None
                    height: self.minimum_height
                Heading:
                    text: 'STARTPUNKT FÜR DEN UMKREIS'
                ToggleButton:
                    id: use_location
                    text: 'Aktuellen Standort verwenden'
                    size_hint_y: None
                    height: dp(44)
                    bold: True
                    background_normal: ''
                    background_down: ''
                    background_color: hexc('#e65100') if self.state == 'down' else hexc('#282828')
                Txt:
                    font_size: '12sp'
                    color: hexc('#9e9e9e')
                    text: 'Oder einen festen Startpunkt eingeben:'
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    Field:
                        id: address
                        hint_text: 'Adresse oder PLZ, z. B. 4400 Steyr'
                        on_text_validate: app.find_address()
                    FlatButton:
                        text: 'Suchen'
                        size_hint_x: None
                        width: dp(90)
                        on_release: app.find_address()
                Txt:
                    id: address_info
                    font_size: '12sp'
                    color: hexc('#9e9e9e')
                    text: ''
                Heading:
                    text: 'REGION (BILLA, INTERSPAR)'
                Spinner:
                    id: region
                    values: app.regions
                    size_hint_y: None
                    height: dp(44)
                    background_normal: ''
                    background_color: hexc('#282828')
                Heading:
                    text: 'LIDL-REGION'
                Spinner:
                    id: lidl_region
                    values: app.lidl_regions
                    size_hint_y: None
                    height: dp(44)
                    background_normal: ''
                    background_color: hexc('#282828')
                Txt:
                    font_size: '12sp'
                    color: hexc('#9e9e9e')
                    text: 'Der Standort bleibt am Handy; für den Straßennamen geht nur eine auf ca. 100 m gerundete Position an OpenStreetMap, eine eingegebene Adresse wird dort gesucht. Die Filialen kommen einmal pro Woche von OpenStreetMap; dabei wird nur ein grob gerundeter Bereich abgefragt. INTERSPAR und HOFER laden ihr PDF-Flugblatt einmal pro Woche (bis ca. 45 MB), am besten im WLAN.'
                Txt:
                    font_size: '12sp'
                    color: hexc('#9e9e9e')
                    text: 'Version ' + app.version
                FlatButton:
                    text: 'Speichern'
                    background_color: hexc('#e65100')
                    on_release: app.save_settings()
"""


class Section(BoxLayout):
    pass


class SecLabel(ButtonBehavior, BoxLayout):
    text = StringProperty("")
    right_text = StringProperty("")
    chevron = StringProperty("")


class RoundBox(BoxLayout):
    bg = ColorProperty((0, 0, 0, 0))
    outline = ColorProperty((0, 0, 0, 0))
    radius = NumericProperty(dp(12))


class TapBox(ButtonBehavior, RoundBox):
    pass


class IconButton(ButtonBehavior, Label):
    pass


class Stepper(RoundBox):
    value = NumericProperty(0)
    lo = NumericProperty(0)
    hi = NumericProperty(100)
    inc = NumericProperty(1)
    display = StringProperty("–")
    pending = BooleanProperty(False)
    on_change = ObjectProperty(None, allownone=True)

    def step(self, direction: int) -> None:
        self.value = round(max(self.lo, min(self.hi, self.value + direction * self.inc)), 2)
        self.pending = True
        if self.on_change:
            self.on_change(self.value)


class Chip(ButtonBehavior, RoundBox):
    on = BooleanProperty(False)
    pic = StringProperty("")


class StatBox(BoxLayout):
    em = StringProperty("")
    big = StringProperty("–")
    small = StringProperty("")
    accent = BooleanProperty(False)


class MainScreen(Screen):
    pass


class SettingsScreen(Screen):
    pass


class MapView(FloatLayout):
    """OpenStreetMap tiles around the start point, the radius circle and the branches (like the card).

    Tiles are cut to the visible part by hand (texture regions) instead of a StencilView,
    which does not clip reliably on every phone.
    """

    def __init__(self, app, **kwargs):  # noqa: ANN001
        super().__init__(**kwargs)
        self.app = app
        self.sig = None
        self.bind(size=lambda *_: self.redraw(), pos=lambda *_: self.redraw())

    def redraw(self, force: bool = False) -> None:
        f = self.app.fetcher
        home, radius = f.home, f.radius_km
        w, h = self.width, self.height
        branches = f.branches()
        sig = (w, h, self.x, self.y, home and (home["lat"], home["lon"]), radius, len(branches))
        if (sig == self.sig and not force) or w < 10:
            return
        self.sig = sig
        self.clear_widgets()  # (canvas.after belongs to the StencilView, so the circle gets its own widget)
        if not home or radius <= 0:
            if home:
                msg = "Umkreis aus – alle Märkte werden gezeigt"
            elif f.settings.get("use_location", True) and not self.app.location_denied:
                msg = "Standort wird gesucht …"
            else:
                msg = "Standort freigeben oder in den Einstellungen einen Startpunkt festlegen"
            self.add_widget(Label(text=msg, color=hexc(TXT2), font_size="13sp", size_hint=(None, None), pos=self.pos,
                                  size=self.size, text_size=(w - dp(32), None), halign="center"))
            return
        lat, lon = home["lat"], home["lon"]
        cos = math.cos(math.radians(lat))
        # map maths in points (dp), so tiles have their normal size on every screen
        scale = dp(1)
        wd, hd = w / scale, h / scale
        zf = math.log2((156543.03 * cos * min(wd, hd) * 0.42) / (radius * 1000))
        z = max(8, min(16, math.ceil(zf)))
        k = min(1.0, 2 ** (zf - z))
        tsize = 256 * k
        n = 256 * 2 ** z

        def px(la, lo):  # noqa: ANN001, ANN202
            s = math.sin(math.radians(la))
            return (lo + 180) / 360 * n * k, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n * k

        cx, cy = px(lat, lon)
        left, top = cx - wd / 2, cy - hd / 2
        maxt = 2 ** z
        layer = Widget(size_hint=(None, None), size=(1, 1), pos=self.pos)
        self.add_widget(layer)
        side = tsize * scale
        for tx in range(math.floor(left / tsize), math.floor((left + wd) / tsize) + 1):
            for ty in range(math.floor(top / tsize), math.floor((top + hd) / tsize) + 1):
                if not 0 <= ty < maxt:
                    continue
                x0 = self.x + (tx * tsize - left) * scale
                y0 = self.top - (ty * tsize - top + tsize) * scale
                ix0, iy0 = max(x0, self.x), max(y0, self.y)
                ix1, iy1 = min(x0 + side, self.right), min(y0 + side, self.top)
                if ix1 <= ix0 or iy1 <= iy0:
                    continue
                part = ((ix0 - x0) / side, (iy0 - y0) / side, (ix1 - ix0) / side, (iy1 - iy0) / side)
                self.app.load_tile(layer, (ix0, iy0, ix1 - ix0, iy1 - iy0), part,
                                   lambda tx=tx, ty=ty: f.tile(z, tx % maxt, ty))
        mpp = 156543.03 * cos / 2 ** z / k
        r = radius * 1000 / mpp * scale
        mx, my = self.center_x, self.center_y
        ring = Widget(size_hint=(None, None), size=(1, 1), pos=(mx, my))
        with ring.canvas:
            Color(0.9, 0.32, 0, 0.08)
            Ellipse(pos=(mx - r, my - r), size=(2 * r, 2 * r), texture=self.app.white)
            Color(*hexc(ORANGE))
            # two thin rings: dashed or thick lines do not draw cleanly on every phone
            Line(circle=(mx, my, r), width=1)
            Line(circle=(mx, my, r - 1), width=1)
        self.add_widget(ring)
        nearest: dict[str, dict] = {}
        for b in branches:
            if b["store"] not in nearest or b["distance_km"] < nearest[b["store"]]["distance_km"]:
                nearest[b["store"]] = b
        for b in sorted(branches, key=lambda b: nearest[b["store"]] is b):
            bx, by = px(b["lat"], b["lon"])
            x, y = (bx - left) * scale, (by - top) * scale
            near = nearest[b["store"]] is b
            size = dp(28) if near else dp(22)
            if not (size / 2 <= x <= w - size / 2 and size / 2 <= y <= h - size / 2):
                continue  # only pins that fit completely on the map
            pin = RoundBox(size_hint=(None, None), size=(size, size), radius=dp(7),
                           bg=hexc(STORE_COLORS.get(b["store"], "#546e7a")),
                           outline=(1, 1, 1, 1) if near else (1, 1, 1, 0.8),
                           pos=(self.x + x - size / 2, self.top - y - size / 2))
            pin.add_widget(Label(text=store_name(b["store"])[:2], font_size="10sp", bold=True, color=(1, 1, 1, 1)))
            self.add_widget(pin)
        home_pin = RoundBox(size_hint=(None, None), size=(dp(30), dp(30)), radius=dp(15), bg=hexc(ORANGE),
                            outline=(1, 1, 1, 1), pos=(mx - dp(15), my - dp(15)))
        home_pin.add_widget(Label(text=ICON["home"], font_name="mdi", font_size="18sp", color=(1, 1, 1, 1)))
        self.add_widget(home_pin)
        attr = RoundBox(size_hint=(None, None), radius=dp(6), bg=(1, 1, 1, 0.75), padding=(dp(4), 0))
        lab = Label(text="© OpenStreetMap-Mitwirkende", font_size="9sp", color=(0.2, 0.2, 0.2, 1))
        lab.texture_update()
        attr.size = (lab.texture_size[0] + dp(8), lab.texture_size[1] + dp(2))
        attr.pos = (self.right - attr.width, self.y)
        attr.add_widget(lab)
        self.add_widget(attr)


class BierAlarmApp(App):
    title = "BierAlarm"
    busy = BooleanProperty(False)
    safe_top = NumericProperty(0)
    safe_bottom = NumericProperty(0)
    regions = ListProperty(BILLA_REGIONS)
    lidl_regions = ListProperty(list(LIDL_REGIONS.values()))
    version = StringProperty(VERSION)  # release version, shown below the list and in the settings

    @property
    def white(self):  # noqa: ANN201
        """Plain 1x1 white texture for colour fills.

        Without it, some iPhone graphics drivers reuse the last map tile as texture for plain
        fills, which shows up as stray dark lines across the card.
        """
        if not hasattr(self, "_white"):
            from kivy.graphics.texture import Texture  # noqa: PLC0415

            self._white = Texture.create(size=(1, 1), colorfmt="rgba")
            self._white.blit_buffer(b"\xff\xff\xff\xff", colorfmt="rgba", bufferfmt="ubyte")
        return self._white

    def mdi(self, name: str) -> str:
        return ICON[name]

    # ------------------------------------------------------------------ setup
    def build(self):
        Window.clearcolor = hexc(BG)
        Builder.load_string(KV)
        self.fetcher = Fetcher(self.user_data_dir)
        self.deals = self.fetcher.cached_deals()
        self.errors = dict(self.fetcher.cache.get("errors") or {})
        self.store_filter = ALL
        self.query = ""
        self.show_all_rows = False
        self.open_beers = False
        self._refresh_ev = None
        self._type_ev = None
        self._new_home = None
        self.location_denied = False
        self._loc_ev = None
        self.sm = ScreenManager(transition=FadeTransition(duration=0.12))
        self.main = MainScreen(name="main")
        self.settings_screen = SettingsScreen(name="settings")
        self.sm.add_widget(self.main)
        self.sm.add_widget(self.settings_screen)
        self._build_card()
        return self.sm

    def on_start(self):
        self._read_safe_area()
        self._ask_permissions()
        self.render()
        self.refresh()

    def on_resume(self):
        self.locate()
        self.refresh()

    def _build_card(self) -> None:
        card = self.main.ids.card

        # header: icon (tap = load again), title, alarm pill, settings
        hdr = BoxLayout(size_hint_y=None, height=dp(72), padding=(dp(16), dp(14), dp(6), dp(10)), spacing=dp(12))
        self.ic = TapBox(size_hint=(None, None), size=(dp(44), dp(44)), radius=dp(22))
        self.ic_label = Label(font_name="mdi", font_size="26sp")
        self.ic.add_widget(self.ic_label)
        self.ic.bind(on_release=lambda *_: self.refresh(force=True))
        hdr.add_widget(self.ic)
        ttl = BoxLayout(orientation="vertical")
        ttl.add_widget(fit(Label(text="BierAlarm", bold=True, font_size="17sp", color=hexc(TXT), halign="left",
                                 valign="bottom", size_hint_y=0.55)))
        self.sub = fit(Label(font_size="12sp", color=hexc(TXT2), halign="left", valign="top", size_hint_y=0.45,
                             shorten=True, shorten_from="right"))
        ttl.add_widget(self.sub)
        hdr.add_widget(ttl)
        self.pill = RoundBox(size_hint=(None, None), height=dp(28), width=dp(110), radius=dp(14))
        self.pill_label = Label(font_size="12sp", bold=True)
        self.pill.add_widget(self.pill_label)
        self.pill_box = BoxLayout(orientation="vertical", size_hint_x=None, width=dp(110), padding=(0, dp(8)))
        self.pill_box.add_widget(self.pill)
        hdr.add_widget(self.pill_box)
        cog = IconButton(text=ICON["cog"], color=hexc(TXT2))
        cog.bind(on_release=lambda *_: self.show_settings())
        hdr.add_widget(cog)
        card.add_widget(hdr)

        # discounts on all beer ('bis zu 25 % auf Bier'), only while one is running
        self.promo_sec = Section()
        self.promo_box = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
        self.promo_box.bind(minimum_height=self.promo_box.setter("height"))
        self.promo_sec.add_widget(self.promo_box)
        self.card_header = hdr

        # best prices
        sec = Section()
        big = BoxLayout(size_hint_y=None, height=dp(62), spacing=dp(6))
        self.stat_k = StatBox(em="Billigste 20er-Kiste", accent=True)
        self.stat_l = StatBox(em="Literpreis")
        self.stat_m = StatBox(em="Märkte")
        for w in (self.stat_k, self.stat_l, self.stat_m):
            big.add_widget(w)
        sec.add_widget(big)
        card.add_widget(sec)

        # radius: map, start point, − / +
        sec = Section()
        self.lbl_u = SecLabel(text="Umkreis")
        sec.add_widget(self.lbl_u)
        frame = RoundBox(size_hint_y=None, height=dp(220), bg=hexc(SEC), outline=hexc(DIV), radius=dp(12), padding=1)
        self.map = MapView(self)
        frame.add_widget(self.map)
        sec.add_widget(frame)
        urow = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(10))
        urow.add_widget(Label(text=ICON["home_marker"], font_name="mdi", font_size="22sp", color=hexc(ORANGE),
                              size_hint_x=None, width=dp(26)))
        addr = BoxLayout(orientation="vertical")
        self.addr_em = fit(Label(text="Startpunkt", font_size="12sp", color=hexc(TXT2), halign="left", valign="bottom"))
        addr.add_widget(self.addr_em)
        self.addr = fit(Label(font_size="14sp", bold=True, color=hexc(TXT), halign="left", valign="top", shorten=True,
                              shorten_from="right"))
        addr.add_widget(self.addr)
        urow.add_widget(addr)
        self.radius_step = Stepper(lo=0, hi=100, inc=1, on_change=self._radius_changed)
        step_box = BoxLayout(size_hint_x=None, width=dp(132), padding=(0, dp(3)))
        step_box.add_widget(self.radius_step)
        urow.add_widget(step_box)
        sec.add_widget(urow)
        card.add_widget(sec)

        # filter: search and market chips
        sec = Section()
        sec.add_widget(SecLabel(text="Filter"))
        search = RoundBox(size_hint_y=None, height=dp(42), bg=hexc(SEC), outline=hexc(DIV), radius=dp(12),
                          padding=(dp(10), 0), spacing=dp(6))
        search.add_widget(Label(text=ICON["magnify"], font_name="mdi", font_size="18sp", color=hexc(TXT2),
                                size_hint_x=None, width=dp(20)))
        self.q = TextInput(hint_text="Suchen, z. B. Urtyp", multiline=False, background_normal="", background_active="",
                           background_color=(0, 0, 0, 0), foreground_color=hexc(TXT), hint_text_color=hexc("#777777"),
                           cursor_color=hexc(ORANGE), font_size="15sp", padding=(0, dp(11)))
        self.q.bind(text=self._typed)
        search.add_widget(self.q)
        self.qx = IconButton(text=ICON["close"], color=hexc(TXT2), font_size="18sp", size=(dp(30), dp(42)), opacity=0)
        self.qx.bind(on_release=lambda *_: setattr(self.q, "text", ""))
        search.add_widget(self.qx)
        sec.add_widget(search)
        self.store_chips = GridLayout(cols=4, spacing=dp(6), size_hint_y=None)
        self.store_chips.bind(minimum_height=self.store_chips.setter("height"))
        sec.add_widget(self.store_chips)
        card.add_widget(sec)

        # deals
        sec = Section()
        self.lbl_a = SecLabel(text="Aktionen")
        sec.add_widget(self.lbl_a)
        self.rows = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
        self.rows.bind(minimum_height=self.rows.setter("height"))
        sec.add_widget(self.rows)
        self.more = Factory.FlatButton(text="", font_size="13sp", bold=False, color=hexc(TXT2),
                                       background_color=(0, 0, 0, 0), height=dp(34))
        self.more.bind(on_release=self._toggle_rows)
        sec.add_widget(self.more)
        card.add_widget(sec)

        # notify for: price alarm and beer chips grouped by brand
        sec = Section()
        self.lbl_b = SecLabel(text="Benachrichtigen bei", chevron=ICON["chevron_down"])
        self.lbl_b.bind(on_release=self._toggle_beers)
        sec.add_widget(self.lbl_b)
        lim = BoxLayout(size_hint_y=None, height=dp(52), spacing=dp(10), padding=(0, 0, 0, dp(8)))
        lim.add_widget(Label(text=ICON["bell_ring_outline"], font_name="mdi", font_size="22sp", color=hexc(ORANGE),
                             size_hint_x=None, width=dp(26)))
        lbox = BoxLayout(orientation="vertical")
        lbox.add_widget(fit(Label(text="Preis-Alarm für jedes Bier", font_size="12sp", color=hexc(TXT2), halign="left",
                                  valign="bottom")))
        self.ltx = fit(Label(font_size="13sp", bold=True, color=hexc(TXT), halign="left", valign="top", shorten=True,
                             shorten_from="right"))
        lbox.add_widget(self.ltx)
        lim.add_widget(lbox)
        self.limit_step = Stepper(lo=0, hi=50, inc=0.5, on_change=self._limit_changed)
        sb = BoxLayout(size_hint_x=None, width=dp(132), padding=(0, dp(3)))
        sb.add_widget(self.limit_step)
        lim.add_widget(sb)
        sec.add_widget(lim)
        self.brands = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        self.brands.bind(minimum_height=self.brands.setter("height"))
        sec.add_widget(self.brands)
        self.beer_toggle = Factory.FlatButton(font_size="13sp", bold=False, color=hexc(TXT2), height=dp(36),
                                              background_color=(0, 0, 0, 0))
        self.beer_toggle.bind(on_release=self._toggle_beers)
        sec.add_widget(self.beer_toggle)
        card.add_widget(sec)

        # diagnosis, only when a source fails
        self.diag_sec = Section()
        self.diag_sec.add_widget(SecLabel(text="Diagnose"))
        self.diag = GridLayout(cols=2, spacing=dp(8), size_hint_y=None)
        self.diag.bind(minimum_height=self.diag.setter("height"))
        self.diag_sec.add_widget(self.diag)
        self.card = card

    # ---------------------------------------------------------------- refresh
    def refresh(self, force: bool = False) -> None:
        if self.busy:
            return
        updated = self.fetcher.cache.get("updated")
        if not force and updated and datetime.now() - datetime.fromisoformat(updated) < AUTO_REFRESH:
            return
        self.busy = True
        self.render_header()
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _refresh_worker(self) -> None:
        try:
            deals, errors, new = self.fetcher.refresh()
        except Exception as err:  # noqa: BLE001
            Clock.schedule_once(lambda _dt: self._done(self.deals, {"app": str(err)}, []))
            return
        Clock.schedule_once(lambda _dt: self._done(deals, errors, new))

    def _done(self, deals, errors, new) -> None:  # noqa: ANN001
        self.busy = False
        self.deals = deals
        self.errors = errors
        self.radius_step.pending = False
        self.render()
        promos = getattr(self.fetcher, "new_promos", [])
        if new or promos:
            self._notify(new, promos)

    def _later(self, seconds: float = 1.2) -> None:
        """− / + like in the card: change at once, load after a short pause."""
        if self._refresh_ev:
            self._refresh_ev.cancel()
        self._refresh_ev = Clock.schedule_once(lambda _dt: self.refresh(force=True), seconds)

    def _radius_changed(self, value: float) -> None:
        self.fetcher.settings["radius_km"] = value
        self.fetcher.save_settings()
        self.render_radius()
        self.render_header()
        self._later()

    def _limit_changed(self, value: float) -> None:
        self.fetcher.settings["max_crate_price"] = value
        self.fetcher.save_settings()
        self.limit_step.pending = False
        self.render_header()
        self.render_beers()

    def _typed(self, _w, text: str) -> None:  # noqa: ANN001
        self.query = text.strip().lower()
        self.qx.opacity = 1 if text else 0
        if self._type_ev:
            self._type_ev.cancel()
        self._type_ev = Clock.schedule_once(lambda _dt: self.render_rows(), 0.25)

    def _toggle_rows(self, *_):  # noqa: ANN002, ANN202
        self.show_all_rows = not self.show_all_rows
        self.render_rows()

    def _toggle_beers(self, *_):  # noqa: ANN002, ANN202
        self.open_beers = not self.open_beers
        self.render_beers()

    # ----------------------------------------------------------------- render
    def render(self) -> None:
        self.render_header()
        self.render_promos()
        self.render_stats()
        self.render_radius()
        self.render_store_chips()
        self.render_rows()
        self.render_beers()
        self.render_diag()

    def render_promos(self) -> None:
        groups = group_promos(self.fetcher.promos())
        self.promo_box.clear_widgets()
        for group in groups:
            head, sub = promo_text(group)
            # a tap opens the leaflet page with the discount
            url = next((p.url for p in group if p.url and p.url.startswith("https://")), None)
            box = (TapBox if url else RoundBox)(
                size_hint_y=None, padding=(dp(12), dp(8)), spacing=dp(10), radius=dp(12),
                bg=(0.9, 0.32, 0, 0.14), outline=(0.9, 0.32, 0, 0.55))
            if url:
                box.bind(on_release=lambda *_args, url=url: webbrowser.open(url))
            box.add_widget(Label(text=ICON["sale"], font_name="mdi", font_size="26sp", color=hexc(ORANGE),
                                 size_hint_x=None, width=dp(28)))
            col = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(2))
            title = Label(text=head, bold=True, font_size="14sp", color=hexc(ORANGE), halign="left", size_hint_y=None)
            note = Label(text=sub, font_size="11sp", color=hexc(TXT2), halign="left", size_hint_y=None)
            for lab in (title, note):
                lab.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                         texture_size=lambda w, t: setattr(w, "height", t[1]))
                col.add_widget(lab)
            col.bind(minimum_height=col.setter("height"))
            box.add_widget(col)
            col.bind(height=lambda c, h, box=box: setattr(box, "height", h + dp(16)))
            self.promo_box.add_widget(box)
        shown = self.promo_sec.parent is not None
        if groups and not shown:
            self.card.add_widget(self.promo_sec, index=len(self.card.children) - 1)  # right below the header
        elif not groups and shown:
            self.card.remove_widget(self.promo_sec)

    def _crate_deals(self) -> list:
        """Deals with a crate price, without the hidden beers."""
        return [d for d in self.fetcher.visible(self.deals) if d.price_per_crate is not None]

    def render_header(self) -> None:
        f = self.fetcher
        deals = self._crate_deals()
        hits = sum(1 for d in deals if f.is_match(d))
        n_err = len(self.errors)
        updated = f.cache.get("updated")
        when = datetime.fromisoformat(updated).strftime("%H:%M") if updated else None
        parts = ["pro 20er-Kiste"]
        if f.radius_km and f.home:
            parts.append(f"Umkreis {num(f.radius_km, 0)} km")
        parts.append("lädt …" if self.busy else when or "")
        self.sub.text = " · ".join(p for p in parts if p)
        if not deals and not updated:
            txt, col = ("Lädt …" if self.busy else "Keine Daten"), TXT2
        elif hits:
            txt, col = f"{hits} {'Alarm' if hits == 1 else 'Alarme'}", ORANGE
        elif n_err:
            txt, col = f"{n_err} {'Quelle gestört' if n_err == 1 else 'Quellen gestört'}", WARN
        else:
            txt, col = "Keine Alarme", "#4caf50"
        c = hexc(col)
        self.pill_label.text = txt
        self.pill_label.color = c
        self.pill.bg = (c[0], c[1], c[2], 0.16)
        self.pill_label.texture_update()
        self.pill.width = self.pill_box.width = self.pill_label.texture_size[0] + dp(22)
        self.ic_label.text = ICON["bottle"] if hits else ICON["bottle_outline"]
        self.ic_label.color = c
        self.ic.bg = (c[0], c[1], c[2], 0.15)
        Animation.cancel_all(self.ic_label)
        self.ic_label.opacity = 1
        if hits or self.busy:
            anim = Animation(opacity=0.55, duration=1.2) + Animation(opacity=1, duration=1.2)
            anim.repeat = True
            anim.start(self.ic_label)

    def render_stats(self) -> None:
        deals = self._crate_deals()
        if deals:
            top = min(deals, key=lambda d: d.price_per_crate)
            self.stat_k.big = euro(top.price_per_crate)
            self.stat_k.small = f"{store_name(top.store)} · {top.title}"
            best = min((d for d in deals if d.price_per_liter), key=lambda d: d.price_per_liter, default=None)
            self.stat_l.big = f"{num(best.price_per_liter, 2)} €/l" if best else "–"
            self.stat_l.small = (best.package or "") if best else ""
        else:
            self.stat_k.big, self.stat_k.small, self.stat_l.big, self.stat_l.small = "–", "", "–", ""
        shops = {d.store for d in deals}
        away = [store_name(s) for s in self.fetcher.cache.get("out_of_range") or []]
        self.stat_m.big = str(len(shops)) if shops else "–"
        self.stat_m.small = f"{len(self.fetcher.visible(self.deals))} Aktionen" + (f" · {len(away)} zu weit" if away else "")

    def render_radius(self) -> None:
        f = self.fetcher
        r = f.radius_km
        self.radius_step.value = r
        self.radius_step.display = f"{num(r, 0)} km" if r else "aus"
        home = f.home or {}
        located = home.get("source") == "device"
        self.addr_em.text = "Startpunkt · aktueller Standort" if located else "Startpunkt"
        if home:
            self.addr.text = home.get("address") or "Aktueller Standort"
        elif f.settings.get("use_location", True) and not self.location_denied:
            self.addr.text = "Standort wird gesucht …"
        else:
            self.addr.text = "Noch nicht festgelegt – Einstellungen"
        n = len(f.branches())
        self.lbl_u.right_text = "wird geändert …" if self.radius_step.pending else (f"{n} Filialen" if n else "")
        self.map.redraw(force=True)

    def render_store_chips(self) -> None:
        f = self.fetcher
        away = f.cache.get("out_of_range") or []
        options = [ALL] + [store_name(s) for s in f.settings.get("stores", [])]
        if self.store_filter not in options:
            self.store_filter = ALL
        self.store_chips.clear_widgets()
        by_name = {store_name(s): s for s in ALL_STORES}
        for name in options:
            store = by_name.get(name)
            dist = f.distance(store) if store else None
            sub = f"{num(dist)} km" if dist is not None else ("zu weit" if store in away else "")
            chip = self._chip(ICON["store_search"] if name == ALL else ICON["store"], name, sub, name == self.store_filter)
            chip.bind(on_release=lambda _c, name=name: self._pick_store(name))
            self.store_chips.add_widget(chip)

    def _pick_store(self, name: str) -> None:
        self.store_filter = name
        self.render_store_chips()
        self.render_rows()

    def _chip(self, icon: str, label: str, sub: str, on: bool, pic: str | None = None) -> Chip:
        chip = Chip(on=on, pic=pic or "")
        color = hexc(ORANGE) if on else hexc(TXT2)
        if pic:
            box = FloatLayout(size_hint_y=None, height=dp(38))
            img = Image(size_hint=(None, None), size=(dp(36), dp(36)), fit_mode="contain", opacity=0)
            box.add_widget(img)
            bell = Label(text=icon, font_name="mdi", font_size="14sp", color=color, size_hint=(None, None),
                         size=(dp(16), dp(16)))
            box.add_widget(bell)

            def place(*_):  # noqa: ANN002, ANN202
                img.pos = (box.center_x - dp(18), box.y)
                bell.pos = (box.right - dp(18), box.top - dp(14))

            box.bind(pos=place, size=place)
            self.load_file(img, lambda: self.fetcher.file(pic), white=True)
            chip.add_widget(box)
        else:
            chip.add_widget(Label(text=icon, font_name="mdi", font_size="18sp", color=color, size_hint_y=None, height=dp(20)))
        name = Label(text=label, font_size="12sp", bold=on, color=color, size_hint_y=None, height=dp(16), shorten=True,
                     halign="center")
        name.bind(width=lambda w, v: setattr(w, "text_size", (v, None)))
        chip.add_widget(name)
        if sub:
            chip.add_widget(Label(text=sub, font_size="10sp", color=color, opacity=0.8, size_hint_y=None, height=dp(13)))
        return chip

    def render_rows(self) -> None:
        deals = self._crate_deals()
        q, store = self.query, self.store_filter
        shown = [
            d for d in deals
            if (store == ALL or store_name(d.store) == store)
            and (not q or q in " ".join(str(x) for x in (store_name(d.store), d.brand, d.title, d.package, d.condition) if x).lower())
        ]
        self.lbl_a.right_text = f"{len(deals)} gesamt" if len(shown) == len(deals) else f"{len(shown)} von {len(deals)}"
        self.rows.clear_widgets()
        if not shown:
            if deals:
                msg = "Gerade keine Aktion" + (f" für „{self.query}“" if q else "") + (f" bei {store}" if store != ALL else "") + "."
            else:
                msg = "Flugblätter werden geladen …" if self.busy else "Noch keine Aktionen geladen."
            self.rows.add_widget(Label(text=msg, color=hexc(TXT2), font_size="13sp", size_hint_y=None, height=dp(40)))
        lo = min((d.price_per_crate for d in deals), default=0)
        hi = max((d.price_per_crate for d in deals), default=1)
        limit = len(shown) if self.show_all_rows else MAX_ROWS
        for d in shown[:limit]:
            self.rows.add_widget(self._row(d, lo, hi))
        extra = len(shown) - limit
        if extra > 0:
            self.more.text = f"… und {extra} weitere zeigen"
        elif self.show_all_rows and len(shown) > MAX_ROWS:
            self.more.text = "Weniger zeigen"
        else:
            self.more.text = ""
        self.more.height = dp(34) if self.more.text else 0
        self.more.opacity = 1 if self.more.text else 0

    def _row(self, d, lo: float, hi: float) -> TapBox:  # noqa: ANN001
        f = self.fetcher
        fav = f.is_favorite(d)
        row = TapBox(orientation="vertical", size_hint_y=None, height=dp(66), padding=(dp(10), dp(8), dp(10), dp(8)),
                     spacing=dp(6), bg=hexc(SEC), outline=(0.9, 0.32, 0, 0.55) if fav else (0, 0, 0, 0))
        top = BoxLayout(spacing=dp(8))
        badge = RoundBox(size_hint=(None, None), height=dp(22), radius=dp(8),
                         bg=hexc(STORE_COLORS.get(d.store, "#546e7a")))
        bl = Label(text=store_name(d.store), font_size="10sp", bold=True, color=(1, 1, 1, 1))
        bl.texture_update()
        badge.width = bl.texture_size[0] + dp(14)
        badge.add_widget(bl)
        bbox = BoxLayout(size_hint_x=None, width=badge.width, padding=(0, dp(6)))
        bbox.add_widget(badge)
        top.add_widget(bbox)
        info = d.as_dict()
        alcohol = info.get("alcohol")
        alc = None
        if alcohol is not None:
            alc = "alkoholfrei" if not alcohol else ("ca. " if info.get("alcohol_typical") else "") + f"{num(alcohol)} % vol"
        dist = f.distance(d.store)
        meta = " · ".join(x for x in (
            d.package if d.package and d.package not in d.title else None, alc, d.condition,
            f"{num(dist)} km" if dist is not None else None) if x)
        nm = BoxLayout(orientation="vertical")
        for text, size, bold, col in ((d.title, "14sp", True, TXT), (meta or " ", "11sp", False, TXT2)):
            nm.add_widget(fit(Label(text=text, font_size=size, bold=bold, color=hexc(col), halign="left", valign="middle",
                                    shorten=True, shorten_from="right", max_lines=1)))
        top.add_widget(nm)
        if fav:
            top.add_widget(Label(text=ICON["bell_ring"], font_name="mdi", font_size="18sp", color=hexc(ORANGE),
                                 size_hint_x=None, width=dp(20)))
        until = short_date(d.valid_to)
        pr = BoxLayout(orientation="vertical", size_hint_x=None, width=dp(104))
        for text, size, bold, col in (
            (euro(d.price_per_crate), "15sp", True, ORANGE if fav else TXT),
            (euro(d.price) + (f" · bis {until}" if until else ""), "11sp", False, TXT2),
        ):
            pr.add_widget(fit(Label(text=text, font_size=size, bold=bold, color=hexc(col), halign="right", valign="middle",
                                    shorten=True)))
        top.add_widget(pr)
        row.add_widget(top)
        # price bar like the card: green = cheap, orange = middle, grey = dear, alarm colour for favourites
        base = lo - (hi - lo) * 0.15
        pct = 0 if hi <= lo else max(4, min(100, (d.price_per_crate - base) / (hi - base) * 100))
        bar = ORANGE if fav else GREEN if pct < 45 else WARN if pct < 75 else "#8a8a8a"
        track = RoundBox(size_hint_y=None, height=dp(5), radius=dp(3), bg=hexc(DIV))
        track.add_widget(RoundBox(size_hint=(pct / 100, 1), radius=dp(3), bg=hexc(bar)))
        track.add_widget(BoxLayout(size_hint=(1 - pct / 100, 1)))
        row.add_widget(track)
        if d.url and d.url.startswith("https://"):
            row.bind(on_release=lambda *_: webbrowser.open(d.url))
        return row

    def render_beers(self) -> None:
        f = self.fetcher
        favs = {b.lower() for b in f.favorites}
        hidden = {b.lower() for b in f.excluded}
        beers = f.beer_names
        on = [b for b in beers if b.lower() in favs and b.lower() not in hidden]
        off = sum(1 for b in beers if b.lower() in hidden)
        self.lbl_b.right_text = (f"{len(on)} {'Sorte' if len(on) == 1 else 'Sorten'}" if on else "nichts gewählt") + (
            f" · {off} ausgeblendet" if off else "")
        self.lbl_b.chevron = ICON["chevron_up"] if self.open_beers else ICON["chevron_down"]
        lim = float(f.settings.get("max_crate_price") or 0)
        self.limit_step.value = lim
        self.limit_step.display = euro(lim) if lim else "aus"
        self.ltx.text = f"wenn die 20er-Kiste höchstens {euro(lim)} kostet" if lim else "aus – nur die gewählten Sorten"
        self.beer_toggle.text = "Nur aktive zeigen" if self.open_beers else f"Alle {len(beers)} Sorten zeigen"
        self.brands.clear_widgets()
        groups: dict[str, list[str]] = {}
        for beer in beers:
            if self.open_beers or (beer.lower() in favs and beer.lower() not in hidden):
                groups.setdefault(beer.split(" ")[0], []).append(beer)
        if not groups:
            self.brands.add_widget(Label(text="Noch keine Sorte aktiv. Aufklappen und Sorten wählen.", color=hexc(TXT2),
                                         font_size="13sp", size_hint_y=None, height=dp(30)))
        for brand, items in groups.items():
            grp = BoxLayout(spacing=dp(10), size_hint_y=None)
            active = any(b.lower() in favs and b.lower() not in hidden for b in items)
            name = Label(text=brand, font_size="13sp", bold=True, color=hexc(ORANGE if active else TXT), size_hint_x=None,
                         width=dp(84), halign="left", valign="top", shorten=True)
            name.bind(size=lambda w, s: setattr(w, "text_size", (s[0], max(s[1] - dp(10), 1))))
            grp.add_widget(name)
            grid = GridLayout(cols=3, spacing=dp(6), size_hint_y=None)
            grid.bind(minimum_height=grid.setter("height"))
            with_pic = any(f.beer_image(b) for b in items)
            chip_h = dp(74) if with_pic else dp(58)
            for beer in items:
                gone = beer.lower() in hidden
                is_on = beer.lower() in favs and not gone
                _brand, _, sort = beer.partition(" ")
                count = f.deals_for(beer, f.visible(self.deals))
                icon = ICON["eye_off"] if gone else ICON["bell_ring"] if is_on else ICON["bell_outline"]
                chip = self._chip(icon, sort or "alle Sorten", f"{count} in Aktion" if count and not gone else "",
                                  is_on, f.beer_image(beer))
                if gone:
                    chip.opacity = 0.45
                    chip.disabled = True
                else:
                    chip.bind(on_release=lambda _c, beer=beer, is_on=is_on: self._flip_beer(beer, not is_on))
                chip.height = chip_h
                if not self.open_beers:
                    grid.add_widget(chip)
                    continue
                # open list: an 'ausblenden' checkbox below every type
                cell = BoxLayout(orientation="vertical", spacing=dp(2), size_hint_y=None, height=chip_h + dp(24))
                cell.add_widget(chip)
                row = BoxLayout(size_hint_y=None, height=dp(22), spacing=dp(2))
                box = CheckBox(active=gone, size_hint_x=None, width=dp(22), color=hexc(ORANGE))
                box.bind(active=lambda _b, value, beer=beer: self._hide_beer(beer, value))
                row.add_widget(box)
                row.add_widget(Label(text="ausblenden", font_size="11sp", color=hexc(TXT2), halign="left", valign="middle",
                                     text_size=(None, None)))
                cell.add_widget(row)
                grid.add_widget(cell)
            filler = chip_h + (dp(24) if self.open_beers else 0)
            for _ in range(-len(items) % 3):  # keep the chip width when a brand has fewer than 3 types
                grid.add_widget(Widget(size_hint_y=None, height=filler))
            grp.add_widget(grid)
            grid.bind(height=lambda g, h, grp=grp: setattr(grp, "height", h))
            self.brands.add_widget(grp)

    def _flip_beer(self, beer: str, on: bool) -> None:
        self.fetcher.set_favorite(beer, on)
        self.render_beers()
        self.render_rows()
        self.render_header()

    def _hide_beer(self, beer: str, on: bool) -> None:
        """'ausblenden': the beer leaves the list, the best prices and the alarms."""
        self.fetcher.set_excluded(beer, on)
        # after the touch has ended: rebuilding removes the checkbox that was just tapped
        Clock.schedule_once(lambda _dt: (self.render_beers(), self.render_rows(), self.render_header()), 0)

    def render_diag(self) -> None:
        names = {"billa": "BILLA", "umkreis": "Umkreis", "app": "App"}
        self.diag.clear_widgets()
        for key, msg in self.errors.items():
            tile = RoundBox(orientation="vertical", size_hint_y=None, height=dp(64), padding=dp(10), bg=hexc(SEC),
                            outline=(0.78, 0.16, 0.16, 0.5))
            for text, size, bold, col in ((names.get(key, store_name(key)), "11sp", False, TXT2),
                                          ("Fehler", "14sp", True, RED), (msg, "10sp", False, TXT2)):
                tile.add_widget(fit(Label(text=text, font_size=size, bold=bold, color=hexc(col), halign="left",
                                          valign="middle", shorten=True, shorten_from="right")))
            self.diag.add_widget(tile)
        if self.errors and self.diag_sec.parent is None:
            self.card.add_widget(self.diag_sec)
        elif not self.errors and self.diag_sec.parent is not None:
            self.card.remove_widget(self.diag_sec)

    # ---------------------------------------------------------------- images
    def load_tile(self, layer: Widget, rect: tuple, part: tuple, fetch) -> None:  # noqa: ANN001
        """Map tile in the background; only the visible part (fractions of the tile) is drawn."""

        def work():  # noqa: ANN202
            try:
                path = fetch()
            except Exception:  # noqa: BLE001
                return
            Clock.schedule_once(lambda _dt: show(path))

        def show(path):  # noqa: ANN001, ANN202
            try:
                from kivy.core.image import Image as CoreImage  # noqa: PLC0415

                tex = CoreImage(path).texture
            except Exception:  # noqa: BLE001
                return
            fx, fy, fw, fh = part
            region = tex.get_region(fx * tex.width, fy * tex.height, fw * tex.width, fh * tex.height)
            with layer.canvas:
                Color(0.62, 0.62, 0.62, 1)
                Rectangle(texture=region, pos=rect[:2], size=rect[2:])

        threading.Thread(target=work, daemon=True).start()

    def load_file(self, img: Image, fetch, white: bool = False) -> None:  # noqa: ANN001
        """Download in the background, then show it; a picture that fails stays hidden."""

        def work():  # noqa: ANN202
            try:
                path = fetch()
            except Exception:  # noqa: BLE001
                return
            Clock.schedule_once(lambda _dt: show(path))

        def show(path):  # noqa: ANN001, ANN202
            try:
                img.source = path
                if img.texture is None:
                    return
            except Exception:  # noqa: BLE001
                return
            if white:  # product photos on a white tile, like in the card
                with img.canvas.before:
                    Color(1, 1, 1, 1)
                    rect = RoundedRectangle(pos=img.pos, size=img.size, radius=[dp(8)], texture=self.white)
                img.bind(pos=lambda w, p: setattr(rect, "pos", p))
            img.opacity = 1

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------- settings
    def show_settings(self) -> None:
        s = self.fetcher.settings
        ids = self.settings_screen.ids
        ids.stores.clear_widgets()
        for store in ALL_STORES:
            button = ToggleButton(text=store_name(store), state="down" if store in s["stores"] else "normal",
                                  size_hint_y=None, height=dp(44), background_normal="", background_down="", bold=True)
            button.store = store
            button.bind(state=self._color_toggle)
            self._color_toggle(button, button.state)
            ids.stores.add_widget(button)
        ids.region.text = s.get("region") or "Wien"
        ids.lidl_region.text = LIDL_REGIONS.get(str(s.get("lidl_region", "1")), LIDL_REGIONS["1"])
        home = self.fetcher.home
        ids.use_location.state = "down" if s.get("use_location", True) else "normal"
        ids.address.text = ""
        if home:
            where = "aktueller Standort" if home.get("source") == "device" else "feste Adresse"
            ids.address_info.text = f"Jetzt: {home['address']} ({where})"
        else:
            ids.address_info.text = "Noch kein Startpunkt – ohne ihn gibt es keinen Umkreis."
        self._new_home = None
        self.sm.current = "settings"

    @staticmethod
    def _color_toggle(button, state) -> None:  # noqa: ANN001
        button.background_color = hexc(ORANGE) if state == "down" else hexc(SEC)

    def find_address(self) -> None:
        ids = self.settings_screen.ids
        query = ids.address.text.strip()
        if not query:
            return
        ids.address_info.text = "Wird gesucht …"

        def work():  # noqa: ANN202
            try:
                found = self.fetcher.geocode(query)
                text = f"Gefunden: {found['address']} – mit „Speichern“ übernehmen"
            except Exception as err:  # noqa: BLE001
                found, text = None, f"Nicht gefunden: {err}"
            Clock.schedule_once(lambda _dt: self._found(found, text))

        threading.Thread(target=work, daemon=True).start()

    def _found(self, found, text: str) -> None:  # noqa: ANN001
        self._new_home = found
        self.settings_screen.ids.address_info.text = text

    def save_settings(self) -> None:
        ids = self.settings_screen.ids
        s = self.fetcher.settings
        before = (sorted(s["stores"]), s.get("region"), s.get("lidl_region"), s.get("home"), s.get("use_location"))
        s["stores"] = [b.store for b in reversed(ids.stores.children) if b.state == "down"]
        s["region"] = ids.region.text
        s["lidl_region"] = next((k for k, v in LIDL_REGIONS.items() if v == ids.lidl_region.text), "1")
        use_location = ids.use_location.state == "down"
        if self._new_home:
            # an address entered by hand wins over the device position
            s["home"] = self._new_home
            use_location = False
            if not s.get("radius_km"):
                s["radius_km"] = 5
        elif use_location and not s.get("use_location", True) and (s.get("home") or {}).get("source") == "address":
            s["home"] = None  # back to the device position
        s["use_location"] = use_location
        self.fetcher.save_settings()
        self.show_main()
        if before != (sorted(s["stores"]), s.get("region"), s.get("lidl_region"), s.get("home"), s.get("use_location")):
            self.render()
            self.refresh(force=True)
            self.locate()

    def show_main(self) -> None:
        self.sm.current = "main"

    # ---------------------------------------------------------- platform bits
    def _read_safe_area(self) -> None:
        """iPhone: keep clear of the notch / Dynamic Island and the home indicator."""
        if platform != "ios":
            return
        top, bottom = 50, 30
        try:
            from pyobjus import autoclass  # noqa: PLC0415

            insets = autoclass("UIApplication").sharedApplication().keyWindow.safeAreaInsets
            top, bottom = insets.top or top, insets.bottom or bottom
        except Exception:  # noqa: BLE001
            pass
        self.safe_top, self.safe_bottom = dp(top), dp(bottom)

    def _ask_permissions(self) -> None:
        """Notifications and location; the location is looked up once the answer is there."""
        try:
            if platform == "ios":
                from pyobjus import autoclass  # noqa: PLC0415

                autoclass("BANotifier").requestPermission()
            elif platform == "android":
                from android.permissions import Permission, request_permissions  # noqa: PLC0415

                request_permissions(
                    [Permission.POST_NOTIFICATIONS, Permission.ACCESS_COARSE_LOCATION, Permission.ACCESS_FINE_LOCATION],
                    lambda *_: Clock.schedule_once(lambda _dt: self.locate()),
                )
                return
        except Exception:  # noqa: BLE001 - older systems: no runtime permission needed
            pass
        self.locate()

    # --------------------------------------------------------------- location
    def locate(self) -> None:
        """Ask the phone for its position (only when 'Aktuellen Standort verwenden' is on)."""
        if not self.fetcher.settings.get("use_location", True) or self._loc_ev:
            return
        if platform == "ios":
            try:
                from pyobjus import autoclass  # noqa: PLC0415

                loc = autoclass("BALocation")
                loc.start()
            except Exception:  # noqa: BLE001
                return
            tries = {"n": 0}

            def poll(_dt):  # noqa: ANN001, ANN202
                tries["n"] += 1
                if loc.hasFix():
                    self._located(loc.latitude(), loc.longitude())
                elif loc.denied():
                    self._no_location()
                elif tries["n"] < 30:
                    return True
                self._loc_ev = None
                return False

            self._loc_ev = Clock.schedule_interval(poll, 1)
        elif platform == "android":
            self._android_location()

    def _android_location(self) -> None:
        try:
            from android.permissions import Permission, check_permission  # noqa: PLC0415
            from jnius import autoclass  # noqa: PLC0415

            if not (check_permission(Permission.ACCESS_COARSE_LOCATION) or check_permission(Permission.ACCESS_FINE_LOCATION)):
                self._no_location()
                return
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            manager = activity.getSystemService(autoclass("android.content.Context").LOCATION_SERVICE)
            best = None
            for provider in manager.getProviders(True).toArray():
                loc = manager.getLastKnownLocation(provider)
                if loc is not None and (best is None or loc.getTime() > best.getTime()):
                    best = loc
            if best is not None:
                self._located(best.getLatitude(), best.getLongitude())
                return
            from plyer import gps  # noqa: PLC0415 - no position known yet: ask for a fresh one

            def on_location(**kwargs):  # noqa: ANN003, ANN202
                gps.stop()
                Clock.schedule_once(lambda _dt: self._located(float(kwargs["lat"]), float(kwargs["lon"])))

            gps.configure(on_location=on_location)
            gps.start(minTime=1000, minDistance=0)
        except Exception:  # noqa: BLE001 - no location service: keep the saved start point
            pass

    def _no_location(self) -> None:
        self.location_denied = True
        self.render_radius()

    def _located(self, lat: float, lon: float) -> None:
        self.location_denied = False

        def work():  # noqa: ANN202
            changed = self.fetcher.set_device_location(lat, lon)
            Clock.schedule_once(lambda _dt: self._location_done(changed))

        threading.Thread(target=work, daemon=True).start()

    def _location_done(self, changed: bool) -> None:
        if changed:
            self.render_radius()
            self.render_header()
            self.refresh(force=True)

    def _notify(self, deals, promos=()) -> None:  # noqa: ANN001
        lines = [" ".join(promo_text(g)[:1]) + (f", {promo_text(g)[1].split(' · ')[0]}" if promo_text(g)[1] else "")
                 for g in group_promos(list(promos))]
        lines += [
            f"{store_name(d.store)}: {d.title} {euro(d.price)}"
            + (f" (20er-Kiste {euro(d.price_per_crate)})" if d.price_per_crate else "")
            + ("" if self.fetcher.is_favorite(d) else " (Preis-Alarm)")
            for d in deals[:5]
        ]
        if promos and not deals:
            title = "Rabatt auf Bier"
        else:
            title = "Bier in Aktion" if len(deals) == 1 else f"{len(deals)} Bieraktionen"
        try:
            if platform == "ios":
                from pyobjus import autoclass, objc_str  # noqa: PLC0415

                autoclass("BANotifier").notifyWithTitle_body_(objc_str(title), objc_str("\n".join(lines)))
                return
            from plyer import notification  # noqa: PLC0415

            notification.notify(title=title, message="\n".join(lines), app_name="BierAlarm", timeout=10)
        except Exception:  # noqa: BLE001 - desktop without notifications
            pass


if __name__ == "__main__":
    BierAlarmApp().run()
