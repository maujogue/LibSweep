import os
import sys
import json
import shutil
import subprocess
import glob
import re
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import questionary
from questionary import Choice, Style, Separator
import questionary.constants
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.status import Status

try:
    import termios

    def flush_input():
        try:
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
        except Exception:
            pass
except ImportError:
    def flush_input():
        pass

console = Console()

custom_style = Style([
    ('qmark', 'fg:#FF00FF bold'),
    ('question', 'bold fg:#FFFFFF'),
    ('answer', 'fg:#00FFFF bold'),
    ('pointer', 'fg:#00FFFF bold'),
    ('highlighted', 'fg:#00FFFF bold noreverse'),
    ('selected', 'fg:#10B981 noreverse'),
    ('separator', 'fg:#666666'),
    ('instruction', 'fg:#888888 italic'),
    ('text', 'fg:#E5E7EB'),
    ('disabled', 'fg:#6B7280 italic'),
])


def patch_inquirer_control():
    from questionary.prompts.common import InquirerControl
    from questionary import Choice, Separator
    import questionary.constants

    def custom_get_choice_tokens(self):
        indicator_selected = getattr(questionary.constants, "INDICATOR_SELECTED", "●")
        indicator_unselected = getattr(questionary.constants, "INDICATOR_UNSELECTED", "○")

        tokens = []

        def append(index: int, choice: Choice):
            selected = choice.value in self.selected_options

            if index == self.pointed_at:
                if self.pointer is not None:
                    tokens.append(("class:pointer", " {} ".format(self.pointer)))
                else:
                    tokens.append(("class:text", " " * 3))

                tokens.append(("[SetCursorPosition]", ""))
            else:
                pointer_length = len(self.pointer) if self.pointer is not None else 1
                tokens.append(("class:text", " " * (2 + pointer_length)))

            if isinstance(choice, Separator):
                tokens.append(("class:separator", "{}".format(choice.title)))
            elif choice.disabled:
                if isinstance(choice.title, list):
                    tokens.append(
                        ("class:selected" if selected else "class:disabled", "- ")
                    )
                    tokens.extend(choice.title)
                else:
                    tokens.append(
                        (
                            "class:selected" if selected else "class:disabled",
                            "- {}".format(choice.title),
                        )
                    )

                tokens.append(
                    (
                        "class:selected" if selected else "class:disabled",
                        "{}".format(
                            ""
                            if isinstance(choice.disabled, bool)
                            else " ({})".format(choice.disabled)
                        ),
                    )
                )
            else:
                shortcut = choice.get_shortcut_title() if self.use_shortcuts else ""

                if selected:
                    if self.use_indicator:
                        indicator = indicator_selected + " "
                    else:
                        indicator = ""

                    tokens.append(("class:selected", "{}".format(indicator)))
                else:
                    if self.use_indicator:
                        indicator = indicator_unselected + " "
                    else:
                        indicator = ""

                    tokens.append(("class:text", "{}".format(indicator)))

                if isinstance(choice.title, list):
                    tokens.extend(choice.title)
                elif index == self.pointed_at:
                    tokens.append(
                        ("class:highlighted", "{}{}".format(shortcut, choice.title))
                    )
                elif selected:
                    tokens.append(
                        ("class:selected", "{}{}".format(shortcut, choice.title))
                    )
                else:
                    tokens.append(("class:text", "{}{}".format(shortcut, choice.title)))

            tokens.append(("", "\n"))

        for i, c in enumerate(self.filtered_choices):
            append(i, c)

        current = self.get_pointed_at()

        if self.show_selected:
            answer = current.get_shortcut_title() if self.use_shortcuts else ""

            answer += (
                current.title if isinstance(current.title, str) else current.title[0][1]
            )

            tokens.append(("class:text", "  Answer: {}".format(answer)))

        show_description = self.show_description and current.description is not None
        if show_description:
            tokens.append(
                ("class:text", "  Description: {}".format(current.description))
            )

        if not (self.show_selected or show_description):
            tokens.pop()

        return tokens

    InquirerControl._get_choice_tokens = custom_get_choice_tokens


patch_inquirer_control()

SESSION_SAVED_BYTES = 0


def get_dir_size(path):
    """Recursively computes directory size in bytes."""
    if not os.path.exists(path):
        return 0
    if os.path.isfile(path) or os.path.islink(path):
        try:
            return os.path.getsize(path)
        except Exception:
            return 0

    total = 0
    try:
        for root, dirs, files in os.walk(path):
            for f in files:
                fp = os.path.join(root, f)
                if not os.path.islink(fp):
                    try:
                        total += os.path.getsize(fp)
                    except Exception:
                        pass
    except Exception:
        pass
    return total


def format_size(size_in_bytes):
    """Formats bytes into human readable string (KB, MB, GB, etc.)."""
    if size_in_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    unit_idx = 0
    size = float(size_in_bytes)
    while size >= 1024.0 and unit_idx < len(units) - 1:
        size /= 1024.0
        unit_idx += 1
    return f"{size:.1f} {units[unit_idx]}"


def get_last_used_time(path):
    """Dynamically resolves when a directory/file or cask application was last used/accessed."""
    if not os.path.exists(path):
        return 0

    if path.endswith(".app"):
        try:
            res = subprocess.run(f'mdls -name kMDItemLastUsedDate "{path}"', shell=True, capture_output=True, text=True)
            if res.returncode == 0 and "kMDItemLastUsedDate" in res.stdout:
                parts = res.stdout.split("=")
                if len(parts) > 1:
                    val = parts[1].strip()
                    if val != "(null)" and val:
                        subparts = val.split(" ")
                        if len(subparts) >= 2:
                            date_part = subparts[0] + " " + subparts[1]
                            dt = datetime.strptime(date_part, "%Y-%m-%d %H:%M:%S")
                            return int(dt.timestamp())
        except Exception:
            pass

    max_time = 0
    try:
        stat_info = os.stat(path)
        max_time = max(stat_info.st_atime, stat_info.st_mtime)

        if os.path.isdir(path):
            count = 0
            for root, dirs, files in os.walk(path):
                for f in files:
                    fp = os.path.join(root, f)
                    if not os.path.islink(fp):
                        try:
                            fstat = os.stat(fp)
                            max_time = max(max_time, fstat.st_atime, fstat.st_mtime)
                        except Exception:
                            pass
                    count += 1
                    if count > 500:
                        break
                if count > 500:
                    break
    except Exception:
        pass
    return int(max_time)


