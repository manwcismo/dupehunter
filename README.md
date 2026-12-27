# DupeHunter

**中文** | [English](#english)

按文件内容（SHA-256）找出重复文件，安全释放磁盘空间。零第三方依赖，Python 3.10+ 标准库即可。

🌐 在线演示（纯前端，文件不上传）：https://manwcismo.github.io/dupehunter/

## 它怎么工作

1. 递归扫描一个或多个目录，先按**文件大小**分组；
2. 只对大小相同的文件计算哈希：先算头尾采样哈希快速排除，再算**全量 SHA-256**（1 MiB 分块读取）确认；
3. 内容完全相同的文件归为一组，报告每组文件、单文件大小和可释放空间（每组保留 1 份时其余总和）。

大小相同但内容不同的文件**不会**被误报；头尾相同、中间不同的文件也会被全量哈希正确区分。

## 用法

```bash
git clone https://github.com/manwcismo/dupehunter.git
cd dupehunter

# 方式一：免安装，直接运行
python -m dupehunter <目录...>

# 方式二：安装后用命令
pip install .
dupehunter <目录...>
```

```bash
# 只报告（默认，什么都不删）
python -m dupehunter ~/Downloads ~/Documents

# 忽略小文件、排除目录/通配
python -m dupehunter ~/Downloads --min-size 10K --exclude .git --exclude node_modules --exclude '*.tmp'

# 机器可读输出
python -m dupehunter ~/Downloads --json

# 预览将要处理哪些文件（不真动）
python -m dupehunter ~/Downloads --trash ~/dupe-trash --dry-run

# 把多余副本移到回收站目录（推荐）
python -m dupehunter ~/Downloads --trash ~/dupe-trash

# 真删（必须显式加 --delete）
python -m dupehunter ~/Downloads --delete
```

| 参数 | 说明 |
|---|---|
| `目录...` | 一个或多个要扫描的目录（递归），也可以传单个文件 |
| `--json` | 输出 JSON（组、SHA-256、大小、可释放空间、保留文件、操作记录） |
| `--min-size SIZE` | 忽略小于 SIZE 的文件，如 `1024`、`10K`、`5M`、`1G`、`2TB`（二进制单位，`KB`/`MB` 同义） |
| `--exclude PATTERN` | 按目录名/文件名（不含路径）排除，支持通配，可重复，如 `--exclude .git --exclude '*.log'` |
| `--follow-symlinks` | 跟随符号链接（默认跳过；跟随时有环路保护，不会死循环） |
| `--keep oldest\|newest\|shortest-path` | 保留哪一份：最旧（默认）/ 最新 / 路径最短 |
| `--trash DIR` | 把多余副本移到 DIR，保持相对路径，重名自动改名，**绝不覆盖** |
| `--delete` | 永久删除多余副本（与 `--trash` 二选一） |
| `--dry-run` | 配合 `--trash`/`--delete` 预览，不做任何改动（单独用会警告且只报告） |
| `--version` | 打印版本 |

## 安全删除说明

- **默认只报告**，不移动、不删除任何文件。
- `--trash DIR` 是推荐方式：多余副本被移到你指定的目录并保持相对路径；目标位置已有同名文件时自动改名为 `名字 (1).ext`，绝不覆盖，确认无误后你再手动清空。
- `--delete` 才会真删，且必须显式写出；执行前会先打印将处理的完整清单
  （`--json` 时清单打到 stderr，stdout 保持纯 JSON）。
- `--trash` 目录建议放在扫描目录**之外**；放在里面下次扫描会被重新扫到，
  副本会越堆越多（工具会警告但不阻止）。
- 读不了的文件/目录会被跳过并在 stderr 警告，不会静默漏报。
- 退出码：0 = 成功；1 = 有文件处理失败；2 = 参数/路径错误。
- 拿不准时先加 `--dry-run` 看清单。
- 每组始终保留 1 份（由 `--keep` 决定），不会把一组删光。

## 限制

- 只按**内容完全相同**判定；照片的相似图、改过尺寸的副本不算重复。
- 空文件彼此算重复组（可释放空间为 0）；可用 `--min-size 1` 忽略空文件。
- 硬链接指向同一 inode 的文件只计一次（它们本来就不多占空间）。
- 扫描期间文件被修改可能导致哈希与实际内容不一致；重要清理前建议先 `--dry-run`。
- 网页演示版在浏览器内存中哈希，**大文件可能很慢或导致标签页内存不足**；大批量/大文件请用命令行版。

## 测试

```bash
python -m unittest discover -s tests -v
```

## License

MIT © manwcismo

---

## English

Find duplicate files by content (SHA-256) and reclaim disk space safely. Zero third-party dependencies; Python 3.10+ standard library only.

🌐 Live demo (pure front-end, files never leave your browser): https://manwcismo.github.io/dupehunter/

### How it works

1. Recursively scan one or more directories and group files by **size**;
2. Hash only same-size files: a head+tail sample hash for a fast pre-filter, then a **full SHA-256** (read in 1 MiB chunks) to confirm;
3. Files with identical content form a group; the report shows each group, per-file size, and reclaimable space (total of all but one copy per group).

Same-size files with different content are **not** false positives, and files differing only in the middle are correctly separated by the full hash.

### Usage

```bash
git clone https://github.com/manwcismo/dupehunter.git && cd dupehunter
python -m dupehunter <dirs...>          # run without installing
pip install . && dupehunter <dirs...>   # or install the command

python -m dupehunter ~/Downloads ~/Documents                       # report only (default)
python -m dupehunter ~/Downloads --min-size 10K --exclude .git --exclude '*.tmp'
python -m dupehunter ~/Downloads --json                            # machine-readable
python -m dupehunter ~/Downloads --trash ~/dupe-trash --dry-run    # preview
python -m dupehunter ~/Downloads --trash ~/dupe-trash              # move extras (recommended)
python -m dupehunter ~/Downloads --delete                          # permanent delete (explicit)
```

| Option | Description |
|---|---|
| `dirs...` | One or more directories to scan recursively (files also accepted) |
| `--json` | JSON output (groups, SHA-256, sizes, reclaimable, keeper, actions) |
| `--min-size SIZE` | Ignore files smaller than SIZE, e.g. `1024`, `10K`, `5M`, `1G`, `2TB` (binary units; `KB`/`MB` accepted) |
| `--exclude PATTERN` | Exclude by dir/file name (basename only) or glob; repeatable |
| `--follow-symlinks` | Follow symlinks (skipped by default; cycle-safe when enabled) |
| `--keep oldest\|newest\|shortest-path` | Which copy to keep (default: oldest) |
| `--trash DIR` | Move extra copies into DIR, preserving relative paths, auto-renaming on collision, **never overwriting** |
| `--delete` | Permanently delete extra copies (mutually exclusive with `--trash`) |
| `--dry-run` | With `--trash`/`--delete`, print the plan and change nothing (alone it warns and only reports) |
| `--version` | Print version |

### Safe deletion

- **Report-only by default** — nothing is moved or deleted.
- `--trash DIR` is the recommended route: extras are moved preserving relative paths, collisions are renamed to `name (1).ext`, never overwritten; empty the trash yourself once you're sure.
- `--delete` is the only way to truly delete, it must be typed explicitly, and the full list is printed before anything happens (to stderr with `--json`, keeping stdout pure JSON).
- Keep the `--trash` dir **outside** the scanned roots, or it will be rescanned next run (the tool warns but does not forbid it).
- Unreadable files/dirs are skipped with a warning on stderr, never silently.
- Exit codes: 0 = ok, 1 = some files failed to process, 2 = bad option/path.
- When in doubt, preview with `--dry-run`. One copy per group is always kept (`--keep` decides which).

### Limitations

- Only **byte-identical** content counts; visually similar photos or resized copies are not duplicates.
- Empty files form a duplicate group (0 reclaimable); use `--min-size 1` to ignore them.
- Hard links to the same inode are counted once (they don't use extra space anyway).
- Files modified mid-scan may hash inconsistently; preview with `--dry-run` before important cleanups.
- The web demo hashes in browser memory: **large files may be slow or exhaust tab memory** — use the CLI for bulk/large files.

### Tests

```bash
python -m unittest discover -s tests -v
```

### License

MIT © manwcismo
