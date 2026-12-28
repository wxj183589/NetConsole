"""Generate the Windows PE version-resource source used by PyInstaller."""

from __future__ import annotations

import re


APP_AUTHOR = "梦游"


def render_version_info(version: str) -> str:
    numbers = _version_numbers(version)
    number_text = ", ".join(str(item) for item in numbers)
    dotted = ".".join(str(item) for item in numbers)
    return f'''# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({number_text}),
    prodvers=({number_text}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', '{APP_AUTHOR}'),
          StringStruct('FileDescription', 'NetConsole Windows Desktop Network Device Management Tool'),
          StringStruct('FileVersion', '{dotted}'),
          StringStruct('InternalName', 'NetConsole'),
          StringStruct('OriginalFilename', 'NetConsole.exe'),
          StringStruct('ProductName', 'NetConsole'),
          StringStruct('ProductVersion', '{dotted}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
'''


def _version_numbers(version: str) -> tuple[int, int, int, int]:
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise ValueError(f"invalid version: {version}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), 0
