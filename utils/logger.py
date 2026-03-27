
import logging
import sys

from PyQt6.QtCore import QObject, pyqtSignal


class QtLogHandler(QObject, logging.Handler):
    """Logging handler that emits log records as Qt signals for in-app display."""

    log_emitted = pyqtSignal(str, str)  # (formatted message, level name)

    def __init__(self):
        QObject.__init__(self)
        logging.Handler.__init__(self)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.log_emitted.emit(msg, record.levelname)
        except Exception:
            self.handleError(record)


def setup_logger():
    logger = logging.getLogger('WebScraper')
    logger.setLevel(logging.INFO)

    # Create handlers
    c_handler = logging.StreamHandler(sys.stdout)
    f_handler = logging.FileHandler('scraper.log')
    c_handler.setLevel(logging.INFO)
    f_handler.setLevel(logging.INFO)

    # Create formatters and add it to handlers
    c_format = logging.Formatter('%(name)s - %(levelname)s - %(message)s')
    f_format = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    c_handler.setFormatter(c_format)
    f_handler.setFormatter(f_format)

    # Add handlers to the logger
    logger.addHandler(c_handler)
    logger.addHandler(f_handler)

    return logger

logger = setup_logger()
