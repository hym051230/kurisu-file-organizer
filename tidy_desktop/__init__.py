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

使用「管理方案」复制内置方案，或按智能条件、关键词、大小和扩展名新建方案。
内置「票据归档」只整理文件名含发票或报销单的 PDF，按修改时间分年、月归档。
python -m tidy_desktop --list-profiles           列出内置和本机保存的方案
python -m tidy_desktop 目录 --profile 票据归档   预览嵌套分类
python -m tidy_desktop 目录 --scan               只读扫描磁盘占用和重复文件
python -m tidy_desktop --scan --help              查看扫描参数

「自动整理」仅运行已明确启用的任务。收至托盘后继续运行，退出停止运行。
「空间管理」默认包括子目录。回收仅在受支持的 Windows 本机磁盘上，经复核后执行。

可直接拖入一个文件夹预览（Windows）。点击表头排序，在空间统计中查看占用。
整理历史支持按批次、按文件还原。图片可由设置助手图片单独导入，本地保存。
运行测试可使用 python -B -m unittest discover -s tests。
"""

TITLE = "红莉栖助手 · 电脑文件整理工具"
__version__ = "0.5.0"
