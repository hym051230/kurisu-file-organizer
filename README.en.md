# Kurisu Assistant · Desktop File Organizer

[简体中文](README.md) · English　|　v0.5.0

Preview how your files will be organized, choose what to move, and undo individual moves later. You can also watch a folder for new files or run a schedule. Processing stays on your computer.

## Quick start

Use Python 3.9 or later. The desktop interface requires Tkinter. No third-party Python packages are needed. On Windows, double-click **红莉栖助手 - 电脑文件整理工具.pyw**, or run the following command from the repository root.

```console
python -m tidy_desktop
```

The interface is in Simplified Chinese. Here is the basic workflow.

1. Click **选择文件夹** to choose a folder. On Windows you can also drop a folder onto the window. **Organization only moves top-level files.**
2. Choose a profile from the top bar. Click a column to sort, then right-click a row or press Enter to see why a rule matched. Orange rows show numbered names that avoid collisions.
3. Click rows to change the selection and confirm **整理所选**. Changed files, files in use and occupied destinations are skipped.
4. Open **整理历史** in the same folder to restore selected items from a batch, or choose **撤销上次整理** to undo the last batch. Resolve any conflicts and retry.

## Profiles

| Built-in profile | Result |
| --- | --- |
| 默认分类 | Sort into 11 categories such as images, documents, archives and code. Leave unmatched files in place. |
| 年月归档 | Append year and month folders to each category using the modification date. |
| 票据归档 | Only move PDFs with 发票 or 报销单 in the name, for example to `财务/票据/2026/03/发票.pdf`. |

Choose **管理方案** to copy a preset or build a profile. Exclusions take precedence, followed by smart rules, keywords, descending minimum sizes and extensions. The first match wins. File exclusions accept wildcards such as `*.tmp`. Folder exclusions match directory names.

Combine AND and OR groups up to five levels deep, with conditions on names, extensions, sizes and modification dates. Each destination can have three folder levels plus year and month, all under the selected folder.

## Automation

**Tasks and start at login are off by default.** Open **自动整理 → 新建任务**, choose a local folder, profile and trigger, and preview the profile manually first. Once you enable and confirm a task, files move automatically without further prompts.

| Trigger | Behavior |
| --- | --- |
| 监听新文件 · Watch | Record a baseline on startup and poll about every five seconds. New or changed files must remain stable for at least 30 seconds. |
| 每天 / 每周 · Daily / weekly | At or after the local time on the chosen day, compare two snapshots at least 30 seconds apart. Only unchanged files qualify. Each folder runs at most once that day. |

- The app must be running. A late start can still run a task due that day. Missed days are not replayed. Ongoing writes or download markers may defer a file to a later check or the next scheduled run.
- Active folders cannot overlap. Only one instance per user runs automation. **暂停全部** pauses tasks for this session. Disable a task to keep it off across restarts.
- On Windows, **收至托盘** keeps tasks running in the tray. Double-click to open, or right-click to pause, resume or exit. Notifications show counts only. See **本次运行记录** for recent results. Closing the main window exits the app.
- Windows start at login is optional in **自动整理**. Turn it off before moving the project or Python installation. On other platforms keep the window open. Tray and login integration are Windows-only.

## Space management

Open **空间管理**, choose a directory and thresholds, then click **开始扫描**. Scanning is read-only. It includes subfolders by default and respects the active profile’s exclusions. Clear **包括子文件夹** for a shallow scan.

| Group | How it works |
| --- | --- |
| 内容重复 · Exact duplicates | Files of equal size are hashed with SHA-256 and then compared byte for byte. Keep at least one copy per group. |
| 名称相似 · Similar names | Compares names after removing common copy suffixes, such as `notes.txt` and `notes (1).txt`. Contents may differ. |
| 大文件 · Large files | At least 100 MB by default, largest first. Here 1 MB means 1,048,576 bytes. |
| 长期未修改 / 未访问 · Older files | Defaults to 180 days since modification. The access option uses the later of modification and access times recorded at scan time. Access timestamps can be delayed or unavailable. |
| 空文件夹 · Empty folders | Only genuinely empty directories qualify, including a check for hidden contents. |

The scan skips hidden and system items, links, hard-linked files, common partial downloads, the tool itself and its settings directory. Results stay in memory. **Estimated savings** assume one retained copy per group. Moving items to the Recycle Bin does not immediately free that space.

### Review and recovery

1. Nothing is selected initially. Select individual items, or click **选择重复副本** on the exact duplicates tab. Switching tabs clears the selection.
2. Choose **复核回收清单** to review all paths. Only the final confirmation starts recycling. The app rechecks the selected entries, compares duplicate contents with a retained copy and refuses to recycle an entire group.
3. **Recycling is limited to local fixed drives on Windows.** If the Shell cannot confirm recycling, the tool reports an error and never falls back to permanent deletion. Other systems support read-only analysis. Restore items from the system Recycle Bin. Organizer history only reverses moves. Stopping a batch does not reverse completed operations.

Automation and command-line scans cannot recycle files.

## Command line

Replace `inbox` with a folder you trust. Quote paths containing spaces.

```console
python -m tidy_desktop --list-profiles
python -m tidy_desktop inbox --profile "年月归档"
python -m tidy_desktop inbox --profile "年月归档" --apply
python -m tidy_desktop inbox --undo
python -m tidy_desktop inbox --json
python -m tidy_desktop --background
python -m tidy_desktop inbox --scan --large-mb 250 --stale-days 90 --by-access
python -m tidy_desktop inbox --scan --top-only --json
python -m tidy_desktop --scan --help
```

The default is a read-only preview. **`--apply` rescans and moves files immediately** and `--undo` restores the last batch. Use `--background` alone to start in the tray if available. Instead of a saved profile, `--rules rules.json` accepts a UTF-8 object such as `{"Documents": ["pdf", "txt"]}`. See `--help` for all options.

`--scan` runs read-only analysis. `--top-only` restricts the scan to the first level. With `--scan`, a profile supplies only exclusions. Keep JSON reports private because they include relative filenames.

## Local data and safety

- The tool works offline and uploads nothing. Keep the `.tidy-desktop` folder in each organized directory. It holds relative filenames and metadata for undo. Undo leaves category folders in place. Only use trusted directories.
- Profiles, tasks, schedule dates and the optional cover live in `%LOCALAPPDATA%\KurisuAssistant` on Windows or `$XDG_CONFIG_HOME/KurisuAssistant` elsewhere (default `~/.config/KurisuAssistant`). Tasks contain absolute local paths. Keep these files out of version control.
- The repository contains no character images. **设置助手图片** saves a local copy of a PNG you choose, outside the source directory.
- Try rules in a test folder first and keep backups of important files. Hidden files, links and common temporary downloads are skipped. Moving on non-Windows systems requires a filesystem that supports hard links.

## Development

Run `python -B -m unittest discover -s tests -v` from the project root. Tests use temporary fixtures. Graphical tests skip when Tk is unavailable.
