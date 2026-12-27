"""红莉栖助手 · 电脑文件整理工具

使用 Python 3.9 或更新版本，在项目根目录运行以下命令。
Windows 也可双击「红莉栖助手 - 电脑文件整理工具.pyw」打开图形界面。

python -m tidy_desktop                 打开中文界面
python -m tidy_desktop 目录            只预览
python -m tidy_desktop 目录 --apply    执行整理
python -m tidy_desktop 目录 --undo     撤销上一次整理

只扫描第一层普通文件。预览和执行均可加 --rules 规则文件.json。
文件内容为 UTF-8 JSON，例如 {"资料": ["pdf", "txt"], "归档": ["tar.gz"]}。
自定义规则会替换默认规则。加 --json 可获得便于脚本处理的输出。

执行时在所选目录的 .tidy-desktop 子目录中记录相对文件名和元数据。
如需撤销，请保留该目录。原位置被占用时，移开同名文件后可重试。
撤销不会删除分类文件夹。请只在自己信任的目录中执行整理和撤销。

可直接拖入一个文件夹预览（Windows）。点击表头排序，在空间统计中查看占用。
整理历史支持按批次、按文件还原。图片可由设置助手图片单独导入，本地保存。
运行测试可使用 python -B -m unittest discover -s tests。
"""

TITLE = "红莉栖助手 · 电脑文件整理工具"
__version__ = "0.2.0"
