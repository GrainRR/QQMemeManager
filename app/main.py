from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow


def main() -> int:
    parser = argparse.ArgumentParser(description="MemeManager QQNT 表情包管理工具")
    parser.add_argument("--mock", action="store_true", help="以本地 Mock 演示模式启动")
    parser.add_argument("--data-dir", type=str, default="", help="指定本地数据存储目录")
    args, qt_args = parser.parse_known_args(sys.argv[1:])

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("MemeManager")
    app.setOrganizationName("MemeManager")

    window = MainWindow(
        data_dir=Path(args.data_dir) if args.data_dir else None,
        initial_mode="mock" if args.mock else None,
    )
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
