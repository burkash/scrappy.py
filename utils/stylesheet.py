"""
Premium dark theme for Elite Web Scraper.

Design language:
  • Background palette : #0b0f1a (deep navy) → #111827 (panel) → #1a2235 (card)
  • Accent             : #00d4aa (teal) — active, selected, progress
  • Accent warm        : #f0a500 (amber) — warnings, alerts
  • Accent danger      : #e05260 (rose)  — errors, stop, delete
  • Text primary       : #e2e8f0
  • Text secondary     : #64748b
  • Border subtle      : #1e2d45
  • Border active      : #00d4aa55
"""

STYLE_SHEET = """

/* ══════════════════════════════════════════════════════════════
   Base
══════════════════════════════════════════════════════════════ */
QWidget {
    background-color: #0b0f1a;
    color: #e2e8f0;
    font-family: 'Inter', 'SF Pro Display', 'Helvetica Neue', Helvetica, Arial, sans-serif;
    font-size: 13px;
}

QMainWindow, QDialog {
    background-color: #0b0f1a;
}

/* ══════════════════════════════════════════════════════════════
   Scroll Areas
══════════════════════════════════════════════════════════════ */
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}

QScrollBar:vertical {
    background: #111827;
    width: 6px;
    margin: 0;
    border-radius: 3px;
}
QScrollBar::handle:vertical {
    background: #2d4263;
    border-radius: 3px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #00d4aa66;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }

QScrollBar:horizontal {
    background: #111827;
    height: 6px;
    margin: 0;
    border-radius: 3px;
}
QScrollBar::handle:horizontal {
    background: #2d4263;
    border-radius: 3px;
    min-width: 24px;
}
QScrollBar::handle:horizontal:hover { background: #00d4aa66; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

/* ══════════════════════════════════════════════════════════════
   Splitter
══════════════════════════════════════════════════════════════ */
QSplitter::handle {
    background: #1e2d45;
}
QSplitter::handle:hover {
    background: #00d4aa44;
}

/* ══════════════════════════════════════════════════════════════
   Group Boxes
══════════════════════════════════════════════════════════════ */
QGroupBox {
    border: 1px solid #1e2d45;
    border-radius: 8px;
    margin-top: 18px;
    padding-top: 22px;
    padding-left: 8px;
    padding-right: 8px;
    padding-bottom: 8px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.8px;
    text-transform: uppercase;
    color: #00d4aa;
    background-color: #111827;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 2px 8px;
    background-color: #0b0f1a;
    border-radius: 3px;
}

/* ══════════════════════════════════════════════════════════════
   Input controls
══════════════════════════════════════════════════════════════ */
QLineEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #111827;
    color: #e2e8f0;
    border: 1px solid #1e2d45;
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #00d4aa55;
    selection-color: #e2e8f0;
}
QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #00d4aa;
    background-color: #111827;
    outline: none;
}
QLineEdit:disabled, QTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color: #374151;
    border-color: #1a2235;
    background-color: #0d1424;
}
QLineEdit::placeholder {
    color: #374151;
}

/* ══════════════════════════════════════════════════════════════
   ComboBox
══════════════════════════════════════════════════════════════ */
QComboBox {
    padding-right: 28px;
    min-height: 28px;
}
QComboBox:focus {
    border-color: #00d4aa;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
    padding-right: 6px;
}
QComboBox::down-arrow {
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #64748b;
    width: 0;
    height: 0;
    margin-right: 6px;
}
QComboBox:on::down-arrow {
    border-top-color: #00d4aa;
}
QComboBox QAbstractItemView {
    background-color: #111827;
    color: #e2e8f0;
    border: 1px solid #1e2d45;
    border-radius: 6px;
    selection-background-color: #00d4aa22;
    selection-color: #00d4aa;
    outline: none;
    padding: 2px;
}
QComboBox QAbstractItemView::item {
    padding: 6px 10px;
    border-radius: 4px;
}

/* ══════════════════════════════════════════════════════════════
   Buttons  — base (secondary / utility)
══════════════════════════════════════════════════════════════ */
QPushButton {
    padding: 6px 14px;
    background-color: #1a2235;
    color: #94a3b8;
    border: 1px solid #1e2d45;
    border-radius: 6px;
    font-weight: 500;
    font-size: 12px;
    min-height: 28px;
}
QPushButton:hover {
    background-color: #1e2d45;
    color: #e2e8f0;
    border-color: #2d4263;
}
QPushButton:pressed {
    background-color: #0d1627;
    color: #e2e8f0;
}
QPushButton:disabled {
    background-color: #0d1424;
    color: #2d3748;
    border-color: #131c2e;
}
QPushButton:flat {
    background-color: transparent;
    border: none;
    color: #64748b;
}
QPushButton:flat:hover {
    color: #00d4aa;
    background-color: transparent;
}

/* ══════════════════════════════════════════════════════════════
   Tab Widget
══════════════════════════════════════════════════════════════ */
QTabWidget::pane {
    background-color: #111827;
    border: 1px solid #1e2d45;
    border-radius: 0 8px 8px 8px;
    top: -1px;
}
QTabWidget::tab-bar {
    alignment: left;
}
QTabBar::tab {
    background-color: #0d1424;
    color: #4b5563;
    border: 1px solid #1e2d45;
    border-bottom: none;
    border-radius: 6px 6px 0 0;
    padding: 8px 20px;
    min-width: 80px;
    font-size: 12px;
    font-weight: 500;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #111827;
    color: #00d4aa;
    border-bottom-color: #111827;
    font-weight: 600;
}
QTabBar::tab:hover:!selected {
    background-color: #131c2e;
    color: #94a3b8;
}

/* ══════════════════════════════════════════════════════════════
   Tables
══════════════════════════════════════════════════════════════ */
QTableWidget, QTreeWidget {
    background-color: #111827;
    color: #e2e8f0;
    border: 1px solid #1e2d45;
    border-radius: 6px;
    gridline-color: #1a2235;
    alternate-background-color: #0f1a2e;
    selection-background-color: #00d4aa22;
    selection-color: #e2e8f0;
    outline: none;
}
QTableWidget::item, QTreeWidget::item {
    padding: 5px 8px;
    border: none;
}
QTableWidget::item:selected, QTreeWidget::item:selected {
    background-color: #00d4aa22;
    color: #e2e8f0;
}
QTableWidget::item:hover, QTreeWidget::item:hover {
    background-color: #1a2235;
}
QHeaderView::section {
    background-color: #0d1424;
    color: #64748b;
    border: none;
    border-right: 1px solid #1e2d45;
    border-bottom: 1px solid #1e2d45;
    padding: 6px 10px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.5px;
    text-transform: uppercase;
}
QHeaderView::section:first {
    border-radius: 6px 0 0 0;
}
QHeaderView::section:last {
    border-right: none;
    border-radius: 0 6px 0 0;
}

/* ══════════════════════════════════════════════════════════════
   Progress bar
══════════════════════════════════════════════════════════════ */
QProgressBar {
    background-color: #1a2235;
    border: none;
    border-radius: 3px;
    height: 4px;
    text-align: center;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #00d4aa, stop:1 #00f0c0);
    border-radius: 3px;
}

/* ══════════════════════════════════════════════════════════════
   CheckBox
══════════════════════════════════════════════════════════════ */
QCheckBox {
    color: #94a3b8;
    spacing: 8px;
    font-size: 12px;
}
QCheckBox:hover {
    color: #e2e8f0;
}
QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #2d4263;
    border-radius: 3px;
    background-color: #111827;
}
QCheckBox::indicator:checked {
    background-color: #00d4aa;
    border-color: #00d4aa;
    image: none;
}
QCheckBox::indicator:checked:hover {
    background-color: #00f0c0;
}
QCheckBox::indicator:unchecked:hover {
    border-color: #00d4aa88;
}
QCheckBox:disabled {
    color: #2d3748;
}
QCheckBox::indicator:disabled {
    border-color: #1e2d45;
    background-color: #0d1424;
}

/* ══════════════════════════════════════════════════════════════
   Labels
══════════════════════════════════════════════════════════════ */
QLabel {
    background: transparent;
    color: #94a3b8;
}

/* ══════════════════════════════════════════════════════════════
   Frames / Cards
══════════════════════════════════════════════════════════════ */
QFrame[frameShape="4"],   /* HLine */
QFrame[frameShape="5"] {  /* VLine */
    color: #1e2d45;
    background-color: #1e2d45;
    max-height: 1px;
    border: none;
}

/* ══════════════════════════════════════════════════════════════
   Tooltips
══════════════════════════════════════════════════════════════ */
QToolTip {
    background-color: #1a2235;
    color: #e2e8f0;
    border: 1px solid #2d4263;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
    opacity: 220;
}

/* ══════════════════════════════════════════════════════════════
   Message boxes & Dialogs
══════════════════════════════════════════════════════════════ */
QMessageBox {
    background-color: #111827;
}
QMessageBox QLabel {
    color: #e2e8f0;
    font-size: 13px;
}
QDialog {
    background-color: #111827;
}

/* ══════════════════════════════════════════════════════════════
   Input Dialog
══════════════════════════════════════════════════════════════ */
QInputDialog QLineEdit {
    min-width: 280px;
}

/* ══════════════════════════════════════════════════════════════
   Status Bar
══════════════════════════════════════════════════════════════ */
QStatusBar {
    background-color: #0b0f1a;
    color: #4b5563;
    border-top: 1px solid #1e2d45;
    font-size: 11px;
}
QStatusBar::item { border: none; }

"""
