import sys
from PyQt5.QtWidgets import QApplication

from main_window import App

if __name__ == '__main__':
    tab = QApplication(sys.argv)
    window= App()
    window.show()
    tab.exec()