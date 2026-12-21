from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

HEADERS = ("文件名", "大小(GB)", "状态", "耗时(s)", "说明")
STATUS_COLORS = {
    "done": "#1b7f3b", "fail": "#c0392b", "fetching": "#1565c0",
    "muxing": "#1565c0", "stopped": "#777777", "fetched": "#0d7a6f",
    "pending": "#111111", "skip": "#777777",
}


class TaskModel(QAbstractTableModel):
    def __init__(self, tasks=None, parent=None):
        super().__init__(parent)
        self.tasks = tasks or []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.tasks)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.tasks):
            return None
        task = self.tasks[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            values = (
                task.name, f"{task.size_mb / 1000:.3f}", task.status,
                f"{task.cost:.1f}", task.note,
            )
            return values[column]
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (1, 3):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole and column == 2:
            return QColor(STATUS_COLORS.get(task.status, "#111111"))
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"视频：{task.path}\n字幕：{task.sub_path or '无'}"
        return None

    def set_tasks(self, tasks):
        self.beginResetModel()
        self.tasks = tasks
        self.endResetModel()

    def update_task(self, task):
        if 0 <= task.tid < len(self.tasks):
            self.tasks[task.tid] = task
            left = self.index(task.tid, 0)
            right = self.index(task.tid, len(HEADERS) - 1)
            self.dataChanged.emit(left, right)