def format_last_used(epoch_time):
    """Formats epoch timestamp into a beautiful fuzzy human relative description."""
    if epoch_time <= 0:
        return "Never"

    now = int(time.time())
    diff = now - epoch_time

    if diff < 0:
        return datetime.fromtimestamp(epoch_time).strftime("%Y-%m-%d")

    if diff < 3600 * 24:
        return "Today"
    elif diff < 3600 * 24 * 2:
        return "Yesterday"
    elif diff < 3600 * 24 * 7:
        days = diff // (3600 * 24)
        return f"{days}d ago"
    elif diff < 3600 * 24 * 30:
        weeks = diff // (3600 * 24 * 7)
        return f"{weeks}w ago"
    elif diff < 3600 * 24 * 365:
        months = diff // (3600 * 24 * 30)
        return f"{months}mo ago"
    else:
        years = diff // (3600 * 24 * 365)
        return f"{years}y ago"


def run_cmd(cmd):
    """Helper to run a shell command and return stdout or empty string on failure."""
    try:
        res = subprocess.run(cmd, shell=True, capture_output=True, text=True, check=True)
        return res.stdout.strip()
    except subprocess.CalledProcessError:
        return ""


def scan_brew():
    """Scans and parses installed Homebrew formulae and casks with descriptions, disk sizes, and last used times."""
    if not shutil.which("brew"):
        return []

    stdout = run_cmd("brew info --json=v2 --installed")
    if not stdout:
        return []

    try:
        data = json.loads(stdout)
    except Exception:
        return []

    packages = []

    cellar_bases = ["/opt/homebrew/Cellar", "/usr/local/Cellar"]
    cellar_base = next((b for b in cellar_bases if os.path.exists(b)), None)

    for formula in data.get("formulae", []):
        name = formula.get("name")
        desc = formula.get("desc", "No description found")
        version = "unknown"
        if formula.get("installed"):
            version = formula["installed"][0].get("version", "unknown")

        size_bytes = 0
        last_used = 0
        if cellar_base:
            formula_path = os.path.join(cellar_base, name)
            if os.path.exists(formula_path):
                size_bytes = get_dir_size(formula_path)
                last_used = get_last_used_time(formula_path)

        packages.append({
            "name": name,
            "version": version,
            "desc": desc,
            "type": "brew-formula",
            "manager": "brew",
            "size_bytes": size_bytes,
            "last_used": last_used
        })

    for cask in data.get("casks", []):
        name = cask.get("token")
        desc = cask.get("desc", "No description found")
        version = cask.get("version", "unknown")

        cask_path = None
        for art in cask.get("artifacts", []):
            if "app" in art:
                app_val = art["app"]
                target = art.get("target")
                if target:
                    cask_path = target
                elif isinstance(app_val, list) and app_val:
                    cask_path = os.path.join("/Applications", app_val[0])
                break

        size_bytes = 0
        last_used = 0
        if cask_path and os.path.exists(cask_path):
            size_bytes = get_dir_size(cask_path)
            last_used = get_last_used_time(cask_path)
        else:
            caskroom_bases = ["/opt/homebrew/Caskroom", "/usr/local/Caskroom"]
            caskroom_base = next((b for b in caskroom_bases if os.path.exists(b)), None)
            if caskroom_base:
                caskroom_path = os.path.join(caskroom_base, name)
                if os.path.exists(caskroom_path):
                    size_bytes = get_dir_size(caskroom_path)
                    last_used = get_last_used_time(caskroom_path)

        packages.append({
            "name": name,
            "version": version,
            "desc": desc,
            "type": "brew-cask",
            "manager": "brew",
            "size_bytes": size_bytes,
            "last_used": last_used
        })

    return packages


def scan_npm():
    """Scans global NPM packages, descriptions, computes local node_modules disk size, and usage timestamps."""
    if not shutil.which("npm"):
        return []

    stdout = run_cmd("npm list -g --depth=0 --json")
    if not stdout:
        return []

    try:
        data = json.loads(stdout)
    except Exception:
        return []

    deps = data.get("dependencies", {})
    if not deps:
        return []

    npm_root = run_cmd("npm root -g")
    packages = []

    for name, info in deps.items():
        version = info.get("version", "unknown")
        desc = "No description found"
        size_bytes = 0
        last_used = 0

        if npm_root:
            pkg_path = os.path.join(npm_root, name)
            if os.path.exists(pkg_path):
                size_bytes = get_dir_size(pkg_path)
                last_used = get_last_used_time(pkg_path)

                pkg_json_path = os.path.join(pkg_path, "package.json")
                if os.path.exists(pkg_json_path):
                    try:
                        with open(pkg_json_path, "r", encoding="utf-8") as f:
                            pkg_data = json.load(f)
                            desc = pkg_data.get("description", desc)
                    except Exception:
                        pass

        packages.append({
            "name": name,
            "version": version,
            "desc": desc,
            "type": "npm-global",
            "manager": "npm",
            "size_bytes": size_bytes,
            "last_used": last_used
        })

    return packages


def scan_uv():
    """Scans globally installed UV tools, parses METADATA, computes virtualenv sizes, and usage timestamps."""
    if not shutil.which("uv"):
        return []

    stdout = run_cmd("uv tool list --show-paths")
    if not stdout:
        return []

    packages = []
    pattern = re.compile(r"^([\w\-@\/]+)\s+v([\d\.]+)\s+\((.+)\)$")

    for line in stdout.splitlines():
        line = line.strip()
        match = pattern.match(line)
        if match:
            name, version, path = match.groups()
            desc = "No description found"
            size_bytes = 0
            last_used = 0

            if os.path.exists(path):
                size_bytes = get_dir_size(path)
                last_used = get_last_used_time(path)

            norm_name = name.lower().replace('-', '_')
            meta_pattern = os.path.join(path, "lib", "python*", "site-packages", f"{norm_name}-*.dist-info", "METADATA")
            matches = glob.glob(meta_pattern)

            if not matches:
                generic_pattern = os.path.join(path, "lib", "python*", "site-packages", "*.dist-info", "METADATA")
                matches = glob.glob(generic_pattern)

            if matches:
                target_meta = matches[0]
                for m in matches:
                    parent_dir = os.path.basename(os.path.dirname(m))
                    if parent_dir.lower().startswith(norm_name) or parent_dir.lower().startswith(name.lower()):
                        target_meta = m
                        break

                try:
                    with open(target_meta, "r", encoding="utf-8") as f:
                        for line_in in f:
                            if line_in.startswith("Summary: "):
                                desc = line_in[9:].strip()
                                break
                except Exception:
                    pass

            packages.append({
                "name": name,
                "version": version,
                "desc": desc,
                "type": "uv-tool",
                "manager": "uv",
                "size_bytes": size_bytes,
                "last_used": last_used
            })

    return packages


