"""Generate the Windows PE version-resource source used by PyInstaller."""

from __future__ import annotations

import re


APP_AUTHOR = "梦游"


def render_version_info(version: str) -> str:
    numbers = _version_numbers(version)
    dotted = ".".join(str(item) for item in numbers)
    return _render_version_info(
        numbers,
        file_version=dotted,
        product_version=dotted,
        description="NetConsole Windows Desktop Network Device Management Tool",
        internal_name="NetConsole",
        original_filename="NetConsole.exe",
        product_name="NetConsole",
    )


def render_v2_backend_version_info(version: str, build_number: int) -> str:
    base, separator, _ = version.partition("-")
    numbers = (*_version_numbers(f"v{base}")[:3], build_number)
    if any(number < 0 or number > 65535 for number in numbers):
        raise ValueError("Windows PE version numbers must be within 0..65535")
    return _render_version_info(
        numbers,
        file_version=f"{version}.{build_number}",
        product_version=version,
        description="NetConsole V2 Backend",
        internal_name="NetConsoleV2Backend",
        original_filename="NetConsoleBackend.exe",
        product_name="NetConsole V2",
        flags=0x02 if separator else 0,
    )


def _render_version_info(
    numbers: tuple[int, ...],
    *,
    file_version: str,
    product_version: str,
    description: str,
    internal_name: str,
    original_filename: str,
    product_name: str,
    flags: int = 0,
) -> str:
    number_text = ", ".join(str(item) for item in numbers)
    return f'''# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({number_text}),
    prodvers=({number_text}),
    mask=0x3f,
    flags={flags:#x},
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
          StringStruct('FileDescription', '{description}'),
          StringStruct('FileVersion', '{file_version}'),
          StringStruct('InternalName', '{internal_name}'),
          StringStruct('OriginalFilename', '{original_filename}'),
          StringStruct('ProductName', '{product_name}'),
          StringStruct('ProductVersion', '{product_version}')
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
