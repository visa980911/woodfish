"""启动入口（双击运行，不显示控制台）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from woodfish.app import main

if __name__ == "__main__":
    sys.exit(main())
