import sys
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from core.config import APP_NAME, Config, app_dir
from ui.main_window import MainWindow

LOCK_STALE_TIME_MS = 30_000


def main():
    base = str(app_dir())
    if base not in sys.path:
        sys.path.insert(0, base)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    lock = QLockFile(str(Path.home() / ".subtitlemux.lock"))
    lock.setStaleLockTime(LOCK_STALE_TIME_MS)
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, "程序已在运行")
        return 0
    app.aboutToQuit.connect(lock.unlock)
    try:
        config = Config().load()
        window = MainWindow(config)
        window.show()
        return app.exec()
    except Exception as exc:
        QMessageBox.critical(None, APP_NAME, f"程序启动失败：{exc}")
        return 1
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
