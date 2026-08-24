#!/usr/bin/env python3
"""Build an F1C200S SD-card image with a Tk GUI or from the command line.

Run without arguments to open the GUI.  Run with any CLI option to use the
command-line mode, for example::

    ./mksdcard.py --buildroot ../.. --force

The GUI stores its last values and recent successful builds beside this script
in ``mksdcard.settings.json``.  It only prints a removable-disk ``dd`` command;
it never writes a physical disk itself.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable


SECTOR_SIZE = 512
MIB = 1024 * 1024
UBOOT_OFFSET = 8 * 1024
BOOT_START = 1 * MIB
DISK_SIGNATURE = 0x44585844  # "DXXD"; PARTUUID 44585844-01/-02

KERNEL_ADDR_R = "0x81000000"
FDT_ADDR_R = "0x81f00000"
DEFAULT_BOOTARGS = (
    "earlycon=uart8250,mmio32,0x01c25400 "
    "keep_bootcon "
    "console=tty1 console=ttyS0,115200n8 "
    "fbcon=font:VGA8x16 "
    "ignore_loglevel loglevel=4 initcall_debug "
    "root=/dev/mmcblk0p2 rootwait rw"
)
DEFAULT_BOOTCMD = f"""\
echo "Booting DXXDX F1C200S..."

setenv kernel_addr_r {KERNEL_ADDR_R}
setenv fdt_addr_r {FDT_ADDR_R}
setenv bootargs '{{{{bootargs}}}}'

ext4load mmc 0:1 ${{kernel_addr_r}} /zImage
ext4load mmc 0:1 ${{fdt_addr_r}} /dxxdx.dtb
bootz ${{kernel_addr_r}} - ${{fdt_addr_r}}
"""
SETTINGS_VERSION = 1
HISTORY_LIMIT = 12


class ImageBuildError(RuntimeError):
    """A user-facing image construction failure."""


LogFunction = Callable[[str], None]


@dataclass
class ImageConfiguration:
    buildroot: str
    uboot: str
    kernel: str
    dtb: str
    rootfs: str
    output: str
    boot_mib: int = 32
    bootargs: str = DEFAULT_BOOTARGS
    bootcmd: str = DEFAULT_BOOTCMD
    target_device: str = "/dev/sda"
    force: bool = True

    def normalized(self) -> "ImageConfiguration":
        def absolute(value: str) -> str:
            return str(Path(value).expanduser().resolve())

        return ImageConfiguration(
            buildroot=absolute(self.buildroot),
            uboot=absolute(self.uboot),
            kernel=absolute(self.kernel),
            dtb=absolute(self.dtb),
            rootfs=absolute(self.rootfs),
            output=absolute(self.output),
            boot_mib=self.boot_mib,
            bootargs=" ".join(self.bootargs.split()),
            bootcmd=self.bootcmd.strip(),
            target_device=self.target_device.strip(),
            force=self.force,
        )


@dataclass
class BuildResult:
    output: Path
    boot_size: int
    root_start: int
    root_size: int
    made_boot_scr: bool
    dd_text: str


def align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def require_file(path: Path, description: str) -> Path:
    if not path.is_file():
        raise ImageBuildError(f"{description}不存在：{path}")
    return path


def find_program(buildroot: Path, name: str) -> Path | None:
    candidates = [
        buildroot / "output" / "host" / "bin" / name,
        buildroot / "output" / "host" / "sbin" / name,
    ]

    if name == "mkimage":
        candidates.extend(
            sorted(
                buildroot.glob("output/build/uboot-*/tools/mkimage"),
                reverse=True,
            )
        )

    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate

    system_program = shutil.which(name)
    return Path(system_program) if system_program else None


def run(command: list[str], log: LogFunction) -> None:
    log("+ " + shlex.join(command))
    completed = subprocess.run(
        command,
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if completed.stdout:
        for line in completed.stdout.rstrip().splitlines():
            log(line)
    if completed.returncode != 0:
        raise ImageBuildError(
            f"命令退出状态为 {completed.returncode}：{shlex.join(command)}"
        )


def write_boot_files(
    boot_tree: Path,
    artifact_directory: Path,
    kernel: Path,
    dtb: Path,
    bootargs: str,
    bootcmd: str,
    mkimage: Path | None,
    log: LogFunction,
) -> bool:
    boot_cmd_template = bootcmd.strip() or DEFAULT_BOOTCMD.strip()
    boot_cmd = boot_cmd_template.replace("{{bootargs}}", bootargs) + "\n"

    extlinux_conf = f"""\
