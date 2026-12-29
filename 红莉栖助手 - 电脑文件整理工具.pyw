"""Windows 用户可双击此文件打开整理界面。"""

import sys

sys.dont_write_bytecode = True

from tidy_desktop.gui import main

if __name__ == "__main__":
    main(background=sys.argv[1:] == ["--background"])
