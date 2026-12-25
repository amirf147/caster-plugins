# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Qt compatibility shim resolving PySide2, PyQt5, or Caster's bundled Qt wrapper.
"""

try:
    from PySide2 import QtCore, QtGui, QtWidgets
    from PySide2.QtCore import Signal

    QT_BINDING = "PySide2"
except ImportError:
    try:
        from PyQt5 import QtCore, QtGui, QtWidgets
        from PyQt5.QtCore import pyqtSignal as Signal

        QT_BINDING = "PyQt5"
    except ImportError:
        from castervoice.lib.qt import QtCore, QtGui, QtWidgets

        Signal = getattr(QtCore, "Signal", getattr(QtCore, "pyqtSignal", None))
        QT_BINDING = "castervoice.lib.qt"

__all__ = [
    "QT_BINDING",
    "QtCore",
    "QtGui",
    "QtWidgets",
    "Signal",
]
