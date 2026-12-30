"""将锁定的 mDNS 依赖和随附许可证汇入二进制发行包。"""

import json
import subprocess
from pathlib import Path


def main():
    metadata = subprocess.check_output(
        ["cargo", "metadata", "--locked", "--format-version", "1"]
    )
    for package in json.loads(metadata)["packages"]:
        if not package["source"]:
            continue
        directory = Path(package["manifest_path"]).parent
        print(f"\n{package['name']} {package['version']} ({package['license']})")
        print(package["repository"] or package["source"])
        for file in sorted(directory.iterdir()):
            if file.is_file() and file.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                print(file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