def parse_js_package_json(pkg_path, name, manager):
    """Helper to parse a package.json offline and return standard metadata dictionary."""
    pkg_json = os.path.join(pkg_path, "package.json")
    version = "unknown"
    desc = "No description found"

    if os.path.exists(pkg_json):
        try:
            with open(pkg_json, "r", encoding="utf-8") as f:
                data = json.load(f)
                version = data.get("version", version)
                desc = data.get("description", desc)
        except Exception:
            pass

    size_bytes = get_dir_size(pkg_path)
    last_used = get_last_used_time(pkg_path)

    return {
        "name": name,
        "version": version,
        "desc": desc,
        "type": f"{manager}-global",
        "manager": manager,
        "pkg_path": pkg_path,
        "size_bytes": size_bytes,
        "last_used": last_used
    }


def scan_cargo():
    """Scans Cargo (Rust) globally installed packages using ~/.cargo/.crates2.json, computing binary sizes and last used dates."""
    cargo_home = os.environ.get("CARGO_HOME", os.path.expanduser("~/.cargo"))
    bin_dir = os.path.join(cargo_home, "bin")
    crates_file = os.path.join(cargo_home, ".crates2.json")

    if not os.path.exists(bin_dir):
        return []

    packages = []

    if os.path.exists(crates_file):
        try:
            with open(crates_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            installs = data.get("installs", {})
            for key, details in installs.items():
                parts = key.split(" ")
                if len(parts) >= 2:
                    name = parts[0]
                    version = parts[1]
                else:
                    name = key
                    version = "unknown"

                bins = details.get("bins", [])
                size_bytes = 0
                last_used = 0

                for b in bins:
                    bin_path = os.path.join(bin_dir, b)
                    if os.path.exists(bin_path):
                        size_bytes += get_dir_size(bin_path)
                        last_used = max(last_used, get_last_used_time(bin_path))

                packages.append({
                    "name": name,
                    "version": version,
                    "desc": f"Installed binary: {', '.join(bins)}" if bins else "Rust binary",
                    "type": "cargo",
                    "manager": "cargo",
                    "size_bytes": size_bytes,
                    "last_used": last_used
                })
        except Exception:
            pass

    if not packages and os.path.isdir(bin_dir):
        try:
            for entry in os.listdir(bin_dir):
                filepath = os.path.join(bin_dir, entry)
                if os.path.isfile(filepath) and not os.path.islink(filepath):
                    size_bytes = os.path.getsize(filepath)
                    last_used = get_last_used_time(filepath)
                    packages.append({
                        "name": entry,
                        "version": "unknown",
                        "desc": "Standalone Cargo binary",
                        "type": "cargo",
                        "manager": "cargo",
                        "size_bytes": size_bytes,
                        "last_used": last_used
                    })
        except Exception:
            pass

    packages.sort(key=lambda x: x["name"].lower())
    return packages


def scan_go():
    """Scans globally installed Go binaries inside GOPATH/bin, parsing embedded module details using 'go version -m'."""
    gopath = os.environ.get("GOPATH", "")
    if not gopath:
        gopath = run_cmd("go env GOPATH")
    if not gopath:
        gopath = os.path.expanduser("~/go")

    bin_dir = os.path.join(gopath, "bin")
    if not os.path.isdir(bin_dir):
        return []

    packages = []
    has_go = shutil.which("go") is not None

    try:
        entries = os.listdir(bin_dir)
    except Exception:
        return []

    for entry in entries:
        filepath = os.path.join(bin_dir, entry)
        if os.path.isdir(filepath) or os.path.islink(filepath):
            continue

        size_bytes = os.path.getsize(filepath)
        last_used = get_last_used_time(filepath)

        version = "unknown"
        desc = "Go compiled binary"

        if has_go:
            stdout = run_cmd(f"go version -m '{filepath}'")
            if stdout:
                mod_match = re.search(r"^\s*mod\s+(\S+)\s+(\S+)", stdout, re.MULTILINE)
                path_match = re.search(r"^\s*path\s+(\S+)", stdout, re.MULTILINE)

                if mod_match:
                    pkg_path, ver = mod_match.groups()
                    desc = f"Module: {pkg_path}"
                    version = ver
                elif path_match:
                    pkg_path = path_match.group(1)
                    desc = f"Path: {pkg_path}"

        packages.append({
            "name": entry,
            "version": version,
            "desc": desc,
            "type": "go",
            "manager": "go",
            "filepath": filepath,
            "size_bytes": size_bytes,
            "last_used": last_used
        })

    packages.sort(key=lambda x: x["name"].lower())
    return packages


def scan_yarn():
    """Scans global Yarn packages inside Yarn's global node_modules directory, reading package.json details."""
    if not shutil.which("yarn"):
        return []

    global_dir = run_cmd("yarn global dir")
    if not global_dir:
        global_dir = os.path.expanduser("~/.config/yarn/global")

    node_modules = os.path.join(global_dir, "node_modules")
    if not os.path.isdir(node_modules):
        return []

    packages = []

    try:
        entries = os.listdir(node_modules)
    except Exception:
        return []

    for entry in entries:
        if entry.startswith(".") or entry == ".bin":
            continue

        pkg_path = os.path.join(node_modules, entry)
        if not os.path.isdir(pkg_path):
            continue

        if entry.startswith("@"):
            try:
                subentries = os.listdir(pkg_path)
                for subentry in subentries:
                    if subentry.startswith("."):
                        continue
                    sub_pkg_path = os.path.join(pkg_path, subentry)
                    if os.path.isdir(sub_pkg_path):
                        pkg_info = parse_js_package_json(sub_pkg_path, f"{entry}/{subentry}", "yarn")
                        if pkg_info:
                            packages.append(pkg_info)
            except Exception:
                pass
        else:
            pkg_info = parse_js_package_json(pkg_path, entry, "yarn")
            if pkg_info:
                packages.append(pkg_info)

    packages.sort(key=lambda x: x["name"].lower())
    return packages


def scan_pnpm():
    """Scans globally installed PNPM packages inside PNPM's global root node_modules."""
    if not shutil.which("pnpm"):
        return []

    global_dir = run_cmd("pnpm root -g")
    if not global_dir:
        global_dir = os.path.expanduser("~/.local/share/pnpm/global/5/node_modules")

    if not os.path.isdir(global_dir):
        return []

    packages = []

    try:
        entries = os.listdir(global_dir)
    except Exception:
        return []

    for entry in entries:
        if entry.startswith(".") or entry == ".bin":
            continue

        pkg_path = os.path.join(global_dir, entry)
        if not os.path.isdir(pkg_path):
            continue

        if entry.startswith("@"):
            try:
                subentries = os.listdir(pkg_path)
                for subentry in subentries:
                    if subentry.startswith("."):
                        continue
                    sub_pkg_path = os.path.join(pkg_path, subentry)
                    if os.path.isdir(sub_pkg_path):
                        pkg_info = parse_js_package_json(sub_pkg_path, f"{entry}/{subentry}", "pnpm")
                        if pkg_info:
                            packages.append(pkg_info)
            except Exception:
                pass
        else:
            pkg_info = parse_js_package_json(pkg_path, entry, "pnpm")
            if pkg_info:
                packages.append(pkg_info)

    packages.sort(key=lambda x: x["name"].lower())
    return packages


def scan_bun():
    """Scans Bun global packages inside ~/.bun/install/global/node_modules, reading package.json details."""
    if not shutil.which("bun"):
        return []

    bun_global = os.path.expanduser("~/.bun/install/global")
    node_modules = os.path.join(bun_global, "node_modules")

    if not os.path.isdir(node_modules):
        return []

    packages = []

    try:
        entries = os.listdir(node_modules)
    except Exception:
        return []

    for entry in entries:
        if entry.startswith(".") or entry == ".bin":
            continue

        pkg_path = os.path.join(node_modules, entry)
        if not os.path.isdir(pkg_path):
            continue

        if entry.startswith("@"):
            try:
                subentries = os.listdir(pkg_path)
                for subentry in subentries:
                    if subentry.startswith("."):
                        continue
                    sub_pkg_path = os.path.join(pkg_path, subentry)
                    if os.path.isdir(sub_pkg_path):
                        pkg_info = parse_js_package_json(sub_pkg_path, f"{entry}/{subentry}", "bun")
                        if pkg_info:
                            packages.append(pkg_info)
            except Exception:
                pass
        else:
            pkg_info = parse_js_package_json(pkg_path, entry, "bun")
            if pkg_info:
                packages.append(pkg_info)

    packages.sort(key=lambda x: x["name"].lower())
    return packages


def scan_custom_binaries():
    """Scans `/usr/local/bin` and `~/.local/bin` to find standalone binaries, active symlinks, and broken/orphaned symlinks."""
    directories = ["/usr/local/bin", os.path.expanduser("~/.local/bin")]
    packages = []

    try:
        current_script = os.path.realpath(__file__)
    except Exception:
        current_script = ""

    for directory in directories:
        if not os.path.isdir(directory):
            continue

        try:
            entries = os.listdir(directory)
        except Exception:
            continue

        for entry in entries:
            filepath = os.path.join(directory, entry)
            if os.path.isdir(filepath) and not os.path.islink(filepath):
                continue

            real_path = ""
            try:
                real_path = os.path.realpath(filepath)
            except Exception:
                pass

            if current_script and real_path == os.path.realpath(current_script):
                continue

            is_link = os.path.islink(filepath)
            target = ""
            is_broken = False
            desc = ""
            type_ = ""
            size_bytes = 0
            last_used = 0

            try:
                last_used = get_last_used_time(filepath)
            except Exception:
                pass

            if is_link:
                try:
                    target = os.readlink(filepath)
                except Exception:
                    target = "Unknown"

                if target != "Unknown":
                    abs_target = target
                    if not os.path.isabs(target):
                        abs_target = os.path.normpath(os.path.join(directory, target))

                    if os.path.exists(abs_target):
                        is_broken = False
                        desc = f"Symlink -> {target}"
                        type_ = "custom-bin-symlink"
                        try:
                            size_bytes = get_dir_size(abs_target)
                        except Exception:
                            pass
                    else:
                        is_broken = True
                        desc = f"[bold red]Broken symlink![/bold red] Points to: {target}"
                        type_ = "custom-bin-broken"
                else:
                    is_broken = True
                    desc = "[bold red]Broken symlink![/bold red]"
                    type_ = "custom-bin-broken"
            else:
                is_broken = False
                type_ = "custom-bin-standalone"
                try:
                    size_bytes = os.path.getsize(filepath)
                except Exception:
                    pass
                desc = "Standalone binary"

            packages.append({
                "name": entry,
                "version": directory.replace(os.path.expanduser("~"), "~"),
                "desc": desc,
                "type": type_,
                "manager": "bin",
                "filepath": filepath,
                "target": target if is_link else "",
                "is_broken": is_broken,
                "size_bytes": size_bytes,
                "last_used": last_used
            })

    packages.sort(key=lambda x: x["name"].lower())
    return packages


def scan_all_packages():
    """Runs all scans in parallel using ThreadPoolExecutor for extreme performance."""
    with console.status("[bold cyan]Scanning installed packages, sizes, and custom bin paths...[/bold cyan]", spinner="dots"):
        with ThreadPoolExecutor() as executor:
            f_brew = executor.submit(scan_brew)
            f_npm = executor.submit(scan_npm)
            f_uv = executor.submit(scan_uv)
            f_bin = executor.submit(scan_custom_binaries)
            f_cargo = executor.submit(scan_cargo)
            f_go = executor.submit(scan_go)
            f_yarn = executor.submit(scan_yarn)
            f_pnpm = executor.submit(scan_pnpm)
            f_bun = executor.submit(scan_bun)

            brew_pkgs = f_brew.result()
            npm_pkgs = f_npm.result()
            uv_pkgs = f_uv.result()
            bin_pkgs = f_bin.result()
            cargo_pkgs = f_cargo.result()
            go_pkgs = f_go.result()
            yarn_pkgs = f_yarn.result()
            pnpm_pkgs = f_pnpm.result()
            bun_pkgs = f_bun.result()

    return brew_pkgs, npm_pkgs, uv_pkgs, bin_pkgs, cargo_pkgs, go_pkgs, yarn_pkgs, pnpm_pkgs, bun_pkgs



def format_pkg_choice(pkg, max_name_len=25, max_version_len=10, checked=False):
    """Formats a package info dictionary into a beautifully aligned Choice object for checkboxes."""
    manager_tag = f"[{pkg['manager'].upper()}]"
    name = pkg['name']
    version = pkg['version']
    desc = pkg['desc']
    size_str = f"[{format_size(pkg.get('size_bytes', 0)):>9}]"
    used_str = f"[Used: {format_last_used(pkg.get('last_used', 0)):>8}]"

    if len(name) > max_name_len:
        name_part = name[:max_name_len-3] + "..."
    else:
        name_part = f"{name:<{max_name_len}}"

    version_str = f"({version})"
    if len(version_str) > max_version_len + 2:
        version_part = version_str[:max_version_len-1] + "..."
        version_part = f"{version_part:<{max_version_len+2}}"
    else:
        version_part = f"{version_str:<{max_version_len+2}}"

    try:
        term_width = os.get_terminal_size().columns
    except Exception:
        term_width = 100

    prefix_len = 4 + max_name_len + (max_version_len + 2) + 12 + 16 + 8 + 3
    avail_desc_len = max(20, term_width - prefix_len - 5)

    if len(desc) > avail_desc_len:
        desc_part = desc[:avail_desc_len-3] + "..."
    else:
        desc_part = desc

    title = f"{name_part} {version_part} {size_str} {used_str} {manager_tag:<8} — {desc_part}"
    return Choice(title=title, value=pkg, checked=checked)


def print_dashboard(brew_pkgs, npm_pkgs, uv_pkgs, bin_pkgs, cargo_pkgs, go_pkgs, yarn_pkgs, pnpm_pkgs, bun_pkgs):
    """Renders a beautiful rich summary dashboard of the scanned package environments."""
    console.clear()
    console.print(Panel(
        "[bold violet]🚀 Package Cleaner CLI[/bold violet]\n"
        "[dim]Sleek, interactive terminal assistant to clean up unused global dependencies.[/dim]",
        border_style="cyan"
    ))

    global SESSION_SAVED_BYTES
    if SESSION_SAVED_BYTES > 0:
        console.print(Panel(
            f"[bold green]🔥 Storage Cleaned Up This Session: {format_size(SESSION_SAVED_BYTES)}[/bold green]\n"
            f"[dim]Thank you for keeping your system slim and fast! ⚡[/dim]",
            border_style="green"
        ))
        console.print()

    table = Table(show_header=True, header_style="bold magenta", border_style="dim")
    table.add_column("Package Manager / Path", style="cyan")
    table.add_column("Environment Type", style="green")
    table.add_column("Status", style="bold white")
    table.add_column("Package Count", justify="right", style="yellow")
    table.add_column("Disk Space Usage", justify="right", style="orange3")

    brew_status = "[green]Available[/green]" if shutil.which("brew") else "[red]Not Installed[/red]"
    npm_status = "[green]Available[/green]" if shutil.which("npm") else "[red]Not Installed[/red]"
    uv_status = "[green]Available[/green]" if shutil.which("uv") else "[red]Not Installed[/red]"
    cargo_status = "[green]Available[/green]" if shutil.which("cargo") else "[red]Not Installed[/red]"
    go_status = "[green]Available[/green]" if shutil.which("go") else "[red]Not Installed[/red]"
    yarn_status = "[green]Available[/green]" if shutil.which("yarn") else "[red]Not Installed[/red]"
    pnpm_status = "[green]Available[/green]" if shutil.which("pnpm") else "[red]Not Installed[/red]"
    bun_status = "[green]Available[/green]" if shutil.which("bun") else "[red]Not Installed[/red]"
    bin_status = "[green]Active[/green]"

    brew_formulae = [p for p in brew_pkgs if p["type"] == "brew-formula"]
    brew_casks = [p for p in brew_pkgs if p["type"] == "brew-cask"]

    brew_formulae_size = sum(p.get("size_bytes", 0) for p in brew_formulae)
    brew_casks_size = sum(p.get("size_bytes", 0) for p in brew_casks)
    npm_size = sum(p.get("size_bytes", 0) for p in npm_pkgs)
    yarn_size = sum(p.get("size_bytes", 0) for p in yarn_pkgs)
    pnpm_size = sum(p.get("size_bytes", 0) for p in pnpm_pkgs)
    bun_size = sum(p.get("size_bytes", 0) for p in bun_pkgs)
    uv_size = sum(p.get("size_bytes", 0) for p in uv_pkgs)
    cargo_size = sum(p.get("size_bytes", 0) for p in cargo_pkgs)
    go_size = sum(p.get("size_bytes", 0) for p in go_pkgs)
    bin_size = sum(p.get("size_bytes", 0) for p in bin_pkgs)

    table.add_row("Homebrew (Formulae)", "System Packages", brew_status, str(len(brew_formulae)), format_size(brew_formulae_size))
    table.add_row("Homebrew (Casks)", "GUI Applications", brew_status, str(len(brew_casks)), format_size(brew_casks_size))
    table.add_row("NPM (Global)", "Node.js Executables", npm_status, str(len(npm_pkgs)), format_size(npm_size))
    table.add_row("Yarn (Global)", "Node.js Executables", yarn_status, str(len(yarn_pkgs)), format_size(yarn_size))
    table.add_row("PNPM (Global)", "Node.js Executables", pnpm_status, str(len(pnpm_pkgs)), format_size(pnpm_size))
    table.add_row("Bun (Global)", "Node.js Executables", bun_status, str(len(bun_pkgs)), format_size(bun_size))
    table.add_row("UV (Global)", "Python Tools", uv_status, str(len(uv_pkgs)), format_size(uv_size))
    table.add_row("Rust (Cargo)", "Rust Binaries", cargo_status, str(len(cargo_pkgs)), format_size(cargo_size))
    table.add_row("Go (Global)", "Go Compiled Binaries", go_status, str(len(go_pkgs)), format_size(go_size))
    table.add_row("Custom Binaries", "Local & System Commands", bin_status, str(len(bin_pkgs)), format_size(bin_size))

    total_count = (len(brew_pkgs) + len(npm_pkgs) + len(yarn_pkgs) + len(pnpm_pkgs) + len(bun_pkgs) +
                   len(uv_pkgs) + len(cargo_pkgs) + len(go_pkgs) + len(bin_pkgs))
    total_size = (brew_formulae_size + brew_casks_size + npm_size + yarn_size + pnpm_size + bun_size +
                  uv_size + cargo_size + go_size + bin_size)
    table.add_row("Total Packages Listed", "", "", str(total_count), format_size(total_size), style="bold white")

    console.print(table)
    console.print()


def uninstall_packages(selected_packages):
    """Sequentially uninstalls each selected package with clean status logs, checks, and disk space tracking."""
    global SESSION_SAVED_BYTES

    console.print("\n[bold orange3]⚠️  Packages selected for uninstallation:[/bold orange3]")
    for pkg in selected_packages:
        size_str = f" ({format_size(pkg.get('size_bytes', 0))})" if pkg.get('size_bytes', 0) > 0 else ""
        used_str = f" [last used: {format_last_used(pkg.get('last_used', 0))}]"
        console.print(f" • [red]{pkg['name']}[/red] [dim]{size_str}{used_str} [{pkg['manager'].upper()}][/dim]")
    console.print()

    confirm = questionary.confirm(
        "Are you absolutely sure you want to permanently uninstall these packages?",
        default=False,
        style=custom_style
    ).ask()

    if not confirm:
        console.print("[yellow]Uninstallation cancelled.[/yellow]")
        return False

    console.print()
    run_saved_bytes = 0

    for pkg in selected_packages:
        name = pkg['name']
        manager = pkg['manager']
        type_ = pkg['type']
        size_bytes = pkg.get('size_bytes', 0)

        if manager in ("bin", "go"):
            filepath = pkg.get("filepath", "")
            is_link = pkg.get("type") in ("custom-bin-symlink", "custom-bin-broken")
            target = pkg.get("target", "")

            use_sudo = not os.access(filepath, os.W_OK)
            if use_sudo:
                console.print(f"[yellow]⚠️  Requires administrative privileges to remove {filepath}. Running with sudo...[/yellow]")
                del_cmd = f"sudo rm '{filepath}'"
            else:
                del_cmd = f"rm '{filepath}'"

            status_msg = f"[bold red]Removing binary {name}...[/bold red]"
            try:
                with console.status(status_msg, spinner="dots"):
                    res = subprocess.run(del_cmd, shell=True, capture_output=True, text=True)

                if res.returncode == 0:
                    size_saved_str = f" Saved [bold]{format_size(size_bytes)}[/bold]." if size_bytes > 0 else ""
                    console.print(f"[green]✔[/green] Removed binary command [bold]{name}[/bold] successfully.{size_saved_str}")
                    run_saved_bytes += size_bytes
                    SESSION_SAVED_BYTES += size_bytes

                    if manager == "bin" and is_link and target and pkg.get("type") == "custom-bin-symlink":
                        dir_name = os.path.dirname(filepath)
                        abs_target = target
                        if not os.path.isabs(target):
                            abs_target = os.path.normpath(os.path.join(dir_name, target))

                        if os.path.exists(abs_target):
                            console.print(f"\n[bold orange3]Found target package/app linked by symlink:[/bold orange3]")
                            console.print(f" • [dim]{abs_target}[/dim]")

                            flush_input()
                            delete_target = questionary.confirm(
                                f"Do you also want to permanently delete the linked target file/directory?",
                                default=False,
                                style=custom_style
                            ).ask()

                            if delete_target:
                                status_target_msg = f"[bold red]Deleting target {abs_target}...[/bold red]"
                                with console.status(status_target_msg, spinner="dots"):
                                    target_sudo = not os.access(os.path.dirname(abs_target) if os.path.isdir(abs_target) else abs_target, os.W_OK)

                                    if os.path.isdir(abs_target):
                                        rm_target_cmd = f"sudo rm -rf '{abs_target}'" if target_sudo else f"rm -rf '{abs_target}'"
                                    else:
                                        rm_target_cmd = f"sudo rm '{abs_target}'" if target_sudo else f"rm '{abs_target}'"

                                    res_target = subprocess.run(rm_target_cmd, shell=True, capture_output=True, text=True)

                                if res_target.returncode == 0:
                                    target_size = pkg.get("size_bytes", 0)
                                    console.print(f"[green]✔[/green] Deleted target [bold]{abs_target}[/bold] successfully.")
                                    run_saved_bytes += target_size
                                    SESSION_SAVED_BYTES += target_size
                                else:
                                    err_msg = res_target.stderr.strip() or f"Exit code {res_target.returncode}"
                                    console.print(f"[red]✘[/red] Failed to delete target. Error: [dim]{err_msg}[/dim]")
                else:
                    err_msg = res.stderr.strip() or f"Exit code {res.returncode}"
                    console.print(f"[red]✘[/red] Failed to remove [bold]{name}[/bold]. Error: [dim]{err_msg}[/dim]")
            except Exception as e:
                console.print(f"[red]✘[/red] Failed to execute removal for [bold]{name}[/bold]. Error: [dim]{e}[/dim]")
        else:
            status_msg = f"[bold red]Uninstalling {name} ({manager.upper()})...[/bold red]"
            with console.status(status_msg, spinner="dots"):
                if type_ == "brew-formula":
                    cmd = f"brew uninstall {name}"
                elif type_ == "brew-cask":
                    cmd = f"brew uninstall --cask {name}"
                elif type_ == "npm-global":
                    cmd = f"npm uninstall -g {name}"
                elif type_ == "uv-tool":
                    cmd = f"uv tool uninstall {name}"
                elif type_ == "cargo":
                    cmd = f"cargo uninstall {name}"
                elif type_ == "yarn-global":
                    cmd = f"yarn global remove {name}"
                elif type_ == "pnpm-global":
                    cmd = f"pnpm uninstall -g {name}"
                elif type_ == "bun-global":
                    cmd = f"bun remove -g {name}"
                else:
                    console.print(f"[red]✘[/red] Unknown package type: {type_}")
                    continue

                try:
                    res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
                    if res.returncode == 0:
                        size_saved_str = f" Saved [bold]{format_size(size_bytes)}[/bold]." if size_bytes > 0 else ""
                        console.print(f"[green]✔[/green] Uninstalled [bold]{name}[/bold] successfully.{size_saved_str}")
                        run_saved_bytes += size_bytes
                        SESSION_SAVED_BYTES += size_bytes
                    else:
                        err_msg = res.stderr.strip() or f"Exit code {res.returncode}"
                        console.print(f"[red]✘[/red] Failed to uninstall [bold]{name}[/bold]. Error: [dim]{err_msg}[/dim]")
                except Exception as e:
                    console.print(f"[red]✘[/red] Failed to execute uninstall command for [bold]{name}[/bold]. Error: [dim]{e}[/dim]")

    saved_run_str = f" Saved [bold]{format_size(run_saved_bytes)}[/bold] this run." if run_saved_bytes > 0 else ""
    console.print(f"\n[bold green]Package cleanup operations finished!{saved_run_str}[/bold green]")
    return True


def run_cli_loop():
    """Main CLI runtime loop."""
    from questionary.prompts.common import InquirerControl

    (brew_pkgs, npm_pkgs, uv_pkgs, bin_pkgs, cargo_pkgs,
     go_pkgs, yarn_pkgs, pnpm_pkgs, bun_pkgs) = scan_all_packages()

    step = 1
    prev_selected_categories = None
    prev_checked_packages = []
    sort_choice = "name"
    grouped_packages = {}

    while True:
        if step == 1:
            print_dashboard(brew_pkgs, npm_pkgs, uv_pkgs, bin_pkgs, cargo_pkgs, go_pkgs, yarn_pkgs, pnpm_pkgs, bun_pkgs)

            if prev_selected_categories is None:
                choices = [
                    Choice(f"🍺 Homebrew Packages ({len(brew_pkgs)})", "brew", checked=len(brew_pkgs) > 0),
                    Choice(f"📦 NPM Global Packages ({len(npm_pkgs)})", "npm", checked=len(npm_pkgs) > 0),
                    Choice(f"🐍 UV Global Tools ({len(uv_pkgs)})", "uv", checked=len(uv_pkgs) > 0),
                    Choice(f"🦀 Rust Cargo Packages ({len(cargo_pkgs)})", "cargo", checked=len(cargo_pkgs) > 0),
                    Choice(f"🐹 Go Global Binaries ({len(go_pkgs)})", "go", checked=len(go_pkgs) > 0),
                    Choice(f"🐱 Yarn Global Packages ({len(yarn_pkgs)})", "yarn", checked=len(yarn_pkgs) > 0),
                    Choice(f"🍍 PNPM Global Packages ({len(pnpm_pkgs)})", "pnpm", checked=len(pnpm_pkgs) > 0),
                    Choice(f"🍞 Bun Global Packages ({len(bun_pkgs)})", "bun", checked=len(bun_pkgs) > 0),
                    Choice(f"📁 Custom Binaries ({len(bin_pkgs)})", "bin", checked=len(bin_pkgs) > 0),
                ]
            else:
                choices = [
                    Choice(f"🍺 Homebrew Packages ({len(brew_pkgs)})", "brew", checked="brew" in prev_selected_categories),
                    Choice(f"📦 NPM Global Packages ({len(npm_pkgs)})", "npm", checked="npm" in prev_selected_categories),
                    Choice(f"🐍 UV Global Tools ({len(uv_pkgs)})", "uv", checked="uv" in prev_selected_categories),
                    Choice(f"🦀 Rust Cargo Packages ({len(cargo_pkgs)})", "cargo", checked="cargo" in prev_selected_categories),
                    Choice(f"🐹 Go Global Binaries ({len(go_pkgs)})", "go", checked="go" in prev_selected_categories),
                    Choice(f"🐱 Yarn Global Packages ({len(yarn_pkgs)})", "yarn", checked="yarn" in prev_selected_categories),
                    Choice(f"🍍 PNPM Global Packages ({len(pnpm_pkgs)})", "pnpm", checked="pnpm" in prev_selected_categories),
                    Choice(f"🍞 Bun Global Packages ({len(bun_pkgs)})", "bun", checked="bun" in prev_selected_categories),
                    Choice(f"📁 Custom Binaries ({len(bin_pkgs)})", "bin", checked="bin" in prev_selected_categories),
                ]

            flush_input()
            q = questionary.checkbox(
                "Select review categories:",
                choices=choices,
                instruction="(Space to toggle, 'a' to toggle all, Escape to exit)",
                style=custom_style
            )

            if q.application.key_bindings:
                @q.application.key_bindings.add("escape", eager=True)
                def _(event):
                    event.app.exit(result="back")

            selected_categories = q.ask()

            if selected_categories is None or selected_categories == "back":
                confirm_exit = questionary.confirm(
                    "Are you sure you want to exit the application?",
                    default=True,
                    style=custom_style
                ).ask()
                if confirm_exit:
                    console.print("[bold violet]Goodbye! Keep your computer clean! ✨[/bold violet]")
                    sys.exit(0)
                continue

            if not selected_categories:
                confirm_exit = questionary.confirm(
                    "No categories selected. Would you like to exit the application?",
                    default=True,
                    style=custom_style
                ).ask()
                if confirm_exit:
                    console.print("[bold violet]Goodbye! Keep your computer clean! ✨[/bold violet]")
                    sys.exit(0)
                continue

            grouped_packages = {}
            total_selected_count = 0

            category_map = {
                "brew": (brew_pkgs, "Homebrew Packages", "🍺"),
                "npm": (npm_pkgs, "NPM Global Packages", "📦"),
                "uv": (uv_pkgs, "UV Global Tools", "🐍"),
                "cargo": (cargo_pkgs, "Rust Cargo Packages", "🦀"),
                "go": (go_pkgs, "Go Global Binaries", "🐹"),
                "yarn": (yarn_pkgs, "Yarn Global Packages", "🐱"),
                "pnpm": (pnpm_pkgs, "PNPM Global Packages", "🍍"),
                "bun": (bun_pkgs, "Bun Global Packages", "🍞"),
                "bin": (bin_pkgs, "Custom Binaries", "📁")
            }

            for cat in selected_categories:
                pkgs, cat_name, icon = category_map[cat]
                if pkgs:
                    grouped_packages[cat] = {
                        "pkgs": list(pkgs),
                        "name": cat_name,
                        "icon": icon
                    }
                    total_selected_count += len(pkgs)

            if total_selected_count == 0:
                console.print("\n[yellow]No packages found in the selected categories.[/yellow]")
                flush_input()
                questionary.press_any_key_to_continue().ask()
                continue

            prev_selected_categories = selected_categories
            step = 2

        elif step == 2:
            flush_input()
            q = questionary.select(
                "How would you like to sort the packages?",
                choices=[
                    Choice("🔤 Name (A-Z alphabetical)", "name"),
                    Choice("💾 File Size (Largest first)", "size"),
                    Choice("📅 Last Used Date (Oldest / Unused first)", "used_oldest"),
                    Choice("📅 Last Used Date (Most recently used first)", "used_newest")
                ],
                default=sort_choice,
                instruction="(Arrow keys to move, Escape to go back)",
                style=custom_style
            )

            if q.application.key_bindings:
                @q.application.key_bindings.add("escape", eager=True)
                def _(event):
                    event.app.exit(result="back")

            res_sort = q.ask()

            if res_sort is None:
                console.print("[bold violet]Goodbye! Keep your computer clean! ✨[/bold violet]")
                sys.exit(0)

            if res_sort == "back":
                step = 1
                continue

            sort_choice = res_sort

            for cat, group in grouped_packages.items():
                pkgs = group["pkgs"]
                if sort_choice == "name":
                    pkgs.sort(key=lambda p: p["name"].lower())
                elif sort_choice == "size":
                    pkgs.sort(key=lambda p: p.get("size_bytes", 0), reverse=True)
                elif sort_choice == "used_oldest":
                    pkgs.sort(key=lambda p: p.get("last_used", 0))
                elif sort_choice == "used_newest":
                    pkgs.sort(key=lambda p: p.get("last_used", 0), reverse=True)

            step = 3

        elif step == 3:
            all_filtered_pkgs = []
            for cat, group in grouped_packages.items():
                all_filtered_pkgs.extend(group["pkgs"])

            max_name = min(35, max(len(p['name']) for p in all_filtered_pkgs))
            max_ver = min(20, max(len(p['version']) for p in all_filtered_pkgs))

            chk_choices = []
            for cat, group in grouped_packages.items():
                header_text = f"─── {group['icon']} {group['name'].upper()} ({len(group['pkgs'])}) ───"
                chk_choices.append(Separator(header_text))
                for pkg in group["pkgs"]:
                    is_checked = False
                    if prev_checked_packages:
                        for prev_pkg in prev_checked_packages:
                            if (prev_pkg.get("manager") == pkg.get("manager") and
                                    prev_pkg.get("name") == pkg.get("name")):
                                is_checked = True
                                break
                    chk_choices.append(format_pkg_choice(pkg, max_name, max_ver, checked=is_checked))

            flush_input()
            q = questionary.checkbox(
                "Select packages you want to UNINSTALL:",
                choices=chk_choices,
                instruction="(Space to select, 'a' to toggle all, Escape to go back)",
                style=custom_style
            )

            if q.application.key_bindings:
                @q.application.key_bindings.add("escape", eager=True)
                def _(event):
                    ic = None
                    for window in q.application.layout.find_all_windows():
                        if isinstance(window.content, InquirerControl):
                            ic = window.content
                            break

                    if ic and len(ic.get_selected_values()) > 0:
                        selected_vals = [c.value for c in ic.get_selected_values()]
                        event.app.exit(result=("back_confirm", selected_vals))
                    else:
                        event.app.exit(result="back")

            selected = q.ask()

            if selected is None:
                console.print("[bold violet]Goodbye! Keep your computer clean! ✨[/bold violet]")
                sys.exit(0)

            if selected == "back":
                prev_checked_packages = []
                step = 2
                continue

            if isinstance(selected, tuple) and selected[0] == "back_confirm":
                pending_pkgs = selected[1]
                confirm_back = questionary.confirm(
                    "You have selected packages to uninstall. Are you sure you want to go back and discard these selections?",
                    default=False,
                    style=custom_style
                ).ask()

                if confirm_back:
                    prev_checked_packages = []
                    step = 2
                else:
                    prev_checked_packages = pending_pkgs
                    step = 3
                continue

            if selected:
                uninstalled_any = uninstall_packages(selected)
                prev_checked_packages = []
                if uninstalled_any:
                    flush_input()
                    questionary.press_any_key_to_continue("Press Enter to return to the main menu...").ask()
                    (brew_pkgs, npm_pkgs, uv_pkgs, bin_pkgs, cargo_pkgs,
                     go_pkgs, yarn_pkgs, pnpm_pkgs, bun_pkgs) = scan_all_packages()
                    step = 1
                else:
                    flush_input()
                    questionary.press_any_key_to_continue().ask()
                    step = 3
            else:
                console.print("\n[yellow]No packages selected for uninstallation.[/yellow]")
                flush_input()
                questionary.press_any_key_to_continue().ask()
                prev_checked_packages = []
                step = 1


def main():
    try:
        run_cli_loop()
    except KeyboardInterrupt:
        console.print("\n\n[bold violet]Exiting... Keep your computer clean! ✨[/bold violet]")
        sys.exit(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
