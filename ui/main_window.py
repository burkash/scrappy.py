
from __future__ import annotations

import csv
import json
import logging
import re
import time
import uuid

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLineEdit, QPushButton, QTableWidget, QTreeWidget, QTreeWidgetItem,
    QTextEdit, QHeaderView, QLabel, QTableWidgetItem, QComboBox,
    QSpinBox, QDoubleSpinBox, QFileDialog, QProgressBar, QStackedWidget,
    QCheckBox, QInputDialog, QMessageBox, QScrollArea, QApplication,
    QFrame, QSplitter, QDialog, QTabWidget, QDialogButtonBox,
    QFormLayout, QAbstractItemView,
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QBrush, QFont

from scraping.worker import ScraperWorker, UrlTester, SelectorTestWorker, LLMWorker
from scraping.engine import ScrapeConfig
from scraping.configs import WEBSITE_CONFIGS, StealthConfig, ScrollConfig, IntelligenceConfig, SCROLL_PATTERNS
from scraping.profiles import save_profile, load_profile, list_profiles, delete_profile
from utils.stylesheet import STYLE_SHEET
from ui.welcome_page import WelcomePage
from utils.database import save_to_db
from utils.logger import logger, QtLogHandler

# ─── constants ────────────────────────────────────────────────────────────────
_PROXY_RE   = re.compile(r'^https?://([^:@]+:[^:@]+@)?[^:@/]+(:\d+)?/?$')
_LEVEL_NUM  = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}

_SITE_HINTS = [
    (r'amazon\.|ebay\.|etsy\.|shopify\.|woocommerce\.|bigcommerce\.',
     "E-commerce — Auto mode or AI Query recommended"),
    (r'olx\.|craigslist\.|gumtree\.|classif',
     "Classifieds — try Auto or manual selectors for title/price"),
    (r'toscrape\.|quotes\.toscrape',
     "Demo site — hint: h3 a (title), .price_color (price)"),
    (r'reddit\.|news\.|bbc\.|cnn\.|guardian\.',
     "News/forum — DOM heuristics work well in Auto mode"),
    (r'instagram\.|tiktok\.|twitter\.|x\.com',
     "Social media — enable Browser mode in Advanced"),
    (r'youtube\.',
     "YouTube — enable Browser + Network intercept (Auto)"),
    (r'laptopshop\.|tehnomarket\.|shopteh\.',
     "Tech shop — microdata (itemprop) extraction works well"),
]

# Stealth tier definitions
_STEALTH_TIERS = {
    "Standard":   "curl_cffi TLS fingerprint + UA rotation + random delays",
    "Stealth":    "Standard + Playwright browser + webdriver masking + tracker blocking",
    "Aggressive": "Stealth + viewport/timezone spoofing + residential proxy required",
}

_MODE_BTN_BASE = """
QPushButton {
    background-color: #0d1424;
    color: #4b5563;
    border: 1px solid #1e2d45;
    padding: 8px 0;
    font-size: 12px;
    font-weight: 500;
}
QPushButton:checked {
    background-color: #00d4aa;
    color: #0b0f1a;
    font-weight: 700;
    border-color: #00d4aa;
}
QPushButton:hover:!checked {
    background-color: #1a2235;
    color: #94a3b8;
}
"""

# ─── helpers ──────────────────────────────────────────────────────────────────
def _hline() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.Shape.HLine)
    f.setStyleSheet("background-color: #1e2d45; max-height: 1px; border: none; margin: 2px 0;")
    return f

def _section_label(text: str) -> QLabel:
    lbl = QLabel(text.upper())
    lbl.setStyleSheet(
        "font-size: 10px; font-weight: 700; letter-spacing: 1.2px; "
        "color: #2d4263; padding: 2px 0;"
    )
    return lbl