DEFAULT dxxdx
TIMEOUT 10

LABEL dxxdx
    MENU LABEL DXXDX F1C200S
    LINUX /zImage
    FDT /dxxdx.dtb
    APPEND {bootargs}
"""

    shutil.copy2(kernel, boot_tree / "zImage")
    shutil.copy2(dtb, boot_tree / "dxxdx.dtb")

    (boot_tree / "boot.cmd").write_text(boot_cmd, encoding="utf-8")
    (artifact_directory / "boot.cmd").write_text(boot_cmd, encoding="utf-8")

    extlinux_directory = boot_tree / "extlinux"
    extlinux_directory.mkdir()
    (extlinux_directory / "extlinux.conf").write_text(
        extlinux_conf,
        encoding="ascii",
    )

    if mkimage is None:
        return False

    run(
        [
            str(mkimage),
            "-A",
            "arm",
            "-O",
            "linux",
            "-T",
            "script",
            "-C",
            "none",
            "-n",
            "DXXDX F1C200S boot",
            "-d",
            str(boot_tree / "boot.cmd"),
            str(boot_tree / "boot.scr"),
        ],
        log,
    )
    shutil.copy2(boot_tree / "boot.scr", artifact_directory / "boot.scr")
    return True


def make_boot_filesystem(
    configuration: ImageConfiguration,
    log: LogFunction,
) -> tuple[Path, bool]:
    buildroot = Path(configuration.buildroot)
    artifact_directory = Path(configuration.output).parent
    artifact_directory.mkdir(parents=True, exist_ok=True)

    mke2fs = find_program(buildroot, "mke2fs")
    if mke2fs is None:
        raise ImageBuildError(
            "找不到 mke2fs；请构建 host-e2fsprogs 或安装 e2fsprogs"
        )

    mkimage = find_program(buildroot, "mkimage")
    boot_image = artifact_directory / "boot.ext2"

    with tempfile.TemporaryDirectory(prefix="dxxdx-boot-") as temporary:
        boot_tree = Path(temporary)
        made_boot_scr = write_boot_files(
            boot_tree=boot_tree,
            artifact_directory=artifact_directory,
            kernel=Path(configuration.kernel),
            dtb=Path(configuration.dtb),
            bootargs=configuration.bootargs,
            bootcmd=configuration.bootcmd,
            mkimage=mkimage,
            log=log,
        )

        required = sum(
            path.stat().st_size
            for path in boot_tree.rglob("*")
            if path.is_file()
        )
        requested_size = configuration.boot_mib * MIB
        minimum_size = align_up(required + 8 * MIB, MIB)
        boot_size = max(requested_size, minimum_size)

        with boot_image.open("wb") as stream:
            stream.truncate(boot_size)

        run(
            [
                str(mke2fs),
                "-q",
                "-t",
                "ext2",
                "-F",
                "-L",
                "DXXDX_BOOT",
                "-m",
                "0",
                "-O",
                "^64bit,^metadata_csum",
                "-d",
                str(boot_tree),
                str(boot_image),
            ],
            log,
        )

    return boot_image, made_boot_scr


def lba_to_chs(lba: int) -> bytes:
    heads = 255
    sectors = 63
    cylinder = lba // (heads * sectors)
    if cylinder > 1023:
        return b"\xfe\xff\xff"

    remainder = lba % (heads * sectors)
    head = remainder // sectors
    sector = remainder % sectors + 1
    sector_cylinder = (sector & 0x3F) | ((cylinder >> 2) & 0xC0)
    return bytes((head, sector_cylinder, cylinder & 0xFF))


def partition_entry(
    bootable: bool,
    partition_type: int,
    start_lba: int,
    sector_count: int,
) -> bytes:
    if not 0 < start_lba <= 0xFFFFFFFF:
        raise ImageBuildError("MBR 分区起点超出 32 位范围")
    if not 0 < sector_count <= 0xFFFFFFFF:
        raise ImageBuildError("MBR 分区大小超出 32 位范围")

    end_lba = start_lba + sector_count - 1
    return struct.pack(
        "<B3sB3sII",
        0x80 if bootable else 0x00,
        lba_to_chs(start_lba),
        partition_type,
        lba_to_chs(end_lba),
        start_lba,
        sector_count,
    )


def make_mbr(
    boot_start: int,
    boot_size: int,
    root_start: int,
    root_size: int,
) -> bytes:
    mbr = bytearray(SECTOR_SIZE)
    struct.pack_into("<I", mbr, 440, DISK_SIGNATURE)

    mbr[446:462] = partition_entry(
        True,
        0x83,
        boot_start // SECTOR_SIZE,
        boot_size // SECTOR_SIZE,
    )
    mbr[462:478] = partition_entry(
        False,
        0x83,
        root_start // SECTOR_SIZE,
        root_size // SECTOR_SIZE,
    )
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr)


def copy_at(source: Path, destination, offset: int) -> None:
    destination.seek(offset)
    with source.open("rb") as stream:
        shutil.copyfileobj(stream, destination, length=4 * MIB)


def build_disk_image(
    configuration: ImageConfiguration,
    boot_image: Path,
) -> tuple[int, int, int]:
    uboot = Path(configuration.uboot)
    rootfs = Path(configuration.rootfs)
    output = Path(configuration.output)

    uboot_end = UBOOT_OFFSET + uboot.stat().st_size
    if uboot_end > BOOT_START:
        raise ImageBuildError(
            "U-Boot 与第一个分区重叠："
            f"end=0x{uboot_end:x}, partition-start=0x{BOOT_START:x}"
        )

    if output.exists() and not configuration.force:
        raise ImageBuildError(f"输出已存在：{output}；请允许覆盖")

    boot_size = align_up(boot_image.stat().st_size, MIB)
    root_start = align_up(BOOT_START + boot_size, MIB)
    root_size = align_up(rootfs.stat().st_size, MIB)
    image_size = root_start + root_size + MIB
    mbr = make_mbr(BOOT_START, boot_size, root_start, root_size)

    temporary_output = output.with_suffix(output.suffix + ".tmp")
    try:
        with temporary_output.open("w+b") as image:
            image.truncate(image_size)
            image.seek(0)
            image.write(mbr)
            copy_at(uboot, image, UBOOT_OFFSET)
            copy_at(boot_image, image, BOOT_START)
            copy_at(rootfs, image, root_start)
        os.replace(temporary_output, output)
    finally:
        if temporary_output.exists():
            temporary_output.unlink()

    return boot_size, root_start, root_size


def make_dd_text(output: Path, target_device: str) -> str:
    quoted_output = shlex.quote(str(output))
    quoted_device = shlex.quote(target_device)
    return "\n".join(
        [
            f"lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINTS {quoted_device}",
            f"sudo dd if={quoted_output} of={quoted_device} "
            "bs=4M status=progress conv=fsync",
            "sync",
        ]
    )


def validate_configuration(
    configuration: ImageConfiguration,
) -> ImageConfiguration:
    configuration = configuration.normalized()
    require_file(Path(configuration.uboot), "U-Boot")
    require_file(Path(configuration.kernel), "Linux 内核")
    require_file(Path(configuration.dtb), "设备树")
    require_file(Path(configuration.rootfs), "根文件系统")

    if configuration.boot_mib <= 0:
        raise ImageBuildError("boot 分区大小必须大于 0 MiB")
    if not configuration.bootargs:
        raise ImageBuildError("bootargs 不能为空")
    if not configuration.target_device.startswith("/dev/"):
        raise ImageBuildError("目标设备必须是 /dev/ 下的完整路径")

    output_parent = Path(configuration.output).parent
    output_parent.mkdir(parents=True, exist_ok=True)
    return configuration


def build_from_configuration(
    configuration: ImageConfiguration,
    log: LogFunction = print,
) -> BuildResult:
    configuration = validate_configuration(configuration)
    log("开始生成 DXXDX F1C200S SD 卡镜像")
    log(f"输出：{configuration.output}")

    boot_image, made_boot_scr = make_boot_filesystem(configuration, log)
    boot_size, root_start, root_size = build_disk_image(
        configuration,
        boot_image,
    )
    output = Path(configuration.output)
    dd_text = make_dd_text(output, configuration.target_device)

    log("")
    log(f"已生成：{output}")
    log(f"U-Boot：    偏移 {UBOOT_OFFSET // 1024} KiB")
    log(
        f"boot.ext2：偏移 {BOOT_START // MIB} MiB，"
        f"大小 {boot_size // MIB} MiB"
    )
    log(
        f"rootfs：    偏移 {root_start // MIB} MiB，"
        f"分区大小 {root_size // MIB} MiB"
    )
    log("根设备：/dev/mmcblk0p2")
    log("PARTUUID：44585844-02")
    if not made_boot_scr:
        log("警告：未找到 mkimage，未生成 boot.scr；extlinux 仍可用。")

    return BuildResult(
        output=output,
        boot_size=boot_size,
        root_start=root_start,
        root_size=root_size,
        made_boot_scr=made_boot_scr,
        dd_text=dd_text,
    )


def default_buildroot() -> Path:
    script = Path(__file__).resolve()
    if len(script.parents) >= 3:
        candidate = script.parents[2]
        if (candidate / "output" / "images").is_dir():
            return candidate
    return Path.cwd()


def configuration_for_buildroot(buildroot: Path) -> ImageConfiguration:
    buildroot = buildroot.expanduser().resolve()
    images = buildroot / "output" / "images"
    dtb_candidates = [
        images / "dxxdx.dtb",
        images / "dxxdx-5.11.dtb",
        images / "dxxdx-7.1.dtb",
    ]
    dtb = next((path for path in dtb_candidates if path.exists()), dtb_candidates[0])
    return ImageConfiguration(
        buildroot=str(buildroot),
        uboot=str(images / "u-boot-sunxi-with-spl.bin"),
        kernel=str(images / "zImage"),
        dtb=str(dtb),
        rootfs=str(images / "rootfs.ext2"),
        output=str(images / "sdcard.img"),
    )


class SettingsStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> tuple[dict | None, list[dict]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, []
        except (OSError, json.JSONDecodeError):
            return None, []

        if data.get("version") != SETTINGS_VERSION:
            return None, []
        last = data.get("last")
        history = data.get("history", [])
        return last if isinstance(last, dict) else None, [
            item for item in history if isinstance(item, dict)
        ]

    def save(self, last: dict, history: list[dict]) -> None:
        payload = {
            "version": SETTINGS_VERSION,
            "last": last,
            "history": history[:HISTORY_LIMIT],
        }
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.path)


def launch_gui() -> int:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        from tkinter.scrolledtext import ScrolledText
    except ImportError as error:
        raise ImageBuildError("当前 Python 没有安装 Tk 支持") from error

    class SdCardApplication:
        def __init__(self, root: "tk.Tk"):
            self.root = root
            self.root.title("DXXDX · F1C200S SD Card Builder")
            self.root.minsize(900, 720)
            self.root.geometry("1040x800")

            self.store = SettingsStore(
                Path(__file__).resolve().with_name("mksdcard.settings.json")
            )
            last, self.history = self.store.load()
            initial = self._configuration_from_dict(last)
            if initial is None:
                initial = configuration_for_buildroot(default_buildroot())

            self.events: queue.Queue[tuple[str, object]] = queue.Queue()
            self.building = False
            self.variables = {
                "buildroot": tk.StringVar(value=initial.buildroot),
                "uboot": tk.StringVar(value=initial.uboot),
                "kernel": tk.StringVar(value=initial.kernel),
                "dtb": tk.StringVar(value=initial.dtb),
                "rootfs": tk.StringVar(value=initial.rootfs),
                "output": tk.StringVar(value=initial.output),
                "boot_mib": tk.StringVar(value=str(initial.boot_mib)),
                "target_device": tk.StringVar(value=initial.target_device),
                "force": tk.BooleanVar(value=initial.force),
            }
            self.dd_variable = tk.StringVar(value="镜像生成后在这里给出写卡命令")

            self._configure_style(ttk)
            self._build_widgets(tk, ttk, filedialog, ScrolledText)
            self._set_bootargs(initial.bootargs)
            self._set_bootcmd(initial.bootcmd)
            self._refresh_history()
            self.root.protocol("WM_DELETE_WINDOW", self._close)
            self.root.after(100, self._poll_events)

        def _configure_style(self, ttk_module) -> None:
            style = ttk_module.Style(self.root)
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
            style.configure("Title.TLabel", font=("Sans", 19, "bold"))
            style.configure("Subtitle.TLabel", foreground="#586174")
            style.configure("Section.TLabelframe", padding=12)
            style.configure("Section.TLabelframe.Label", font=("Sans", 11, "bold"))
            style.configure("Build.TButton", font=("Sans", 11, "bold"), padding=(18, 10))

        def _build_widgets(self, tk_module, ttk_module, filedialog_module, scrolled_text) -> None:
            outer = ttk_module.Frame(self.root, padding=18)
            outer.pack(fill="both", expand=True)

            header = ttk_module.Frame(outer)
            header.pack(fill="x", pady=(0, 14))
            ttk_module.Label(
                header,
                text="F1C200S SD Card Builder",
                style="Title.TLabel",
            ).pack(anchor="w")
            ttk_module.Label(
                header,
                text="选择 Buildroot 产物，生成可直接写入 SD 卡的 MBR 镜像",
                style="Subtitle.TLabel",
            ).pack(anchor="w", pady=(3, 0))

            history_frame = ttk_module.Frame(header)
            history_frame.pack(fill="x", pady=(10, 0))
            ttk_module.Label(history_frame, text="最近配置").pack(side="left")
            self.history_combo = ttk_module.Combobox(
                history_frame,
                state="readonly",
                width=58,
            )
            self.history_combo.pack(side="left", fill="x", expand=True, padx=8)
            self.history_combo.bind("<<ComboboxSelected>>", self._restore_history)
            ttk_module.Button(
                history_frame,
                text="保存当前默认值",
                command=self._save_current_safely,
            ).pack(side="left")

            files = ttk_module.LabelFrame(
                outer,
                text="输入与输出",
                style="Section.TLabelframe",
            )
            files.pack(fill="x")
            files.columnconfigure(1, weight=1)

            rows = [
                ("buildroot", "Buildroot 根目录", "directory"),
                ("uboot", "U-Boot SPL", "file"),
                ("kernel", "Linux zImage", "file"),
                ("dtb", "设备树 DTB", "file"),
                ("rootfs", "rootfs.ext2", "file"),
                ("output", "输出 sdcard.img", "save"),
            ]
            for row, (key, label, kind) in enumerate(rows):
                ttk_module.Label(files, text=label).grid(
                    row=row,
                    column=0,
                    sticky="w",
                    padx=(0, 10),
                    pady=4,
                )
                ttk_module.Entry(files, textvariable=self.variables[key]).grid(
                    row=row,
                    column=1,
                    sticky="ew",
                    pady=4,
                )
                command = lambda k=key, t=kind: self._browse(k, t, filedialog_module)
                ttk_module.Button(files, text="选择…", command=command).grid(
                    row=row,
                    column=2,
                    padx=(8, 0),
                    pady=4,
                )

            ttk_module.Button(
                files,
                text="按 Buildroot 目录自动填写标准产物",
                command=self._autofill,
            ).grid(row=len(rows), column=1, sticky="w", pady=(8, 0))

            options = ttk_module.LabelFrame(
                outer,
                text="镜像参数",
                style="Section.TLabelframe",
            )
            options.pack(fill="x", pady=(12, 0))
            options.columnconfigure(3, weight=1)
            ttk_module.Label(options, text="Boot 分区").grid(row=0, column=0, sticky="w")
            ttk_module.Spinbox(
                options,
                from_=8,
                to=1024,
                width=8,
                textvariable=self.variables["boot_mib"],
            ).grid(row=0, column=1, sticky="w", padx=(8, 4))
            ttk_module.Label(options, text="MiB").grid(row=0, column=2, sticky="w")
            ttk_module.Label(options, text="写卡目标").grid(
                row=0, column=3, sticky="e", padx=(24, 8)
            )
            ttk_module.Entry(
                options,
                width=18,
                textvariable=self.variables["target_device"],
            ).grid(row=0, column=4, sticky="e")
            ttk_module.Checkbutton(
                options,
                text="覆盖已有 sdcard.img",
                variable=self.variables["force"],
            ).grid(row=0, column=5, sticky="e", padx=(18, 0))

            boot_notebook = ttk_module.Notebook(options)
            boot_notebook.grid(
                row=1,
                column=0,
                columnspan=6,
                sticky="ew",
                pady=(10, 0),
            )

            bootargs_tab = ttk_module.Frame(boot_notebook, padding=6)
            bootcmd_tab = ttk_module.Frame(boot_notebook, padding=6)
            boot_notebook.add(bootargs_tab, text="Kernel bootargs")
            boot_notebook.add(bootcmd_tab, text="U-Boot boot.cmd")
            bootargs_tab.columnconfigure(0, weight=1)
            bootcmd_tab.columnconfigure(0, weight=1)

            self.bootargs_text = tk_module.Text(
                bootargs_tab,
                height=6,
                wrap="word",
            )
            self.bootargs_text.grid(row=0, column=0, sticky="ew")

            bootcmd_toolbar = ttk_module.Frame(bootcmd_tab)
            bootcmd_toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
            ttk_module.Label(
                bootcmd_toolbar,
                text="{{bootargs}} 会在生成时替换为 Kernel bootargs",
                style="Subtitle.TLabel",
            ).pack(side="left")
            ttk_module.Button(
                bootcmd_toolbar,
                text="恢复默认脚本",
                command=lambda: self._set_bootcmd(DEFAULT_BOOTCMD),
            ).pack(side="right")
            self.bootcmd_text = tk_module.Text(
                bootcmd_tab,
                height=8,
                wrap="none",
                font=("Monospace", 9),
            )
            self.bootcmd_text.grid(row=1, column=0, sticky="ew")

            actions = ttk_module.Frame(outer)
            actions.pack(fill="x", pady=12)
            self.build_button = ttk_module.Button(
                actions,
                text="生成 SD 卡镜像",
                style="Build.TButton",
                command=self._start_build,
            )
            self.build_button.pack(side="left")
            self.progress = ttk_module.Progressbar(actions, mode="indeterminate")
            self.progress.pack(side="left", fill="x", expand=True, padx=14)
            self.status_label = ttk_module.Label(actions, text="就绪")
            self.status_label.pack(side="right")

            command_frame = ttk_module.LabelFrame(
                outer,
                text="写卡命令（仅生成文本，不自动执行）",
                style="Section.TLabelframe",
            )
            command_frame.pack(fill="x")
            command_frame.columnconfigure(0, weight=1)
            ttk_module.Entry(
                command_frame,
                textvariable=self.dd_variable,
                state="readonly",
            ).grid(row=0, column=0, sticky="ew")
            self.copy_button = ttk_module.Button(
                command_frame,
                text="复制完整命令",
                command=self._copy_dd,
                state="disabled",
            )
            self.copy_button.grid(row=0, column=1, padx=(8, 0))

            log_frame = ttk_module.LabelFrame(
                outer,
                text="构建日志",
                style="Section.TLabelframe",
            )
            log_frame.pack(fill="both", expand=True, pady=(12, 0))
            self.log_text = scrolled_text(
                log_frame,
                height=12,
                wrap="word",
                font=("Monospace", 9),
                state="disabled",
            )
            self.log_text.pack(fill="both", expand=True)

            self.messagebox = messagebox

        def _configuration_from_dict(self, data: dict | None) -> ImageConfiguration | None:
            if not data:
                return None
            allowed = ImageConfiguration.__dataclass_fields__.keys()
            filtered = {key: value for key, value in data.items() if key in allowed}
            try:
                return ImageConfiguration(**filtered)
            except (TypeError, ValueError):
                return None

        def _current_configuration(self) -> ImageConfiguration:
            try:
                boot_mib = int(self.variables["boot_mib"].get())
            except ValueError as error:
                raise ImageBuildError("Boot 分区大小必须是整数") from error
            return ImageConfiguration(
                buildroot=self.variables["buildroot"].get(),
                uboot=self.variables["uboot"].get(),
                kernel=self.variables["kernel"].get(),
                dtb=self.variables["dtb"].get(),
                rootfs=self.variables["rootfs"].get(),
                output=self.variables["output"].get(),
                boot_mib=boot_mib,
                bootargs=self.bootargs_text.get("1.0", "end").strip(),
                bootcmd=self.bootcmd_text.get("1.0", "end").strip(),
                target_device=self.variables["target_device"].get(),
                force=bool(self.variables["force"].get()),
            )

        def _apply_configuration(self, configuration: ImageConfiguration) -> None:
            for key in ("buildroot", "uboot", "kernel", "dtb", "rootfs", "output"):
                self.variables[key].set(getattr(configuration, key))
            self.variables["boot_mib"].set(str(configuration.boot_mib))
            self.variables["target_device"].set(configuration.target_device)
            self.variables["force"].set(configuration.force)
            self._set_bootargs(configuration.bootargs)
            self._set_bootcmd(configuration.bootcmd)

        def _set_bootargs(self, value: str) -> None:
            self.bootargs_text.delete("1.0", "end")
            self.bootargs_text.insert("1.0", value)

        def _set_bootcmd(self, value: str) -> None:
            self.bootcmd_text.delete("1.0", "end")
            self.bootcmd_text.insert("1.0", value)

        def _browse(self, key: str, kind: str, dialog) -> None:
            current = Path(self.variables[key].get()).expanduser()
            initial = current if current.is_dir() else current.parent
            if not initial.exists():
                initial = Path.cwd()

            if kind == "directory":
                selected = dialog.askdirectory(initialdir=initial)
            elif kind == "save":
                selected = dialog.asksaveasfilename(
                    initialdir=initial,
                    initialfile=current.name or "sdcard.img",
                    defaultextension=".img",
                    filetypes=(("Disk image", "*.img"), ("All files", "*")),
                )
            else:
                selected = dialog.askopenfilename(initialdir=initial)
            if not selected:
                return
            self.variables[key].set(selected)
            if key == "buildroot":
                self._autofill()

        def _autofill(self) -> None:
            buildroot = Path(self.variables["buildroot"].get())
            configuration = configuration_for_buildroot(buildroot)
            preserved = self._current_configuration()
            configuration.boot_mib = preserved.boot_mib
            configuration.bootargs = preserved.bootargs
            configuration.bootcmd = preserved.bootcmd
            configuration.target_device = preserved.target_device
            configuration.force = preserved.force
            self._apply_configuration(configuration)

        def _history_label(self, item: dict, index: int) -> str:
            timestamp = item.get("saved_at", "未知时间")
            output = Path(str(item.get("output", "sdcard.img"))).name
            dtb = Path(str(item.get("dtb", "未知 DTB"))).name
            return f"{index + 1:02d} · {timestamp} · {dtb} → {output}"

        def _refresh_history(self) -> None:
            labels = [self._history_label(item, index) for index, item in enumerate(self.history)]
            self.history_combo["values"] = labels
            if labels:
                self.history_combo.current(0)

        def _restore_history(self, _event=None) -> None:
            index = self.history_combo.current()
            if index < 0 or index >= len(self.history):
                return
            configuration = self._configuration_from_dict(self.history[index])
            if configuration is not None:
                self._apply_configuration(configuration)

        def _remember(self, configuration: ImageConfiguration) -> None:
            item = asdict(configuration)
            item["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            identity_keys = ("uboot", "kernel", "dtb", "rootfs", "output")
            self.history = [
                old
                for old in self.history
                if any(old.get(key) != item.get(key) for key in identity_keys)
            ]
            self.history.insert(0, item)
            self.history = self.history[:HISTORY_LIMIT]
            self.store.save(asdict(configuration), self.history)
            self._refresh_history()

        def _save_current_safely(self) -> None:
            try:
                configuration = self._current_configuration().normalized()
                self._remember(configuration)
            except (ImageBuildError, OSError) as error:
                self.messagebox.showerror("保存失败", str(error))
                return
            self.status_label.configure(text="默认值已保存")

        def _append_log(self, text: str) -> None:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", text + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        def _start_build(self) -> None:
            if self.building:
                return
            try:
                configuration = validate_configuration(self._current_configuration())
            except (ImageBuildError, OSError) as error:
                self.messagebox.showerror("配置有误", str(error))
                return

            self.building = True
            self.build_button.configure(state="disabled")
            self.copy_button.configure(state="disabled")
            self.progress.start(12)
            self.status_label.configure(text="正在构建…")
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

            worker = threading.Thread(
                target=self._build_worker,
                args=(configuration,),
                daemon=True,
            )
            worker.start()

        def _build_worker(self, configuration: ImageConfiguration) -> None:
            try:
                result = build_from_configuration(
                    configuration,
                    log=lambda message: self.events.put(("log", message)),
                )
                self.events.put(("success", (configuration, result)))
            except Exception as error:  # Present the complete worker failure in Tk.
                self.events.put(("failure", error))

        def _poll_events(self) -> None:
            try:
                while True:
                    kind, payload = self.events.get_nowait()
                    if kind == "log":
                        self._append_log(str(payload))
                    elif kind == "success":
                        configuration, result = payload
                        self._finish_success(configuration, result)
                    elif kind == "failure":
                        self._finish_failure(payload)
            except queue.Empty:
                pass
            self.root.after(100, self._poll_events)

        def _set_idle(self) -> None:
            self.building = False
            self.progress.stop()
            self.build_button.configure(state="normal")

        def _finish_success(
            self,
            configuration: ImageConfiguration,
            result: BuildResult,
        ) -> None:
            self._set_idle()
            self.status_label.configure(text="镜像生成完成")
            self.dd_variable.set(result.dd_text.replace("\n", "  &&  "))
            self.full_dd_text = result.dd_text
            self.copy_button.configure(state="normal")
            try:
                self._remember(configuration)
            except OSError as error:
                self._append_log(f"警告：无法保存历史配置：{error}")
            self._append_log("")
            self._append_log("写卡命令：")
            for line in result.dd_text.splitlines():
                self._append_log(line)
            self.messagebox.showinfo("构建完成", f"已生成：\n{result.output}")

        def _finish_failure(self, error: object) -> None:
            self._set_idle()
            self.status_label.configure(text="构建失败")
            self._append_log("")
            self._append_log(f"错误：{error}")
            self.messagebox.showerror("构建失败", str(error))

        def _copy_dd(self) -> None:
            text = getattr(self, "full_dd_text", "")
            if not text:
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
            self.status_label.configure(text="写卡命令已复制")

        def _close(self) -> None:
            if self.building:
                if not self.messagebox.askyesno(
                    "仍在构建",
                    "镜像仍在生成，确定关闭窗口吗？",
                ):
                    return
            try:
                configuration = self._current_configuration().normalized()
                self.store.save(asdict(configuration), self.history)
            except (ImageBuildError, OSError):
                pass
            self.root.destroy()

    root = tk.Tk()
    SdCardApplication(root)
    root.mainloop()
    return 0


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build an MBR F1C200S SD-card image from Buildroot outputs"
    )
    parser.add_argument(
        "--buildroot",
        type=Path,
        default=default_buildroot(),
        help="Buildroot top directory",
    )
    parser.add_argument("--uboot", type=Path, help="U-Boot SPL binary")
    parser.add_argument("--kernel", type=Path, help="Linux zImage")
    parser.add_argument("--dtb", type=Path, help="device-tree blob")
    parser.add_argument("--rootfs", type=Path, help="rootfs.ext2 image")
    parser.add_argument("--output", type=Path, help="output sdcard image")
    parser.add_argument(
        "--boot-mib",
        type=int,
        default=32,
        help="minimum boot filesystem size in MiB",
    )
    parser.add_argument("--bootargs", default=DEFAULT_BOOTARGS)
    parser.add_argument(
        "--bootcmd-file",
        type=Path,
        help="read the U-Boot boot.cmd template from this file",
    )
    parser.add_argument("--target-device", default="/dev/sda")
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main_cli() -> int:
    arguments = parse_arguments()
    defaults = configuration_for_buildroot(arguments.buildroot)
    bootcmd = DEFAULT_BOOTCMD
    if arguments.bootcmd_file is not None:
        bootcmd = arguments.bootcmd_file.read_text(encoding="utf-8")
    configuration = ImageConfiguration(
        buildroot=str(arguments.buildroot),
        uboot=str(arguments.uboot or defaults.uboot),
        kernel=str(arguments.kernel or defaults.kernel),
        dtb=str(arguments.dtb or defaults.dtb),
        rootfs=str(arguments.rootfs or defaults.rootfs),
        output=str(arguments.output or defaults.output),
        boot_mib=arguments.boot_mib,
        bootargs=arguments.bootargs,
        bootcmd=bootcmd,
        target_device=arguments.target_device,
        force=arguments.force,
    )
    result = build_from_configuration(configuration)
    print()
    print("inspect:", shlex.join(["fdisk", "-l", str(result.output)]))
    print("flash:")
    print(result.dd_text)
    return 0


def main() -> int:
    if len(sys.argv) == 1:
        return launch_gui()
    return main_cli()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ImageBuildError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
