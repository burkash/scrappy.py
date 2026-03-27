
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame
from PyQt6.QtCore import Qt


class WelcomePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.setContentsMargins(40, 0, 40, 0)
        root.setSpacing(0)

        # ── Title block ─────────────────────────────────────────────────────
        title = QLabel("Elite Web Scraper")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(
            "font-size: 42px; font-weight: 700; color: #00d4aa; letter-spacing: -0.5px;"
        )

        version = QLabel("v3.0  ·  Apex Edition")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version.setStyleSheet(
            "font-size: 11px; color: #2d4263; letter-spacing: 3px; "
            "text-transform: uppercase; font-weight: 600; margin-top: 4px;"
        )

        accent_line = QFrame()
        accent_line.setFrameShape(QFrame.Shape.HLine)
        accent_line.setFixedWidth(60)
        accent_line.setStyleSheet(
            "background-color: #00d4aa; max-height: 2px; border: none; margin-top: 18px;"
        )

        tagline = QLabel("Extract anything. Monitor everything. Own your data.")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tagline.setStyleSheet(
            "font-size: 15px; color: #64748b; margin-top: 18px; font-weight: 400;"
        )

        # ── Feature grid ────────────────────────────────────────────────────
        features_card = QFrame()
        features_card.setStyleSheet(
            "QFrame { background-color: #111827; border: 1px solid #1e2d45; "
            "border-radius: 12px; padding: 4px; }"
        )
        card_layout = QVBoxLayout(features_card)
        card_layout.setContentsMargins(28, 20, 28, 20)
        card_layout.setSpacing(0)

        feature_rows = [
            ("AI Extraction",      "Natural-language queries powered by local Qwen2.5 / Phi-3 via Ollama — zero API cost, zero data egress"),
            ("TLS Fingerprinting", "curl_cffi impersonates Chrome 120 JA3 fingerprint — bypasses Cloudflare without a proxy"),
            ("Time-Series DB",     "DuckDB append-only schema tracks every value change with LAG-based delta queries"),
            ("Price Alerting",     "Threshold + direction alerts fire when any watched field crosses your defined bounds"),
            ("Scheduled Monitor",  "APScheduler cron jobs run scrapes on any cadence; change events surface in real time"),
            ("Stealth Engine",     "Playwright + playwright-stealth + UA/viewport/timezone randomisation for JS-heavy targets"),
        ]

        for i, (label, desc) in enumerate(feature_rows):
            row = QHBoxLayout()
            row.setContentsMargins(0, 8, 0, 8)
            row.setSpacing(14)

            dot = QLabel("▸")
            dot.setFixedWidth(14)
            dot.setStyleSheet("color: #00d4aa; font-size: 10px; padding-top: 1px;")
            dot.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

            lbl = QLabel(f"<b style='color:#e2e8f0;'>{label}</b>  "
                         f"<span style='color:#4b5563;'>{desc}</span>")
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setStyleSheet("font-size: 12px; line-height: 1.5;")

            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(lbl, 1)
            card_layout.addLayout(row)

            if i < len(feature_rows) - 1:
                sep = QFrame()
                sep.setFrameShape(QFrame.Shape.HLine)
                sep.setStyleSheet("background-color: #1e2d45; max-height: 1px; border: none;")
                card_layout.addWidget(sep)

        # ── CTA ─────────────────────────────────────────────────────────────
        self.get_started_button = QPushButton("Launch Scraper  →")
        self.get_started_button.setFixedSize(240, 48)
        self.get_started_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.get_started_button.setStyleSheet("""
            QPushButton {
                background-color: #00d4aa;
                color: #0b0f1a;
                font-size: 14px;
                font-weight: 700;
                border: none;
                border-radius: 8px;
                letter-spacing: 0.3px;
            }
            QPushButton:hover  { background-color: #00f0c0; }
            QPushButton:pressed{ background-color: #00a888; }
        """)

        disclaimer = QLabel(
            "For authorized use only — ensure compliance with applicable laws "
            "and target site Terms of Service before scraping."
        )
        disclaimer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        disclaimer.setWordWrap(True)
        disclaimer.setStyleSheet(
            "font-size: 10px; color: #2d3748; max-width: 520px; margin-top: 10px;"
        )

        # ── Assembly ─────────────────────────────────────────────────────────
        root.addStretch(2)
        root.addWidget(title,       alignment=Qt.AlignmentFlag.AlignCenter)
        root.addWidget(version,     alignment=Qt.AlignmentFlag.AlignCenter)
        root.addSpacing(4)
        root.addWidget(accent_line, alignment=Qt.AlignmentFlag.AlignCenter)
        root.addSpacing(8)
        root.addWidget(tagline,     alignment=Qt.AlignmentFlag.AlignCenter)
        root.addSpacing(28)
        root.addWidget(features_card)
        root.addSpacing(28)
        root.addWidget(self.get_started_button, alignment=Qt.AlignmentFlag.AlignCenter)
        root.addWidget(disclaimer,  alignment=Qt.AlignmentFlag.AlignCenter)
        root.addStretch(3)