def _rlabel(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    lbl.setStyleSheet("color: #4b5563; font-size: 12px;")
    return lbl


# ─── Main Window ──────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Elite Web Scraper")
        self.setGeometry(100, 100, 1360, 860)
        self.setMinimumSize(980, 660)

        self.stacked_widget = QStackedWidget()
        self.setCentralWidget(self.stacked_widget)

        self.welcome_page  = WelcomePage()
        self.scraper_page  = QWidget()

        self.stacked_widget.addWidget(self.welcome_page)
        self.stacked_widget.addWidget(self.scraper_page)

        # Workers
        self.scraper_worker         = None
        self.url_tester             = None
        self._selector_test_worker  = None
        self._llm_worker            = None

        # State
        self._scrape_start_time = None
        self._grouped_results   = []
        self._current_products  = {}
        self._url_reachable     = None
        self._mode              = "auto"
        self._current_run_id    = None
        self._pending_db_results: list[list] = []

        # Monitor manager (APScheduler)
        from scraping.monitor import MonitorManager
        self._monitor = MonitorManager(self)
        self._monitor.job_started.connect(self._on_monitor_job_started)
        self._monitor.job_finished.connect(self._on_monitor_job_finished)
        self._monitor.job_error.connect(self._on_monitor_job_error)
        self._monitor.change_detected.connect(self._on_change_detected)
        self._monitor.start()

        self.init_scraper_ui()
        self.welcome_page.get_started_button.clicked.connect(self.show_scraper_page)
        self.setStyleSheet(STYLE_SHEET)

        self._elapsed_timer = QTimer()
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed)

        self._qt_log_handler = QtLogHandler()
        fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s', datefmt='%H:%M:%S')
        self._qt_log_handler.setFormatter(fmt)
        logging.getLogger('WebScraper').addHandler(self._qt_log_handler)
        self._qt_log_handler.log_emitted.connect(self._on_log_message)

    # ═══════════════════════════════════════════════════════════
    #  Top-level layout
    # ═══════════════════════════════════════════════════════════

    def init_scraper_ui(self):
        main_layout = QVBoxLayout(self.scraper_page)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(3)
        main_layout.addWidget(splitter)

        splitter.addWidget(self._build_left_panel())
        splitter.addWidget(self._build_right_panel())
        splitter.setSizes([340, 1020])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

    # ═══════════════════════════════════════════════════════════
    #  Left panel
    # ═══════════════════════════════════════════════════════════

    def _build_left_panel(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(280)
        scroll.setMaximumWidth(400)

        inner  = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # ── Profile bar ──────────────────────────────────────
        profile_row = QHBoxLayout()
        profile_row.setSpacing(4)
        self.profile_combo        = QComboBox()
        self.load_profile_button  = QPushButton("Load")
        self.save_profile_button  = QPushButton("Save")
        self.delete_profile_button= QPushButton("✕")
        self.delete_profile_button.setFixedWidth(28)
        self.delete_profile_button.setStyleSheet(
            "QPushButton { background-color: #2d1010; color: #e05260; border-color: #4a1a1a; }"
            "QPushButton:hover { background-color: #e05260; color: white; }"
        )
        self._refresh_profiles()
        profile_row.addWidget(self.profile_combo, 1)
        profile_row.addWidget(self.load_profile_button)
        profile_row.addWidget(self.save_profile_button)
        profile_row.addWidget(self.delete_profile_button)
        layout.addLayout(profile_row)

        self.save_profile_button.clicked.connect(self._save_profile)
        self.load_profile_button.clicked.connect(self._load_profile)
        self.delete_profile_button.clicked.connect(self._delete_profile)

        layout.addWidget(_hline())

        # ── URL ───────────────────────────────────────────────
        layout.addWidget(_section_label("Target URL"))
        url_row = QHBoxLayout()
        url_row.setSpacing(4)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://example.com")
        self.test_url_button   = QPushButton("Test")
        self.url_status_label  = QLabel("")
        self.url_status_label.setFixedWidth(18)
        self.url_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        url_row.addWidget(self.url_input, 1)
        url_row.addWidget(self.test_url_button)
        url_row.addWidget(self.url_status_label)
        layout.addLayout(url_row)

        self.test_url_button.clicked.connect(self._test_url)
        self.url_input.textChanged.connect(self._on_url_changed)

        layout.addWidget(_hline())

        # ── Mode toggle ───────────────────────────────────────
        layout.addWidget(_section_label("Extraction Mode"))
        mode_row = QHBoxLayout()
        mode_row.setSpacing(0)
        self._auto_btn   = QPushButton("Auto")
        self._manual_btn = QPushButton("Manual")
        self._auto_btn.setCheckable(True)
        self._manual_btn.setCheckable(True)
        self._auto_btn.setChecked(True)
        self._auto_btn.setStyleSheet(_MODE_BTN_BASE + "border-radius: 6px 0 0 6px; border-right: none;")
        self._manual_btn.setStyleSheet(_MODE_BTN_BASE + "border-radius: 0 6px 6px 0;")
        mode_row.addWidget(self._auto_btn,   1)
        mode_row.addWidget(self._manual_btn, 1)
        layout.addLayout(mode_row)

        self._auto_desc = QLabel("Intelligence auto-detects and extracts data — no selectors needed.")
        self._auto_desc.setWordWrap(True)
        self._auto_desc.setStyleSheet("color: #4b5563; font-size: 11px; padding: 4px 2px 0;")
        layout.addWidget(self._auto_desc)

        self._auto_btn.clicked.connect(lambda: self._on_mode_changed("auto"))
        self._manual_btn.clicked.connect(lambda: self._on_mode_changed("manual"))

        # ── AI Query (Auto mode) ──────────────────────────────
        self._ai_section = QWidget()
        ai_layout = QVBoxLayout(self._ai_section)
        ai_layout.setContentsMargins(0, 4, 0, 0)
        ai_layout.setSpacing(6)

        ai_header = QHBoxLayout()
        ai_lbl = QLabel("AI QUERY")
        ai_lbl.setStyleSheet(
            "font-size: 10px; font-weight: 700; letter-spacing: 1.2px; color: #00d4aa;"
        )
        self._ai_toggle = QCheckBox("Use local AI")
        self._ai_toggle.setStyleSheet(
            "QCheckBox { color: #00d4aa; font-size: 11px; font-weight: 600; }"
            "QCheckBox::indicator:checked { background-color: #00d4aa; border-color: #00d4aa; }"
        )
        ai_header.addWidget(ai_lbl)
        ai_header.addStretch()
        ai_header.addWidget(self._ai_toggle)
        ai_layout.addLayout(ai_header)

        self._ai_query_input = QTextEdit()
        self._ai_query_input.setPlaceholderText(
            'Describe what to extract — e.g.\n"product name, price, availability, rating"'
        )
        self._ai_query_input.setMaximumHeight(62)
        self._ai_query_input.setStyleSheet(
            "QTextEdit { border: 1px solid #00d4aa44; border-radius: 6px; "
            "background: #0d1a2e; color: #e2e8f0; font-size: 12px; padding: 4px; }"
            "QTextEdit:focus { border-color: #00d4aa; }"
        )
        ai_layout.addWidget(self._ai_query_input)

        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        model_row.addWidget(_rlabel("Model:"))
        self._ai_model_combo = QComboBox()
        self._ai_model_combo.addItems(["qwen2.5:7b", "qwen2.5:14b", "phi3:mini", "llama3:8b", "mistral:7b"])
        self._ai_model_combo.setEditable(True)
        model_row.addWidget(self._ai_model_combo, 1)

        self._ai_check_btn = QPushButton("Check")
        self._ai_check_btn.setFixedWidth(52)
        self._ai_check_btn.setStyleSheet(
            "QPushButton { background-color: #0d1a2e; color: #00d4aa; "
            "border: 1px solid #00d4aa44; border-radius: 5px; font-size: 11px; }"
            "QPushButton:hover { background-color: #00d4aa22; }"
        )
        self._ai_check_btn.clicked.connect(self._check_ollama)
        model_row.addWidget(self._ai_check_btn)
        ai_layout.addLayout(model_row)

        self._ai_status_lbl = QLabel("")
        self._ai_status_lbl.setStyleSheet("font-size: 11px; color: #4b5563;")
        ai_layout.addWidget(self._ai_status_lbl)

        layout.addWidget(self._ai_section)

        # ── Selectors (Manual) ────────────────────────────────
        self._selectors_section = QWidget()
        sel_layout = QVBoxLayout(self._selectors_section)
        sel_layout.setContentsMargins(0, 4, 0, 0)
        sel_layout.setSpacing(6)

        preset_row = QHBoxLayout()
        self.website_combo = QComboBox()
        self.website_combo.addItems(WEBSITE_CONFIGS.keys())
        preset_row.addWidget(QLabel("Preset:"))
        preset_row.addWidget(self.website_combo, 1)
        sel_layout.addLayout(preset_row)
        self.website_combo.currentTextChanged.connect(self.apply_website_preset)

        self.selectors_table = QTableWidget()
        self.selectors_table.setColumnCount(3)
        self.selectors_table.setHorizontalHeaderLabels(["Field", "Type", "Selector"])
        hdr = self.selectors_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.selectors_table.setAlternatingRowColors(True)
        self.selectors_table.setMinimumHeight(90)
        self.selectors_table.setMaximumHeight(200)
        self.selectors_table.itemChanged.connect(lambda: self._update_status_checklist())
        sel_layout.addWidget(self.selectors_table)

        sel_btn_row = QHBoxLayout()
        sel_btn_row.setSpacing(4)
        self.add_selector_button    = QPushButton("+ Field")
        self.remove_selector_button = QPushButton("Remove")
        self.test_selectors_button  = QPushButton("Test")
        self.test_selectors_button.setStyleSheet(
            "QPushButton { background-color: #0d2a1a; color: #00d4aa; border: 1px solid #00d4aa44; }"
            "QPushButton:hover { background-color: #00d4aa22; }"
            "QPushButton:disabled { background-color: #0d1424; color: #2d3748; border-color: #1e2d45; }"
        )
        sel_btn_row.addWidget(self.add_selector_button)
        sel_btn_row.addWidget(self.remove_selector_button)
        sel_btn_row.addStretch()
        sel_btn_row.addWidget(self.test_selectors_button)
        sel_layout.addLayout(sel_btn_row)

        self.add_selector_button.clicked.connect(lambda: self.add_selector_row())
        self.remove_selector_button.clicked.connect(self.remove_selector_row)
        self.test_selectors_button.clicked.connect(self._test_selectors)

        layout.addWidget(self._selectors_section)
        self._selectors_section.setVisible(False)

        layout.addWidget(_hline())

        # ── Advanced (collapsible) ────────────────────────────
        self._adv_toggle_btn = QPushButton("▶  Advanced")
        self._adv_toggle_btn.setCheckable(True)
        self._adv_toggle_btn.setStyleSheet(
            "QPushButton { text-align: left; background: transparent; color: #374151; "
            "border: 1px solid #1a2235; border-radius: 5px; padding: 6px 10px; font-size: 11px; "
            "font-weight: 600; letter-spacing: 0.5px; }"
            "QPushButton:checked { color: #00d4aa; border-color: #00d4aa33; }"
            "QPushButton:hover { background: #0d1424; }"
        )
        layout.addWidget(self._adv_toggle_btn)

        self._adv_section = self._build_advanced_section()
        self._adv_section.setVisible(False)
        layout.addWidget(self._adv_section)

        self._adv_toggle_btn.toggled.connect(self._adv_section.setVisible)
        self._adv_toggle_btn.toggled.connect(
            lambda on: self._adv_toggle_btn.setText("▼  Advanced" if on else "▶  Advanced")
        )

        layout.addWidget(_hline())

        # Hidden intelligence + result_order widgets (profile compat)
        self._create_hidden_intelligence_widgets()
        self.result_order_combo = QComboBox()
        self.result_order_combo.addItems(["Grouped by Field", "Interleaved (Round-Robin)"])
        self.result_order_combo.setVisible(False)
        layout.addWidget(self.result_order_combo)

        # ── Alert configuration (collapsible) ────────────────
        self._alert_toggle_btn = QPushButton("▶  Alert on Change")
        self._alert_toggle_btn.setCheckable(True)
        self._alert_toggle_btn.setStyleSheet(
            "QPushButton { text-align: left; background: transparent; color: #374151; "
            "border: 1px solid #1a2235; border-radius: 5px; padding: 6px 10px; font-size: 11px; "
            "font-weight: 600; letter-spacing: 0.5px; }"
            "QPushButton:checked { color: #f0a500; border-color: #f0a50033; }"
            "QPushButton:hover { background: #0d1424; }"
        )
        layout.addWidget(self._alert_toggle_btn)

        self._alert_section = self._build_alert_section()
        self._alert_section.setVisible(False)
        layout.addWidget(self._alert_section)

        self._alert_toggle_btn.toggled.connect(self._alert_section.setVisible)
        self._alert_toggle_btn.toggled.connect(
            lambda on: self._alert_toggle_btn.setText(
                "▼  Alert on Change" if on else "▶  Alert on Change"
            )
        )

        layout.addWidget(_hline())

        # ── Status checklist ──────────────────────────────────
        layout.addWidget(_section_label("Status"))
        status_frame = QFrame()
        status_frame.setStyleSheet(
            "QFrame { border: 1px solid #1e2d45; border-radius: 7px; "
            "background-color: #0d1424; padding: 2px; }"
        )
        status_fl = QVBoxLayout(status_frame)
        status_fl.setContentsMargins(10, 8, 10, 8)
        status_fl.setSpacing(4)

        self._status_url        = QLabel()
        self._status_reachable  = QLabel()
        self._status_mode       = QLabel()
        self._status_selectors  = QLabel()
        self._status_duplicates = QLabel()
        self._status_hint       = QLabel()

        for lbl in [self._status_url, self._status_reachable, self._status_mode,
                    self._status_selectors, self._status_duplicates, self._status_hint]:
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setStyleSheet("font-size: 11px; background: transparent; border: none;")
            status_fl.addWidget(lbl)

        layout.addWidget(status_frame)
        layout.addWidget(_hline())

        # ── Run / Stop ────────────────────────────────────────
        run_row = QHBoxLayout()
        run_row.setSpacing(6)
        self.start_button = QPushButton("▶  Start Scraping")
        self.start_button.setMinimumHeight(46)
        self.start_button.setStyleSheet(
            "QPushButton { background-color: #00d4aa; color: #0b0f1a; font-weight: 700; "
            "font-size: 14px; border-radius: 7px; border: none; }"
            "QPushButton:hover { background-color: #00f0c0; }"
            "QPushButton:disabled { background-color: #0d2a22; color: #1a4a3a; border: none; }"
        )
        self.stop_button = QPushButton("■  Stop")
        self.stop_button.setEnabled(False)
        self.stop_button.setMinimumHeight(46)
        self.stop_button.setStyleSheet(
            "QPushButton { background-color: #2d1010; color: #e05260; font-weight: 700; "
            "border-radius: 7px; border: 1px solid #4a1a1a; }"
            "QPushButton:hover { background-color: #e05260; color: white; }"
            "QPushButton:disabled { background-color: #0d1424; color: #2d3748; border-color: #1e2d45; }"
        )
        run_row.addWidget(self.start_button, 2)
        run_row.addWidget(self.stop_button,  1)
        layout.addLayout(run_row)

        layout.addStretch()

        self.start_button.clicked.connect(self.start_scraping)
        self.stop_button.clicked.connect(self.stop_scraping)
        self._update_status_checklist()

        scroll.setWidget(inner)
        return scroll

    # ─── Alert configuration panel ────────────────────────────
    def _build_alert_section(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(2, 4, 2, 0)
        layout.setSpacing(6)

        info = QLabel(
            "Watch a field — get notified in the Monitor tab when its value changes."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #4b5563; font-size: 11px;")
        layout.addWidget(info)

        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(5)

        g.addWidget(_rlabel("Watch Field:"), 0, 0)
        self.alert_field_input = QLineEdit()
        self.alert_field_input.setPlaceholderText("e.g. Price")
        g.addWidget(self.alert_field_input, 0, 1, 1, 3)

        g.addWidget(_rlabel("Min Change:"), 1, 0)
        self.alert_threshold_spin = QDoubleSpinBox()
        self.alert_threshold_spin.setMinimum(0)
        self.alert_threshold_spin.setMaximum(999)
        self.alert_threshold_spin.setSuffix(" %")
        self.alert_threshold_spin.setValue(0)
        self.alert_threshold_spin.setToolTip("0 = alert on any change")
        g.addWidget(self.alert_threshold_spin, 1, 1)

        g.addWidget(_rlabel("Direction:"), 1, 2)
        self.alert_direction_combo = QComboBox()
        self.alert_direction_combo.addItems(["Any", "Decrease", "Increase"])
        g.addWidget(self.alert_direction_combo, 1, 3)

        layout.addLayout(g)
        return w

    # ─── Advanced settings panel ──────────────────────────────
    def _build_advanced_section(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(2, 4, 2, 0)
        layout.setSpacing(6)

        # Pages / Delay / Timeout / Retries / Concurrency
        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(5)

        g.addWidget(_rlabel("Pages:"), 0, 0)
        self.page_limit_input = QSpinBox()
        self.page_limit_input.setMinimum(1)
        self.page_limit_input.setMaximum(100)
        self.page_limit_input.setValue(1)
        g.addWidget(self.page_limit_input, 0, 1)

        g.addWidget(_rlabel("Delay:"), 0, 2)
        self.delay_input = QDoubleSpinBox()
        self.delay_input.setMinimum(0.0)
        self.delay_input.setMaximum(30.0)
        self.delay_input.setValue(1.0)
        self.delay_input.setSingleStep(0.5)
        self.delay_input.setSuffix(" s")
        g.addWidget(self.delay_input, 0, 3)

        g.addWidget(_rlabel("Timeout:"), 1, 0)
        self.timeout_input = QSpinBox()
        self.timeout_input.setMinimum(1)
        self.timeout_input.setMaximum(60)
        self.timeout_input.setValue(15)
        self.timeout_input.setSuffix(" s")
        g.addWidget(self.timeout_input, 1, 1)

        g.addWidget(_rlabel("Retries:"), 1, 2)
        self.retry_input = QSpinBox()
        self.retry_input.setMinimum(1)
        self.retry_input.setMaximum(10)
        self.retry_input.setValue(3)
        g.addWidget(self.retry_input, 1, 3)

        g.addWidget(_rlabel("Concurrency:"), 2, 0)
        self.concurrency_input = QSpinBox()
        self.concurrency_input.setMinimum(1)
        self.concurrency_input.setMaximum(20)
        self.concurrency_input.setValue(3)
        g.addWidget(self.concurrency_input, 2, 1)

        for col in (1, 3):
            g.setColumnStretch(col, 1)
        layout.addLayout(g)

        # Next-page selector
        pag_row = QHBoxLayout()
        pag_row.setSpacing(4)
        self.next_page_input = QLineEdit()
        self.next_page_input.setPlaceholderText("Next page selector (optional)")
        self.pagination_type_combo = QComboBox()
        self.pagination_type_combo.addItems(["CSS", "XPath"])
        self.pagination_type_combo.setFixedWidth(58)
        pag_row.addWidget(QLabel("Next:"))
        pag_row.addWidget(self.next_page_input, 1)
        pag_row.addWidget(self.pagination_type_combo)
        layout.addLayout(pag_row)

        # Browser
        browser_row = QHBoxLayout()
        browser_row.setSpacing(10)
        self.browser_checkbox      = QCheckBox("Browser")
        self.show_browser_checkbox = QCheckBox("Show")
        self.show_browser_checkbox.setEnabled(False)
        self.persist_page_checkbox = QCheckBox("Keep Page")
        self.persist_page_checkbox.setEnabled(False)
        browser_row.addWidget(self.browser_checkbox)
        browser_row.addWidget(self.show_browser_checkbox)
        browser_row.addWidget(self.persist_page_checkbox)
        browser_row.addStretch()
        layout.addLayout(browser_row)
        self.browser_checkbox.toggled.connect(self._on_browser_toggled)

        # ── Stealth Tier ──────────────────────────────────────
        stealth_tier_row = QHBoxLayout()
        stealth_tier_row.setSpacing(6)
        stealth_tier_lbl = QLabel("Stealth:")
        stealth_tier_lbl.setStyleSheet("color: #64748b; font-size: 12px;")
        self.stealth_tier_combo = QComboBox()
        self.stealth_tier_combo.addItems(list(_STEALTH_TIERS.keys()))
        self.stealth_tier_combo.setToolTip("Escalating evasion tiers — Aggressive requires legal acknowledgment")
        stealth_tier_row.addWidget(stealth_tier_lbl)
        stealth_tier_row.addWidget(self.stealth_tier_combo, 1)
        layout.addLayout(stealth_tier_row)

        self._stealth_tier_desc = QLabel(_STEALTH_TIERS["Standard"])
        self._stealth_tier_desc.setWordWrap(True)
        self._stealth_tier_desc.setStyleSheet("color: #374151; font-size: 11px; padding: 0 2px;")
        layout.addWidget(self._stealth_tier_desc)
        self.stealth_tier_combo.currentTextChanged.connect(self._on_stealth_tier_changed)

        # Hidden stealth sub-checkboxes (kept for profile serialisation)
        self.stealth_master_checkbox   = QCheckBox(); self.stealth_master_checkbox.setChecked(True)
        self.stealth_ua_checkbox       = QCheckBox(); self.stealth_ua_checkbox.setChecked(True)
        self.stealth_delays_checkbox   = QCheckBox(); self.stealth_delays_checkbox.setChecked(True)
        self.stealth_webdriver_checkbox= QCheckBox(); self.stealth_webdriver_checkbox.setChecked(True)
        self.stealth_trackers_checkbox = QCheckBox(); self.stealth_trackers_checkbox.setChecked(False)
        self.stealth_viewport_checkbox = QCheckBox(); self.stealth_viewport_checkbox.setChecked(True)
        self.stealth_timezone_checkbox = QCheckBox(); self.stealth_timezone_checkbox.setChecked(False)
        self._browser_only_stealth = [
            self.stealth_webdriver_checkbox, self.stealth_trackers_checkbox,
            self.stealth_viewport_checkbox, self.stealth_timezone_checkbox,
        ]
        for cb in [self.stealth_master_checkbox, self.stealth_ua_checkbox,
                   self.stealth_delays_checkbox, self.stealth_webdriver_checkbox,
                   self.stealth_trackers_checkbox, self.stealth_viewport_checkbox,
                   self.stealth_timezone_checkbox]:
            cb.setVisible(False)
            layout.addWidget(cb)

        # Proxy
        layout.addWidget(_rlabel("Proxies (one per line):"))
        self.proxy_list_input = QTextEdit()
        self.proxy_list_input.setPlaceholderText("http://user:pass@host:port")
        self.proxy_list_input.setMaximumHeight(52)
        layout.addWidget(self.proxy_list_input)

        # Scroll
        scroll_row = QHBoxLayout()
        scroll_row.setSpacing(6)
        self.scroll_enabled_checkbox = QCheckBox("Scroll pages")
        self.scroll_enabled_checkbox.setEnabled(False)
        self.scroll_pattern_combo = QComboBox()
        self.scroll_pattern_combo.addItems(SCROLL_PATTERNS.keys())
        self.scroll_count_input = QSpinBox()
        self.scroll_count_input.setMinimum(1)
        self.scroll_count_input.setMaximum(50)
        self.scroll_count_input.setValue(3)
        self.scroll_distance_input = QSpinBox()
        self.scroll_distance_input.setMinimum(0)
        self.scroll_distance_input.setMaximum(10000)
        self.scroll_distance_input.setValue(0)
        self.scroll_distance_input.setSpecialValueText("Auto")
        self.scroll_delay_input = QDoubleSpinBox()
        self.scroll_delay_input.setMinimum(0.1)
        self.scroll_delay_input.setMaximum(10.0)
        self.scroll_delay_input.setValue(0.8)
        self.scroll_delay_input.setSuffix(" s")
        self.scroll_wait_after_input = QDoubleSpinBox()
        self.scroll_wait_after_input.setMinimum(0.0)
        self.scroll_wait_after_input.setMaximum(30.0)
        self.scroll_wait_after_input.setValue(1.0)
        self.scroll_wait_after_input.setSuffix(" s")
        self._scroll_detail_widgets = [
            self.scroll_pattern_combo, self.scroll_count_input,
            self.scroll_distance_input, self.scroll_delay_input,
            self.scroll_wait_after_input,
        ]
        for sw in self._scroll_detail_widgets:
            sw.setEnabled(False)

        scroll_row.addWidget(self.scroll_enabled_checkbox)
        scroll_row.addWidget(QLabel("Pattern:"))
        scroll_row.addWidget(self.scroll_pattern_combo)
        scroll_row.addWidget(QLabel("×"))
        scroll_row.addWidget(self.scroll_count_input)
        scroll_row.addStretch()
        layout.addLayout(scroll_row)
        self.scroll_enabled_checkbox.toggled.connect(self._toggle_scroll_details)

        return w

    def _create_hidden_intelligence_widgets(self):
        """All intelligence checkboxes hidden — kept for profile save/load compat."""
        self.intel_enabled_checkbox       = QCheckBox(); self.intel_enabled_checkbox.setChecked(False)
        self.intel_jsonld_checkbox        = QCheckBox(); self.intel_jsonld_checkbox.setChecked(True)
        self.intel_microdata_checkbox     = QCheckBox(); self.intel_microdata_checkbox.setChecked(True)
        self.intel_meta_checkbox          = QCheckBox(); self.intel_meta_checkbox.setChecked(True)
        self.intel_network_checkbox       = QCheckBox(); self.intel_network_checkbox.setChecked(True)
        self.intel_dom_checkbox           = QCheckBox(); self.intel_dom_checkbox.setChecked(True)
        self.intel_shadow_checkbox        = QCheckBox(); self.intel_shadow_checkbox.setChecked(True)
        self.intel_computed_checkbox      = QCheckBox(); self.intel_computed_checkbox.setChecked(True)
        self.intel_ocr_checkbox           = QCheckBox(); self.intel_ocr_checkbox.setChecked(False)
        self.intel_cookies_checkbox       = QCheckBox(); self.intel_cookies_checkbox.setChecked(True)
        self.intel_overlays_checkbox      = QCheckBox(); self.intel_overlays_checkbox.setChecked(True)
        self.intel_force_remove_checkbox  = QCheckBox(); self.intel_force_remove_checkbox.setChecked(True)
        self.intel_mouse_checkbox         = QCheckBox(); self.intel_mouse_checkbox.setChecked(False)
        self.intel_wait_prices_checkbox   = QCheckBox(); self.intel_wait_prices_checkbox.setChecked(True)
        self.intel_price_timeout          = QSpinBox()
        self.intel_price_timeout.setMinimum(1000)
        self.intel_price_timeout.setMaximum(60000)
        self.intel_price_timeout.setValue(10000)
        self._intel_all_checkboxes = [
            self.intel_jsonld_checkbox, self.intel_microdata_checkbox,
            self.intel_meta_checkbox, self.intel_network_checkbox,
            self.intel_dom_checkbox, self.intel_shadow_checkbox,
            self.intel_computed_checkbox, self.intel_ocr_checkbox,
            self.intel_cookies_checkbox, self.intel_overlays_checkbox,
            self.intel_force_remove_checkbox, self.intel_mouse_checkbox,
            self.intel_wait_prices_checkbox,
        ]
        # Hide all
        for w in self._intel_all_checkboxes + [self.intel_enabled_checkbox, self.intel_price_timeout]:
            w.setVisible(False)

    # ═══════════════════════════════════════════════════════════
    #  Right panel — tabbed
    # ═══════════════════════════════════════════════════════════

    def _build_right_panel(self) -> QWidget:
        panel  = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # ── Progress strip ────────────────────────────────────
        pf = QFrame()
        pf.setStyleSheet(
            "QFrame { background-color: #0d1424; border: 1px solid #1e2d45; border-radius: 6px; }"
        )
        pf_layout = QVBoxLayout(pf)
        pf_layout.setContentsMargins(12, 6, 12, 6)
        pf_layout.setSpacing(4)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumHeight(4)
        self.progress_bar.setTextVisible(False)
        pf_layout.addWidget(self.progress_bar)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(0)

        self.page_label         = QLabel("Page: — / —")
        self.results_count_label= QLabel("Results: 0")
        self.results_count_label.setStyleSheet("color: #00d4aa; font-weight: 700; font-size: 12px;")
        self.elapsed_label      = QLabel("Elapsed: 00:00")
        self.rate_label         = QLabel("Rate: —")
        self.status_label       = QLabel("Idle")
        self.status_label.setStyleSheet("color: #00d4aa; font-weight: 700; font-size: 12px;")
        self.current_url_label  = QLabel("")
        self.current_url_label.setStyleSheet("color: #2d4263; font-size: 11px;")

        _muted = "color: #374151; font-size: 12px; padding-right: 18px;"
        for lbl in [self.page_label, self.elapsed_label, self.rate_label]:
            lbl.setStyleSheet(_muted)
            stats_row.addWidget(lbl)
        stats_row.addWidget(self.results_count_label)
        stats_row.addStretch()
        stats_row.addWidget(self.status_label)

        pf_layout.addLayout(stats_row)
        pf_layout.addWidget(self.current_url_label)
        layout.addWidget(pf)

        # ── Tab widget ────────────────────────────────────────
        self.right_tabs = QTabWidget()
        self.right_tabs.setDocumentMode(False)
        layout.addWidget(self.right_tabs)

        self.right_tabs.addTab(self._build_scrape_tab(),   "Scrape")
        self.right_tabs.addTab(self._build_monitor_tab(),  "Monitor")
        self.right_tabs.addTab(self._build_history_tab(),  "History")

        # Connections (export buttons wired here so they're always accessible)
        self.export_csv_button.clicked.connect(self.export_to_csv)
        self.export_json_button.clicked.connect(self.export_to_json)
        self.export_db_button.clicked.connect(self.export_to_db)
        self.copy_clipboard_button.clicked.connect(self.copy_to_clipboard)
        self.clear_results_button.clicked.connect(self.clear_results)
        self.view_mode_combo.currentIndexChanged.connect(self._on_view_mode_changed)

        self.apply_website_preset("Custom")
        return panel

    # ── Scrape tab ────────────────────────────────────────────
    def _build_scrape_tab(self) -> QWidget:
        w      = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(4)

        main_splitter = QSplitter(Qt.Orientation.Vertical)
        main_splitter.setHandleWidth(3)

        # Results widget
        results_w = QWidget()
        rl        = QVBoxLayout(results_w)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)

        results_header = QHBoxLayout()
        results_header.setSpacing(6)
        results_header.addWidget(_section_label("Results"))
        results_header.addStretch()
        results_header.addWidget(QLabel("View:"))
        self.view_mode_combo = QComboBox()
        self.view_mode_combo.addItems(["Flat", "Grouped by Product"])
        results_header.addWidget(self.view_mode_combo)

        _sep = QLabel("|")
        _sep.setStyleSheet("color: #1e2d45;")
        results_header.addWidget(_sep)

        self.export_csv_button    = QPushButton("CSV")
        self.export_json_button   = QPushButton("JSON")
        self.export_db_button     = QPushButton("DB")
        self.copy_clipboard_button= QPushButton("Copy")
        self.clear_results_button = QPushButton("Clear")
        for btn in [self.export_csv_button, self.export_json_button,
                    self.export_db_button, self.copy_clipboard_button,
                    self.clear_results_button]:
            btn.setFixedHeight(26)
            results_header.addWidget(btn)
        rl.addLayout(results_header)

        self.results_stack = QStackedWidget()

        self.results_table = QTableWidget()
        self.results_table.setColumnCount(3)
        self.results_table.setHorizontalHeaderLabels(["Field", "Data", "Source URL"])
        h = self.results_table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.setAlternatingRowColors(True)
        self.results_stack.addWidget(self.results_table)

        self.results_tree = QTreeWidget()
        self.results_tree.setColumnCount(2)
        self.results_tree.setHeaderLabels(["Product / Field", "URL / Value"])
        self.results_tree.setAlternatingRowColors(True)
        self.results_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.results_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.results_stack.addWidget(self.results_tree)

        rl.addWidget(self.results_stack)
        main_splitter.addWidget(results_w)

        # Log widget
        log_w  = QWidget()
        ll     = QVBoxLayout(log_w)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)

        log_header = QHBoxLayout()
        log_header.addWidget(_section_label("Log"))
        log_header.addStretch()
        log_header.addWidget(QLabel("Level:"))
        self.log_level_combo = QComboBox()
        self.log_level_combo.addItems(["ALL", "INFO", "WARNING", "ERROR"])
        log_header.addWidget(self.log_level_combo)
        self.log_clear_button = QPushButton("Clear")
        self.log_clear_button.setFixedHeight(26)
        self.log_clear_button.clicked.connect(lambda: self.log_text.clear())
        log_header.addWidget(self.log_clear_button)
        ll.addLayout(log_header)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setAcceptRichText(True)
        mono = QFont("Courier New", 10)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.log_text.setFont(mono)
        self.log_text.document().setMaximumBlockCount(2000)
        ll.addWidget(self.log_text)

        main_splitter.addWidget(log_w)
        main_splitter.setSizes([520, 160])
        layout.addWidget(main_splitter)
        return w

    # ── Monitor tab ───────────────────────────────────────────
    def _build_monitor_tab(self) -> QWidget:
        w      = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.addWidget(_section_label("Scheduled Jobs"))
        hdr.addStretch()
        add_btn    = QPushButton("+ Add Job")
        run_btn    = QPushButton("▶ Run Now")
        remove_btn = QPushButton("✕ Remove")
        remove_btn.setStyleSheet(
            "QPushButton { color: #e05260; border-color: #4a1a1a; }"
            "QPushButton:hover { background-color: #e05260; color: white; }"
        )
        for b in [add_btn, run_btn, remove_btn]:
            b.setFixedHeight(28)
            hdr.addWidget(b)
        layout.addLayout(hdr)

        self.monitor_table = QTableWidget()
        self.monitor_table.setColumnCount(5)
        self.monitor_table.setHorizontalHeaderLabels(["Name", "URL", "Schedule", "Last Run", "Status"])
        h = self.monitor_table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.monitor_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.monitor_table.setAlternatingRowColors(True)
        self.monitor_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.monitor_table)

        # Change log
        layout.addWidget(_section_label("Change Log"))
        self.change_log = QTextEdit()
        self.change_log.setReadOnly(True)
        self.change_log.setMaximumHeight(140)
        self.change_log.setPlaceholderText("Change alerts will appear here…")
        mono2 = QFont("Courier New", 10)
        mono2.setStyleHint(QFont.StyleHint.Monospace)
        self.change_log.setFont(mono2)
        layout.addWidget(self.change_log)

        add_btn.clicked.connect(self._show_add_monitor_dialog)
        run_btn.clicked.connect(self._run_monitor_job_now)
        remove_btn.clicked.connect(self._remove_monitor_job)

        self._refresh_monitor_table()
        return w

    # ── History tab ───────────────────────────────────────────
    def _build_history_tab(self) -> QWidget:
        w      = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        filter_row.addWidget(QLabel("URL:"))
        self.history_url_combo = QComboBox()
        self.history_url_combo.setEditable(True)
        self.history_url_combo.setMinimumWidth(280)
        filter_row.addWidget(self.history_url_combo, 2)
        filter_row.addWidget(QLabel("Field:"))
        self.history_field_combo = QComboBox()
        self.history_field_combo.setMinimumWidth(120)
        filter_row.addWidget(self.history_field_combo, 1)
        refresh_btn = QPushButton("Load")
        refresh_btn.setFixedHeight(28)
        filter_row.addWidget(refresh_btn)
        layout.addLayout(filter_row)

        self.history_table = QTableWidget()
        self.history_table.setColumnCount(4)
        self.history_table.setHorizontalHeaderLabels(["Timestamp", "Value", "Previous", "Change %"])
        h = self.history_table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.history_table)

        self.history_url_combo.currentTextChanged.connect(self._on_history_url_changed)
        refresh_btn.clicked.connect(self._load_history)
        self._refresh_history_urls()
        return w

    # ═══════════════════════════════════════════════════════════
    #  Stealth tier logic
    # ═══════════════════════════════════════════════════════════

    def _on_stealth_tier_changed(self, tier: str) -> None:
        self._stealth_tier_desc.setText(_STEALTH_TIERS.get(tier, ""))

        if tier == "Aggressive":
            # Legal acknowledgment gate
            if not self._show_escalation_gate():
                self.stealth_tier_combo.blockSignals(True)
                self.stealth_tier_combo.setCurrentText("Stealth")
                self.stealth_tier_combo.blockSignals(False)
                self._stealth_tier_desc.setText(_STEALTH_TIERS["Stealth"])
                return

        # Sync hidden stealth checkboxes
        self.stealth_master_checkbox.setChecked(tier != "Standard" or True)
        self.stealth_ua_checkbox.setChecked(True)
        self.stealth_delays_checkbox.setChecked(True)
        self.stealth_webdriver_checkbox.setChecked(tier in ("Stealth", "Aggressive"))
        self.stealth_trackers_checkbox.setChecked(tier in ("Stealth", "Aggressive"))
        self.stealth_viewport_checkbox.setChecked(tier in ("Stealth", "Aggressive"))
        self.stealth_timezone_checkbox.setChecked(tier == "Aggressive")

        if tier in ("Stealth", "Aggressive"):
            self.browser_checkbox.setChecked(True)

    def _show_escalation_gate(self) -> bool:
        """Display legal acknowledgment modal for Aggressive mode. Returns True if accepted."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Legal Notice — Aggressive Mode")
        dlg.setMinimumWidth(520)
        dlg.setStyleSheet("QDialog { background-color: #111827; }")

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(16)

        header = QLabel("AGGRESSIVE EVASION MODE")
        header.setStyleSheet(
            "font-size: 13px; font-weight: 700; letter-spacing: 1.5px; "
            "color: #f0a500; text-transform: uppercase;"
        )
        layout.addWidget(header)

        notice = QLabel(
            "By enabling Aggressive Mode you acknowledge:\n\n"
            "1.  Web scraping may violate the Terms of Service of target websites.\n"
            "2.  Advanced evasion techniques may have legal implications in your jurisdiction.\n"
            "3.  You are <b>solely responsible</b> for ensuring your use complies with applicable laws,\n"
            "    including but not limited to the Computer Fraud and Abuse Act (USA), GDPR (EU),\n"
            "    and the Computer Misuse Act (UK).\n"
            "4.  This tool is intended for authorized use only: your own infrastructure,\n"
            "    consented research environments, or with explicit written permission\n"
            "    from the site operator.\n\n"
            "This tool does <b>not</b> ship with residential proxy access.\n"
            "Supplying proxies is your own legal and contractual responsibility."
        )
        notice.setWordWrap(True)
        notice.setTextFormat(Qt.TextFormat.RichText)
        notice.setStyleSheet("color: #94a3b8; font-size: 12px; line-height: 1.6;")
        layout.addWidget(notice)

        ack_cb = QCheckBox("I understand and accept full responsibility for my use of this tool.")
        ack_cb.setStyleSheet(
            "QCheckBox { color: #e2e8f0; font-size: 12px; font-weight: 500; }"
            "QCheckBox::indicator:checked { background-color: #f0a500; border-color: #f0a500; }"
        )
        layout.addWidget(ack_cb)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("I Acknowledge")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setStyleSheet(
            "QPushButton { background-color: #f0a500; color: #0b0f1a; font-weight: 700; "
            "border: none; border-radius: 6px; padding: 8px 20px; }"
            "QPushButton:disabled { background-color: #2d2510; color: #4b3a00; }"
            "QPushButton:enabled:hover { background-color: #ffc107; }"
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)

        ack_cb.toggled.connect(
            lambda checked: buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(checked)
        )

        return dlg.exec() == QDialog.DialogCode.Accepted

    # ═══════════════════════════════════════════════════════════
    #  Ollama check
    # ═══════════════════════════════════════════════════════════

    def _check_ollama(self) -> None:
        from scraping.llm_extractor import is_ollama_available, get_available_models
        if is_ollama_available():
            models = get_available_models()
            if models:
                self._ai_status_lbl.setText(f"✓ Ollama ready · {len(models)} model(s)")
                self._ai_status_lbl.setStyleSheet("font-size: 11px; color: #00d4aa;")
                self._ai_model_combo.clear()
                self._ai_model_combo.addItems(models)
            else:
                self._ai_status_lbl.setText("✓ Ollama running — no models found. Run: ollama pull qwen2.5:7b")
                self._ai_status_lbl.setStyleSheet("font-size: 11px; color: #f0a500;")
        else:
            self._ai_status_lbl.setText("✕ Ollama not running — start it: ollama serve")
            self._ai_status_lbl.setStyleSheet("font-size: 11px; color: #e05260;")

    # ═══════════════════════════════════════════════════════════
    #  Mode switching
    # ═══════════════════════════════════════════════════════════

    def _on_mode_changed(self, mode: str):
        self._mode = mode
        is_auto    = (mode == "auto")
        self._auto_btn.setChecked(is_auto)
        self._manual_btn.setChecked(not is_auto)
        self._auto_desc.setVisible(is_auto)
        self._ai_section.setVisible(is_auto)
        self._selectors_section.setVisible(not is_auto)
        self.intel_enabled_checkbox.setChecked(is_auto)
        self._update_status_checklist()

    # ═══════════════════════════════════════════════════════════
    #  Status checklist
    # ═══════════════════════════════════════════════════════════

    @staticmethod
    def _get_url_hint(url: str) -> str:
        if not url:
            return ""
        url_lower = url.lower()
        for pattern, hint in _SITE_HINTS:
            if re.search(pattern, url_lower):
                return hint
        return ""

    def _update_status_checklist(self):
        url = self.url_input.text().strip() if hasattr(self, 'url_input') else ""

        if not url:
            self._set_status(self._status_url, "warn", "URL is empty")
        elif not url.startswith(("http://", "https://")):
            self._set_status(self._status_url, "error", "URL must start with http(s)://")
        else:
            self._set_status(self._status_url, "ok", "URL entered")

        if self._url_reachable is None:
            self._set_status(self._status_reachable, "neutral", "Not tested — click Test")
        elif self._url_reachable:
            self._set_status(self._status_reachable, "ok", "URL is reachable")
        else:
            self._set_status(self._status_reachable, "error", "URL unreachable")

        mode_str = "Auto (Intelligence)" if self._mode == "auto" else "Manual (Selectors)"
        self._set_status(self._status_mode, "ok", f"Mode: {mode_str}")

        if self._mode == "manual":
            count = sum(
                1 for r in range(self.selectors_table.rowCount())
                if self.selectors_table.item(r, 0)
                and self.selectors_table.item(r, 0).text().strip()
            )
            if count == 0:
                self._set_status(self._status_selectors, "warn", "No selectors defined")
            else:
                self._set_status(self._status_selectors, "ok", f"{count} selector(s)")
            self._status_selectors.setVisible(True)

            field_names: list[str] = []
            sel_strings: list[str] = []
            dup_field = ""
            dup_sel   = ""
            for r in range(self.selectors_table.rowCount()):
                fi = self.selectors_table.item(r, 0)
                si = self.selectors_table.item(r, 2)
                if fi and fi.text().strip():
                    name = fi.text().strip()
                    if name in field_names and not dup_field:
                        dup_field = name
                    field_names.append(name)
                if si and si.text().strip():
                    sel = si.text().strip()
                    if sel in sel_strings and not dup_sel:
                        dup_sel = sel[:28]
                    sel_strings.append(sel)

            if dup_field:
                self._set_status(self._status_duplicates, "warn", f'Duplicate field: "{dup_field}"')
                self._status_duplicates.setVisible(True)
            elif dup_sel:
                self._set_status(self._status_duplicates, "warn", f'Duplicate selector: "{dup_sel}"')
                self._status_duplicates.setVisible(True)
            else:
                self._status_duplicates.setText("")
                self._status_duplicates.setVisible(False)
        else:
            self._status_selectors.setVisible(False)
            self._status_duplicates.setVisible(False)

        hint = self._get_url_hint(url)
        if hint:
            self._status_hint.setText(f'<span style="color:#2d4263;">💡 {hint}</span>')
            self._status_hint.setVisible(True)
        else:
            self._status_hint.setVisible(False)

    def _set_status(self, label: QLabel, status: str, text: str):
        icons  = {"ok": "✓", "warn": "⚠", "error": "✕", "neutral": "–"}
        colors = {"ok": "#00d4aa", "warn": "#f0a500", "error": "#e05260", "neutral": "#374151"}
        icon   = icons.get(status, "")
        color  = colors.get(status, "#4b5563")
        label.setText(f'<span style="color:{color}; font-weight:bold;">{icon}</span> {text}')

    def _on_url_changed(self):
        self._url_reachable = None
        self.url_status_label.setText("")
        self._update_status_checklist()

    # ═══════════════════════════════════════════════════════════
    #  Config builders
    # ═══════════════════════════════════════════════════════════

    def _on_browser_toggled(self, checked: bool):
        self.show_browser_checkbox.setEnabled(checked)
        self.persist_page_checkbox.setEnabled(checked)
        self.scroll_enabled_checkbox.setEnabled(checked)
        if not checked:
            self.show_browser_checkbox.setChecked(False)
            self.persist_page_checkbox.setChecked(False)
            self.scroll_enabled_checkbox.setChecked(False)

    def _toggle_scroll_details(self, enabled: bool):
        for w in self._scroll_detail_widgets:
            w.setEnabled(enabled)

    def _toggle_intel_options(self, enabled: bool):
        for cb in self._intel_all_checkboxes:
            cb.setEnabled(enabled)
        self.intel_price_timeout.setEnabled(enabled)

    def _build_stealth_config(self) -> StealthConfig:
        return StealthConfig(
            enabled            = self.stealth_master_checkbox.isChecked(),
            randomize_ua       = self.stealth_ua_checkbox.isChecked(),
            random_delays      = self.stealth_delays_checkbox.isChecked(),
            disable_webdriver  = self.stealth_webdriver_checkbox.isChecked(),
            block_trackers     = self.stealth_trackers_checkbox.isChecked(),
            randomize_viewport = self.stealth_viewport_checkbox.isChecked(),
            spoof_timezone     = self.stealth_timezone_checkbox.isChecked(),
        )

    def _build_scroll_config(self) -> ScrollConfig:
        return ScrollConfig(
            enabled         = self.scroll_enabled_checkbox.isChecked(),
            pattern         = self.scroll_pattern_combo.currentText(),
            scroll_count    = self.scroll_count_input.value(),
            scroll_delay    = self.scroll_delay_input.value(),
            scroll_distance = self.scroll_distance_input.value(),
            wait_after      = self.scroll_wait_after_input.value(),
        )

    def _build_intelligence_config(self) -> IntelligenceConfig:
        return IntelligenceConfig(
            enabled              = self.intel_enabled_checkbox.isChecked(),
            use_jsonld           = self.intel_jsonld_checkbox.isChecked(),
            use_microdata        = self.intel_microdata_checkbox.isChecked(),
            use_meta_tags        = self.intel_meta_checkbox.isChecked(),
            use_network_intercept= self.intel_network_checkbox.isChecked(),
            use_dom_heuristic    = self.intel_dom_checkbox.isChecked(),
            use_ocr_fallback     = self.intel_ocr_checkbox.isChecked(),
            use_shadow_dom       = self.intel_shadow_checkbox.isChecked(),
            use_computed_styles  = self.intel_computed_checkbox.isChecked(),
            dismiss_cookies      = self.intel_cookies_checkbox.isChecked(),
            dismiss_overlays     = self.intel_overlays_checkbox.isChecked(),
            remove_overlays_force= self.intel_force_remove_checkbox.isChecked(),
            simulate_mouse       = self.intel_mouse_checkbox.isChecked(),
            wait_for_prices      = self.intel_wait_prices_checkbox.isChecked(),
            price_wait_timeout   = self.intel_price_timeout.value(),
        )

    def _validate_config(self) -> list[str]:
        errors = []
        url = self.url_input.text().strip()
        if not url:
            errors.append("URL is required.")
        elif not url.startswith(("http://", "https://")):
            errors.append("URL must start with http:// or https://")

        intel_enabled = self.intel_enabled_checkbox.isChecked()
        ai_enabled    = self._ai_toggle.isChecked() and bool(self._ai_query_input.toPlainText().strip())
        has_selectors = any(
            self.selectors_table.item(r, 0) and self.selectors_table.item(r, 0).text().strip()
            for r in range(self.selectors_table.rowCount())
        )
        if not has_selectors and not intel_enabled and not ai_enabled:
            errors.append("Add at least one selector, use Auto mode, or enable AI Query.")

        proxy_text = self.proxy_list_input.toPlainText()
        for i, line in enumerate(proxy_text.splitlines(), 1):
            line = line.strip()
            if line and not _PROXY_RE.match(line):
                errors.append(f"Proxy line {i}: invalid format (http://[user:pass@]host:port)")

        return errors

    # ═══════════════════════════════════════════════════════════
    #  Profile methods
    # ═══════════════════════════════════════════════════════════

    def _refresh_profiles(self):
        self.profile_combo.clear()
        profiles = list_profiles()
        if profiles:
            self.profile_combo.addItems(profiles)

    def _save_profile(self):
        name, ok = QInputDialog.getText(self, "Save Profile", "Profile name:")
        if not ok or not name.strip():
            return
        name = name.strip()

        config_dict = {
            "url": self.url_input.text(),
            "selectors": [],
            "pagination": {
                "next_page_selector":      self.next_page_input.text(),
                "next_page_selector_type": self.pagination_type_combo.currentText(),
                "page_limit":              self.page_limit_input.value(),
            },
            "timeout":      self.timeout_input.value(),
            "retries":      self.retry_input.value(),
            "delay":        self.delay_input.value(),
            "browser":      self.browser_checkbox.isChecked(),
            "persist_page": self.persist_page_checkbox.isChecked(),
            "concurrency":  self.concurrency_input.value(),
            "proxies":      [p.strip() for p in self.proxy_list_input.toPlainText().splitlines() if p.strip()],
            "stealth": {
                "enabled":            self.stealth_master_checkbox.isChecked(),
                "randomize_ua":       self.stealth_ua_checkbox.isChecked(),
                "random_delays":      self.stealth_delays_checkbox.isChecked(),
                "disable_webdriver":  self.stealth_webdriver_checkbox.isChecked(),
                "block_trackers":     self.stealth_trackers_checkbox.isChecked(),
                "randomize_viewport": self.stealth_viewport_checkbox.isChecked(),
                "spoof_timezone":     self.stealth_timezone_checkbox.isChecked(),
            },
            "scroll": {
                "enabled":         self.scroll_enabled_checkbox.isChecked(),
                "pattern":         self.scroll_pattern_combo.currentText(),
                "scroll_count":    self.scroll_count_input.value(),
                "scroll_delay":    self.scroll_delay_input.value(),
                "scroll_distance": self.scroll_distance_input.value(),
                "wait_after":      self.scroll_wait_after_input.value(),
            },
            "result_order": self.result_order_combo.currentIndex(),
            "intelligence": {
                "enabled":              self.intel_enabled_checkbox.isChecked(),
                "use_jsonld":           self.intel_jsonld_checkbox.isChecked(),
                "use_microdata":        self.intel_microdata_checkbox.isChecked(),
                "use_meta_tags":        self.intel_meta_checkbox.isChecked(),
                "use_network_intercept":self.intel_network_checkbox.isChecked(),
                "use_dom_heuristic":    self.intel_dom_checkbox.isChecked(),
                "use_ocr_fallback":     self.intel_ocr_checkbox.isChecked(),
                "use_shadow_dom":       self.intel_shadow_checkbox.isChecked(),
                "use_computed_styles":  self.intel_computed_checkbox.isChecked(),
                "dismiss_cookies":      self.intel_cookies_checkbox.isChecked(),
                "dismiss_overlays":     self.intel_overlays_checkbox.isChecked(),
                "remove_overlays_force":self.intel_force_remove_checkbox.isChecked(),
                "simulate_mouse":       self.intel_mouse_checkbox.isChecked(),
                "wait_for_prices":      self.intel_wait_prices_checkbox.isChecked(),
                "price_wait_timeout":   self.intel_price_timeout.value(),
            },
            "nl_query":   self._ai_query_input.toPlainText().strip(),
            "use_llm":    self._ai_toggle.isChecked(),
            "llm_model":  self._ai_model_combo.currentText(),
        }

        for row in range(self.selectors_table.rowCount()):
            fi    = self.selectors_table.item(row, 0)
            si    = self.selectors_table.item(row, 2)
            combo = self.selectors_table.cellWidget(row, 1)
            if fi and si and combo:
                config_dict["selectors"].append([fi.text(), combo.currentText(), si.text()])

        save_profile(name, config_dict)
        self._refresh_profiles()
        self.profile_combo.setCurrentText(name)
        logger.info(f"Profile '{name}' saved.")

    def _load_profile(self):
        name = self.profile_combo.currentText()
        if not name:
            return
        try:
            data = load_profile(name)
        except Exception as e:
            logger.error(f"Failed to load profile: {e}")
            return

        self.url_input.setText(data.get("url", ""))
        self.selectors_table.setRowCount(0)
        for sel in data.get("selectors", []):
            if len(sel) == 3:
                self.add_selector_row(sel[0], sel[1], sel[2])

        pag = data.get("pagination", {})
        self.next_page_input.setText(pag.get("next_page_selector", ""))
        self.pagination_type_combo.setCurrentText(pag.get("next_page_selector_type", "CSS"))
        self.page_limit_input.setValue(pag.get("page_limit", 1))

        self.timeout_input.setValue(data.get("timeout", 15))
        self.retry_input.setValue(data.get("retries", 3))
        self.delay_input.setValue(data.get("delay", 1.0))
        self.concurrency_input.setValue(data.get("concurrency", 3))
        self.browser_checkbox.setChecked(data.get("browser", False))
        self.persist_page_checkbox.setChecked(data.get("persist_page", False))
        self.proxy_list_input.setPlainText("\n".join(data.get("proxies", [])))

        st = data.get("stealth", {})
        self.stealth_master_checkbox.setChecked(st.get("enabled", True))
        self.stealth_ua_checkbox.setChecked(st.get("randomize_ua", True))
        self.stealth_delays_checkbox.setChecked(st.get("random_delays", True))
        self.stealth_webdriver_checkbox.setChecked(st.get("disable_webdriver", True))
        self.stealth_trackers_checkbox.setChecked(st.get("block_trackers", False))
        self.stealth_viewport_checkbox.setChecked(st.get("randomize_viewport", True))
        self.stealth_timezone_checkbox.setChecked(st.get("spoof_timezone", False))

        scr = data.get("scroll", {})
        self.scroll_enabled_checkbox.setChecked(scr.get("enabled", False))
        idx = list(SCROLL_PATTERNS.keys()).index(scr.get("pattern", "smooth")) \
            if scr.get("pattern") in SCROLL_PATTERNS else 0
        self.scroll_pattern_combo.setCurrentIndex(idx)
        self.scroll_count_input.setValue(scr.get("scroll_count", 3))
        self.scroll_delay_input.setValue(scr.get("scroll_delay", 0.8))
        self.scroll_distance_input.setValue(scr.get("scroll_distance", 0))
        self.scroll_wait_after_input.setValue(scr.get("wait_after", 1.0))

        self.result_order_combo.setCurrentIndex(data.get("result_order", 0))

        intel = data.get("intelligence", {})
        intel_on = intel.get("enabled", False)
        self.intel_enabled_checkbox.setChecked(intel_on)
        self.intel_jsonld_checkbox.setChecked(intel.get("use_jsonld", True))
        self.intel_microdata_checkbox.setChecked(intel.get("use_microdata", True))
        self.intel_meta_checkbox.setChecked(intel.get("use_meta_tags", True))
        self.intel_network_checkbox.setChecked(intel.get("use_network_intercept", True))
        self.intel_dom_checkbox.setChecked(intel.get("use_dom_heuristic", True))
        self.intel_ocr_checkbox.setChecked(intel.get("use_ocr_fallback", False))
        self.intel_shadow_checkbox.setChecked(intel.get("use_shadow_dom", True))
        self.intel_computed_checkbox.setChecked(intel.get("use_computed_styles", True))
        self.intel_cookies_checkbox.setChecked(intel.get("dismiss_cookies", True))
        self.intel_overlays_checkbox.setChecked(intel.get("dismiss_overlays", True))
        self.intel_force_remove_checkbox.setChecked(intel.get("remove_overlays_force", True))
        self.intel_mouse_checkbox.setChecked(intel.get("simulate_mouse", False))
        self.intel_wait_prices_checkbox.setChecked(intel.get("wait_for_prices", True))
        self.intel_price_timeout.setValue(intel.get("price_wait_timeout", 10000))

        # LLM settings
        self._ai_query_input.setPlainText(data.get("nl_query", ""))
        self._ai_toggle.setChecked(data.get("use_llm", False))
        if data.get("llm_model"):
            idx2 = self._ai_model_combo.findText(data["llm_model"])
            if idx2 >= 0:
                self._ai_model_combo.setCurrentIndex(idx2)
            else:
                self._ai_model_combo.setCurrentText(data["llm_model"])

        self._on_mode_changed("auto" if intel_on else "manual")
        logger.info(f"Profile '{name}' loaded.")

    def _delete_profile(self):
        name = self.profile_combo.currentText()
        if not name:
            return
        reply = QMessageBox.question(
            self, "Delete Profile", f"Delete profile '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            delete_profile(name)
            self._refresh_profiles()
            logger.info(f"Profile '{name}' deleted.")

    # ═══════════════════════════════════════════════════════════
    #  URL test
    # ═══════════════════════════════════════════════════════════

    def _test_url(self):
        url = self.url_input.text().strip()
        if not url:
            self._set_status(self._status_url, "warn", "Enter a URL first")
            return
        self.url_status_label.setText("…")
        self.url_status_label.setStyleSheet("color: #4b5563;")
        self.test_url_button.setEnabled(False)

        self.url_tester = UrlTester(url)
        self.url_tester.result.connect(self._on_url_test_result)
        self.url_tester.finished.connect(lambda: self.test_url_button.setEnabled(True))
        self.url_tester.start()

    def _on_url_test_result(self, success: bool, status_code: int, message: str):
        self._url_reachable = success
        if success:
            self.url_status_label.setText("✓")
            self.url_status_label.setStyleSheet("color: #00d4aa; font-weight: bold;")
        else:
            self.url_status_label.setText("✕")
            self.url_status_label.setStyleSheet("color: #e05260; font-weight: bold;")
        self._update_status_checklist()

    # ═══════════════════════════════════════════════════════════
    #  Navigation
    # ═══════════════════════════════════════════════════════════

    def show_scraper_page(self):
        self.stacked_widget.setCurrentWidget(self.scraper_page)

    def add_selector_row(self, field="", selector_type="CSS", selector=""):
        row_pos = self.selectors_table.rowCount()
        self.selectors_table.insertRow(row_pos)
        self.selectors_table.setItem(row_pos, 0, QTableWidgetItem(field))
        combo = QComboBox()
        combo.addItems(["CSS", "XPath"])
        combo.setCurrentText(selector_type)
        self.selectors_table.setCellWidget(row_pos, 1, combo)
        self.selectors_table.setItem(row_pos, 2, QTableWidgetItem(selector))
        if hasattr(self, '_update_status_checklist'):
            self._update_status_checklist()

    def remove_selector_row(self):
        current_row = self.selectors_table.currentRow()
        if current_row >= 0:
            self.selectors_table.removeRow(current_row)
        self._update_status_checklist()

    def apply_website_preset(self, website_name):
        config = WEBSITE_CONFIGS.get(website_name, WEBSITE_CONFIGS["Custom"])
        self.url_input.setText(config["url"])
        self.selectors_table.setRowCount(0)
        for field, selector_type, selector in config["selectors"]:
            self.add_selector_row(field, selector_type, selector)
        pagination_config = config.get("pagination", {})
        self.next_page_input.setText(pagination_config.get("next_page_selector", ""))
        self.page_limit_input.setValue(pagination_config.get("page_limit", 1))
        if config.get("intelligence"):
            self._on_mode_changed("auto")
            self.browser_checkbox.setChecked(True)

    # ═══════════════════════════════════════════════════════════
    #  Scraping
    # ═══════════════════════════════════════════════════════════

    def start_scraping(self):
        errors = self._validate_config()
        if errors:
            QMessageBox.warning(self, "Cannot Start", "\n".join(errors))
            return

        url     = self.url_input.text().strip()
        proxies = [p.strip() for p in self.proxy_list_input.toPlainText().splitlines() if p.strip()]

        selectors = []
        for row in range(self.selectors_table.rowCount()):
            fi    = self.selectors_table.item(row, 0)
            combo = self.selectors_table.cellWidget(row, 1)
            si    = self.selectors_table.item(row, 2)
            if fi and combo and si and fi.text() and si.text():
                selectors.append((fi.text(), combo.currentText(), si.text()))

        stealth_cfg = self._build_stealth_config()
        scroll_cfg  = self._build_scroll_config()
        intel_cfg   = self._build_intelligence_config()

        nl_query  = self._ai_query_input.toPlainText().strip()
        use_llm   = self._ai_toggle.isChecked() and bool(nl_query)
        llm_model = self._ai_model_combo.currentText()

        result_order = "interleaved" if self.result_order_combo.currentIndex() == 1 else "grouped"

        config = ScrapeConfig(
            url                    = url,
            selectors              = selectors,
            next_page_selector     = self.next_page_input.text(),
            next_page_selector_type= self.pagination_type_combo.currentText(),
            page_limit             = self.page_limit_input.value(),
            timeout                = self.timeout_input.value(),
            retries                = self.retry_input.value(),
            delay                  = self.delay_input.value(),
            use_browser            = self.browser_checkbox.isChecked(),
            headless               = not self.show_browser_checkbox.isChecked(),
            stealth                = stealth_cfg.enabled,
            stealth_config         = stealth_cfg,
            scroll_config          = scroll_cfg,
            intelligence_config    = intel_cfg,
            persist_page           = self.persist_page_checkbox.isChecked(),
            result_order           = result_order,
            concurrency            = self.concurrency_input.value(),
            proxies                = proxies,
            nl_query               = nl_query,
            use_llm                = use_llm,
            llm_model              = llm_model,
        )

        # Create a DuckDB run record
        from utils.database import create_run
        mode = "llm" if use_llm else ("auto" if intel_cfg.enabled else "manual")
        self._current_run_id      = create_run(url, nl_query, mode)
        self._pending_db_results  = []

        # Reset UI
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.results_table.setRowCount(0)
        self.results_tree.clear()
        self._grouped_results.clear()
        self._current_products.clear()
        self.progress_bar.setValue(0)
        self.page_label.setText("Page: — / —")
        self.results_count_label.setText("Results: 0")
        self.elapsed_label.setText("Elapsed: 00:00")
        self.rate_label.setText("Rate: —")
        self.status_label.setText("Starting…")
        self.current_url_label.setText(f"URL: {url}")

        self._scrape_start_time = time.time()
        self._elapsed_timer.start()

        self.scraper_worker = ScraperWorker(config)
        self.scraper_worker.result.connect(self.update_results_table)
        self.scraper_worker.progress.connect(self.progress_bar.setValue)
        self.scraper_worker.status_update.connect(self._on_status_update)
        self.scraper_worker.finished.connect(self.on_scraping_finished)
        self.scraper_worker.error.connect(lambda msg: logger.error(f"Scraping error: {msg}"))
        self.scraper_worker.start()

        # Switch to Scrape tab
        self.right_tabs.setCurrentIndex(0)

    def stop_scraping(self):
        if self.scraper_worker and self.scraper_worker.isRunning():
            self.scraper_worker.stop()

    def on_scraping_finished(self):
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._elapsed_timer.stop()
        self.status_label.setText("Finished")
        self._flush_grouped_products()

        # Persist to DuckDB
        if self._current_run_id and self._pending_db_results:
            from utils.database import save_run_results, finish_run
            url = self.url_input.text().strip()

            # Delta / alert check BEFORE saving (DB still holds prior values)
            alert_field = self.alert_field_input.text().strip() if hasattr(self, 'alert_field_input') else ""
            if alert_field:
                from utils.alerts import AlertConfig, check_all_alerts
                events = check_all_alerts(
                    url,
                    self._pending_db_results,
                    [AlertConfig(
                        field          = alert_field,
                        threshold_pct  = self.alert_threshold_spin.value(),
                        direction      = self.alert_direction_combo.currentText().lower(),
                    )],
                )
                for ev in events:
                    self._show_change_alert(ev)

            save_run_results(self._current_run_id, url, self._pending_db_results)
            finish_run(self._current_run_id, len(self._pending_db_results))

            # Refresh history URL list
            self._refresh_history_urls()

        logger.info("Scraping finished.")

    def _on_status_update(self, info: dict):
        page   = info.get("page", 0)
        total  = info.get("total_pages", 0)
        url    = info.get("current_url", "")
        count  = info.get("results_count", 0)
        status = info.get("status_text", "")

        self.page_label.setText(f"Page: {page} / {total}")
        self.results_count_label.setText(f"Results: {count}")
        self.status_label.setText(status)
        if url:
            display_url = url if len(url) <= 90 else url[:87] + "…"
            self.current_url_label.setText(f"URL: {display_url}")

    def _update_elapsed(self):
        if self._scrape_start_time:
            elapsed     = time.time() - self._scrape_start_time
            mins, secs  = divmod(int(elapsed), 60)
            self.elapsed_label.setText(f"Elapsed: {mins:02d}:{secs:02d}")
            try:
                page_text    = self.page_label.text()
                current_page = int(page_text.split(":")[1].split("/")[0].strip())
                if elapsed > 0 and current_page > 0:
                    rate = current_page / (elapsed / 60)
                    self.rate_label.setText(f"Rate: {rate:.1f} pg/min")
            except (ValueError, IndexError):
                pass

    # ═══════════════════════════════════════════════════════════
    #  Results
    # ═══════════════════════════════════════════════════════════

    def get_results_data(self) -> list[dict]:
        data    = []
        headers = [self.results_table.horizontalHeaderItem(c).text()
                   for c in range(self.results_table.columnCount())]
        for row in range(self.results_table.rowCount()):
            row_data = {}
            for col, header in enumerate(headers):
                item = self.results_table.item(row, col)
                row_data[header] = item.text() if item else ""
            data.append(row_data)
        return data

    def export_to_csv(self):
        data = self.get_results_data()
        if not data:
            logger.warning("No data to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save CSV", "", "CSV Files (*.csv)")
        if path:
            try:
                with open(path, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.DictWriter(f, fieldnames=data[0].keys())
                    writer.writeheader()
                    writer.writerows(data)
                logger.info(f"Exported to {path}")
            except Exception as e:
                logger.error(f"CSV export error: {e}")

    def export_to_json(self):
        data = self.get_results_data()
        if not data:
            logger.warning("No data to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save JSON", "", "JSON Files (*.json)")
        if path:
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=4, ensure_ascii=False)
                logger.info(f"Exported to {path}")
            except Exception as e:
                logger.error(f"JSON export error: {e}")

    def export_to_db(self):
        data = self.get_results_data()
        if not data:
            logger.warning("No data to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save to Database", "", "DuckDB Files (*.duckdb *.db)")
        if path:
            table_name = re.sub(r'[^a-zA-Z0-9]', '_', self.url_input.text())[:40] or "results"
            success, error = save_to_db(path, table_name, data)
            if success:
                logger.info(f"Exported to {path}")
            else:
                logger.error(f"DB export error: {error}")

    def copy_to_clipboard(self):
        rows = self.results_table.rowCount()
        if rows == 0:
            logger.warning("No data to copy.")
            return
        cols    = self.results_table.columnCount()
        headers = [self.results_table.horizontalHeaderItem(c).text() for c in range(cols)]
        lines   = ["\t".join(headers)]
        for row in range(rows):
            cells = []
            for col in range(cols):
                item = self.results_table.item(row, col)
                cells.append(item.text() if item else "")
            lines.append("\t".join(cells))
        QApplication.clipboard().setText("\n".join(lines))
        logger.info(f"Copied {rows} rows to clipboard.")

    def clear_results(self):
        self.results_table.setRowCount(0)
        self.results_tree.clear()
        self._grouped_results.clear()
        self._current_products.clear()
        self.results_count_label.setText("Results: 0")
        logger.info("Results cleared.")

    def update_results_table(self, data: list):
        self.results_table.setUpdatesEnabled(False)
        for row_data in data:
            row_pos = self.results_table.rowCount()
            self.results_table.insertRow(row_pos)
            f = row_data[0] if len(row_data) > 0 else ""
            v = row_data[1] if len(row_data) > 1 else ""
            u = row_data[2] if len(row_data) > 2 else ""
            self.results_table.setItem(row_pos, 0, QTableWidgetItem(f))

            val_item = QTableWidgetItem(v)
            # Highlight AI-extracted rows
            if f.startswith("[AI]"):
                val_item.setForeground(QBrush(QColor("#00d4aa")))
            self.results_table.setItem(row_pos, 1, val_item)
            self.results_table.setItem(row_pos, 2, QTableWidgetItem(u))
            self._add_to_grouped(row_data)
            self._pending_db_results.append([f, v, u])
        self.results_table.setUpdatesEnabled(True)

    # ═══════════════════════════════════════════════════════════
    #  Live log
    # ═══════════════════════════════════════════════════════════

    def _on_log_message(self, msg: str, level: str):
        selected = self.log_level_combo.currentText()
        if selected != "ALL":
            if _LEVEL_NUM.get(level, 0) < _LEVEL_NUM.get(selected, 0):
                return
        colors = {
            "DEBUG":    "#2d4263",
            "INFO":     "#94a3b8",
            "WARNING":  "#f0a500",
            "ERROR":    "#e05260",
            "CRITICAL": "#e05260",
        }
        color   = colors.get(level, "#94a3b8")
        escaped = msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.log_text.append(f'<span style="color:{color};">{escaped}</span>')
        sb = self.log_text.verticalScrollBar()
        sb.setValue(sb.maximum())

    # ═══════════════════════════════════════════════════════════
    #  Selector test
    # ═══════════════════════════════════════════════════════════

    def _test_selectors(self):
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.warning(self, "No URL", "Enter a URL first.")
            return

        selectors = []
        for row in range(self.selectors_table.rowCount()):
            fi    = self.selectors_table.item(row, 0)
            si    = self.selectors_table.item(row, 2)
            tc    = self.selectors_table.cellWidget(row, 1)
            if fi and si and tc and fi.text().strip() and si.text().strip():
                selectors.append((fi.text().strip(), tc.currentText(), si.text().strip()))

        if not selectors:
            QMessageBox.warning(self, "No Selectors", "Add at least one selector to test.")
            return

        self.test_selectors_button.setEnabled(False)
        self.test_selectors_button.setText("Testing…")

        self._selector_test_worker = SelectorTestWorker(
            url           = url,
            selectors     = selectors,
            use_browser   = self.browser_checkbox.isChecked(),
            stealth_config= self._build_stealth_config(),
        )
        self._selector_test_worker.test_result.connect(self._on_selector_test_result)
        self._selector_test_worker.error.connect(self._on_selector_test_error)
        self._selector_test_worker.finished.connect(self._on_selector_test_finished)
        self._selector_test_worker.start()

    def _on_selector_test_finished(self):
        self.test_selectors_button.setEnabled(True)
        self.test_selectors_button.setText("Test")

    def _on_selector_test_error(self, msg: str):
        QMessageBox.critical(self, "Selector Test Error", f"Error:\n{msg}")

    def _on_selector_test_result(self, results: dict):
        dialog = QDialog(self)
        dialog.setWindowTitle("Selector Test Results")
        dialog.setMinimumWidth(580)
        dialog.setMinimumHeight(280)
        dlg_layout = QVBoxLayout(dialog)

        info = QLabel("First page only. Rows in red matched nothing.")
        info.setStyleSheet("color: #4b5563; font-size: 12px; margin-bottom: 4px;")
        dlg_layout.addWidget(info)

        table = QTableWidget()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Field", "Matches", "First Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        for row in range(self.selectors_table.rowCount()):
            fi = self.selectors_table.item(row, 0)
            if not fi:
                continue
            field = fi.text().strip()
            if not field:
                continue
            values    = results.get(field, [])
            count     = len(values)
            first_val = (values[0][:80] + "…") if values and len(values[0]) > 80 \
                else (values[0] if values else "")

            r = table.rowCount()
            table.insertRow(r)
            table.setItem(r, 0, QTableWidgetItem(field))
            table.setItem(r, 1, QTableWidgetItem(str(count)))
            table.setItem(r, 2, QTableWidgetItem(first_val))

            if count == 0:
                red_bg = QBrush(QColor("#2d1010"))
                for col in range(3):
                    item = table.item(r, col)
                    if item:
                        item.setBackground(red_bg)

        dlg_layout.addWidget(table)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dialog.accept)
        dlg_layout.addWidget(close_btn)
        dialog.exec()

    # ═══════════════════════════════════════════════════════════
    #  Grouped product view
    # ═══════════════════════════════════════════════════════════

    def _add_to_grouped(self, row_data: list):
        field = row_data[0] if len(row_data) > 0 else ""
        value = row_data[1] if len(row_data) > 1 else ""
        url   = row_data[2] if len(row_data) > 2 else ""
        if not field:
            return
        if url not in self._current_products:
            self._current_products[url] = {}
        current = self._current_products[url]
        if field in current:
            self._grouped_results.append({"url": url, "fields": dict(current)})
            self._current_products[url] = {field: value}
        else:
            current[field] = value

    def _flush_grouped_products(self):
        for url, fields in list(self._current_products.items()):
            if fields:
                self._grouped_results.append({"url": url, "fields": dict(fields)})
        self._current_products.clear()

    def _populate_tree(self):
        self.results_tree.clear()
        for i, product in enumerate(self._grouped_results, 1):
            url    = product.get("url", "")
            fields = product.get("fields", {})
            parent = QTreeWidgetItem(self.results_tree)
            parent.setText(0, f"Product #{i}")
            parent.setText(1, url)
            for field, value in fields.items():
                child = QTreeWidgetItem(parent)
                child.setText(0, field)
                child.setText(1, str(value))
            parent.setExpanded(True)

    def _on_view_mode_changed(self, index: int):
        if index == 1:
            self._flush_grouped_products()
            self._populate_tree()
            self.results_stack.setCurrentIndex(1)
        else:
            self.results_stack.setCurrentIndex(0)

    # ═══════════════════════════════════════════════════════════
    #  Monitor tab operations
    # ═══════════════════════════════════════════════════════════

    def _refresh_monitor_table(self):
        jobs = self._monitor.get_jobs()
        self.monitor_table.setRowCount(0)
        for job in jobs:
            r = self.monitor_table.rowCount()
            self.monitor_table.insertRow(r)
            self.monitor_table.setItem(r, 0, QTableWidgetItem(job.name))
            self.monitor_table.setItem(r, 1, QTableWidgetItem(job.url))
            self.monitor_table.setItem(r, 2, QTableWidgetItem(job.schedule))
            last_run = job.last_run.strftime("%Y-%m-%d %H:%M") if job.last_run else "—"
            self.monitor_table.setItem(r, 3, QTableWidgetItem(last_run))
            status_item = QTableWidgetItem("Enabled" if job.enabled else "Paused")
            status_item.setForeground(
                QBrush(QColor("#00d4aa" if job.enabled else "#4b5563"))
            )
            self.monitor_table.setItem(r, 4, status_item)
            self.monitor_table.item(r, 0).setData(Qt.ItemDataRole.UserRole, job.id)

    def _show_add_monitor_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Add Monitor Job")
        dlg.setMinimumWidth(480)
        form = QFormLayout(dlg)
        form.setContentsMargins(20, 20, 20, 16)
        form.setSpacing(10)

        name_edit     = QLineEdit(self.url_input.text().split("//")[-1].split("/")[0] or "My Job")
        url_edit      = QLineEdit(self.url_input.text())
        query_edit    = QLineEdit(self._ai_query_input.toPlainText().replace("\n", " ").strip())
        schedule_edit = QLineEdit("0 */6 * * *")
        schedule_edit.setToolTip("Cron expression: min hr dom mon dow. E.g. every 6h = '0 */6 * * *'")
        alert_field_e = QLineEdit(self.alert_field_input.text() if hasattr(self, 'alert_field_input') else "")
        threshold_e   = QDoubleSpinBox()
        threshold_e.setMaximum(999)
        threshold_e.setSuffix(" %")

        form.addRow("Name:",          name_edit)
        form.addRow("URL:",           url_edit)
        form.addRow("AI Query:",      query_edit)
        form.addRow("Schedule:",      schedule_edit)
        form.addRow("Alert Field:",   alert_field_e)
        form.addRow("Min % Change:",  threshold_e)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        url = url_edit.text().strip()
        if not url:
            return

        from scraping.monitor import MonitorJob
        from scraping.configs import IntelligenceConfig

        config = ScrapeConfig(
            url                = url,
            selectors          = [],
            intelligence_config= IntelligenceConfig(enabled=True),
            nl_query           = query_edit.text().strip(),
            use_llm            = bool(query_edit.text().strip()),
            llm_model          = self._ai_model_combo.currentText(),
        )
        job = MonitorJob.new(
            name            = name_edit.text().strip() or url,
            url             = url,
            config          = config,
            schedule        = schedule_edit.text().strip() or "0 */6 * * *",
            nl_query        = query_edit.text().strip(),
            alert_field     = alert_field_e.text().strip(),
            alert_threshold = threshold_e.value(),
        )
        self._monitor.add_job(job)
        self._refresh_monitor_table()
        logger.info(f"Monitor job '{job.name}' added.")

    def _run_monitor_job_now(self):
        row = self.monitor_table.currentRow()
        if row < 0:
            return
        item = self.monitor_table.item(row, 0)
        if item:
            job_id = item.data(Qt.ItemDataRole.UserRole)
            if job_id:
                self._monitor.run_now(job_id)
                logger.info(f"Monitor job triggered manually.")

    def _remove_monitor_job(self):
        row = self.monitor_table.currentRow()
        if row < 0:
            return
        item = self.monitor_table.item(row, 0)
        if not item:
            return
        job_id   = item.data(Qt.ItemDataRole.UserRole)
        job_name = item.text()
        reply = QMessageBox.question(
            self, "Remove Job", f"Remove monitor job '{job_name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes and job_id:
            self._monitor.remove_job(job_id)
            self._refresh_monitor_table()

    def _on_monitor_job_started(self, job_id: str, job_name: str):
        logger.info(f"Monitor: job '{job_name}' started.")

    def _on_monitor_job_finished(self, job_id: str, count: int):
        logger.info(f"Monitor: job finished — {count} results.")
        self._refresh_monitor_table()

    def _on_monitor_job_error(self, job_id: str, error: str):
        logger.error(f"Monitor job error: {error}")

    def _on_change_detected(self, job_name: str, field: str, old_val: str, new_val: str):
        import datetime
        ts   = datetime.datetime.now().strftime("%H:%M:%S")
        line = (
            f'<span style="color:#374151;">[{ts}]</span> '
            f'<b style="color:#e2e8f0;">{job_name}</b> · '
            f'<span style="color:#f0a500;">{field}</span>: '
            f'<span style="color:#e05260;">{old_val}</span> → '
            f'<span style="color:#00d4aa;">{new_val}</span>'
        )
        self.change_log.append(line)
        self.right_tabs.setCurrentIndex(1)  # Switch to Monitor tab

    def _show_change_alert(self, ev):
        import datetime
        ts   = datetime.datetime.now().strftime("%H:%M:%S")
        line = (
            f'<span style="color:#374151;">[{ts}]</span> '
            f'<b style="color:#e2e8f0;">This scrape</b> · '
            f'<span style="color:#f0a500;">{ev.field}</span>: '
            f'<span style="color:#e05260;">{ev.old_value}</span> → '
            f'<span style="color:#00d4aa;">{ev.new_value}</span>'
        )
        if hasattr(self, 'change_log'):
            self.change_log.append(line)
        logger.info(f"CHANGE DETECTED: {ev.summary()}")

    # ═══════════════════════════════════════════════════════════
    #  History tab operations
    # ═══════════════════════════════════════════════════════════

    def _refresh_history_urls(self):
        if not hasattr(self, 'history_url_combo'):
            return
        try:
            from utils.database import get_tracked_urls
            urls = get_tracked_urls()
            current = self.history_url_combo.currentText()
            self.history_url_combo.blockSignals(True)
            self.history_url_combo.clear()
            self.history_url_combo.addItems(urls)
            if current in urls:
                self.history_url_combo.setCurrentText(current)
            self.history_url_combo.blockSignals(False)
            if urls:
                self._on_history_url_changed(self.history_url_combo.currentText())
        except Exception:
            pass

    def _on_history_url_changed(self, url: str):
        if not url or not hasattr(self, 'history_field_combo'):
            return
        try:
            from utils.database import get_tracked_fields
            fields = get_tracked_fields(url)
            self.history_field_combo.clear()
            self.history_field_combo.addItems(fields)
        except Exception:
            pass

    def _load_history(self):
        url   = self.history_url_combo.currentText().strip()
        field = self.history_field_combo.currentText().strip()
        if not url or not field:
            return
        try:
            from utils.database import get_field_history
            rows = get_field_history(url, field, limit=200)
            self.history_table.setRowCount(0)
            for row in rows:
                r = self.history_table.rowCount()
                self.history_table.insertRow(r)

                ts = str(row["scraped_at"])[:19] if row["scraped_at"] else "—"
                self.history_table.setItem(r, 0, QTableWidgetItem(ts))
                self.history_table.setItem(r, 1, QTableWidgetItem(str(row["value"])))
                self.history_table.setItem(r, 2, QTableWidgetItem(str(row["prev_value"] or "—")))

                chg = row["change_pct"]
                if chg is not None:
                    chg_str  = f"{'+' if chg >= 0 else ''}{chg:.1f}%"
                    chg_item = QTableWidgetItem(chg_str)
                    chg_item.setForeground(
                        QBrush(QColor("#00d4aa" if chg < 0 else "#f0a500" if chg > 0 else "#4b5563"))
                    )
                else:
                    chg_item = QTableWidgetItem("—")
                self.history_table.setItem(r, 3, chg_item)

            logger.info(f"History: loaded {len(rows)} record(s) for '{field}' at {url}")
        except Exception as exc:
            logger.error(f"History load error: {exc}")

    # ═══════════════════════════════════════════════════════════
    #  Close
    # ═══════════════════════════════════════════════════════════

    def closeEvent(self, event):
        self._elapsed_timer.stop()
        self._monitor.stop()
        if self.scraper_worker and self.scraper_worker.isRunning():
            self.scraper_worker.stop()
            self.scraper_worker.wait()
        if self._selector_test_worker and self._selector_test_worker.isRunning():
            self._selector_test_worker.wait()
        event.accept()
