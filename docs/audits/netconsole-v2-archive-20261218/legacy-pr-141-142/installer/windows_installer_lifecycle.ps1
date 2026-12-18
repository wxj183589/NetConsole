[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Leaf })]
    [string]$InstallerPath,

    [Parameter(Mandatory = $true)]
    [string]$TestRoot,

    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Leaf })]
    [string]$UpgradeInstallerPath,

    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Leaf })]
    [string]$RepairInstallerPath,

    [switch]$Execute,

    [switch]$Cleanup
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-FullPath {
    param([Parameter(Mandatory = $true)][string]$Path)

    return [System.IO.Path]::GetFullPath((Resolve-Path -LiteralPath $Path).Path)
}

function Assert-IsolatedRoot {
    param([Parameter(Mandatory = $true)][string]$Root)

    $fullRoot = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
    $protected = @(
        'D:\NetConsoleData',
        'D:\NetConsoleData-dev'
    ) | ForEach-Object { [System.IO.Path]::GetFullPath($_).TrimEnd('\') }
    if ($protected -contains $fullRoot) {
        throw "TestRoot 不得使用 Production 或长期开发数据根：$fullRoot"
    }

    $registryPath = 'HKLM:\Software\NetConsole'
    $registryDataRoot = (Get-ItemProperty -LiteralPath $registryPath -Name DataRoot -ErrorAction SilentlyContinue).DataRoot
    if ($registryDataRoot) {
        $normalizedRegistryRoot = [System.IO.Path]::GetFullPath([string]$registryDataRoot).TrimEnd('\')
        if ($normalizedRegistryRoot -eq $fullRoot) {
            throw "TestRoot 与当前 HKLM DataRoot 指针相同，拒绝执行：$fullRoot"
        }
    }
}

function Add-Result {
    param(
        [Parameter(Mandatory = $true)][System.Collections.Generic.List[object]]$Results,
        [Parameter(Mandatory = $true)][string]$Phase,
        [Parameter(Mandatory = $true)][string]$Status,
        [Parameter(Mandatory = $true)][string]$Detail
    )

    $Results.Add([pscustomobject]@{
            phase = $Phase
            status = $Status
            detail = $Detail
        })
}

function Invoke-Installer {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$ProgramRoot,
        [Parameter(Mandatory = $true)][string]$DataRoot
    )

    $arguments = @('/S', "/D=$ProgramRoot")
    $environment = @{ NETCONSOLE_DATA_ROOT = $DataRoot }
    $process = Start-Process -FilePath $Path -ArgumentList $arguments -Environment $environment -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        throw "安装器退出码不为 0：$($process.ExitCode)"
    }
}

function Read-RegistryDataRoot {
    $value = (Get-ItemProperty -LiteralPath 'HKLM:\Software\NetConsole' -Name DataRoot -ErrorAction SilentlyContinue).DataRoot
    if ($null -eq $value) {
        return ''
    }
    return [string]$value
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw '本验收脚本只能在 Windows 上执行。'
}

$installer = Resolve-FullPath $InstallerPath
$testRootFull = [System.IO.Path]::GetFullPath($TestRoot).TrimEnd('\')
Assert-IsolatedRoot $testRootFull

$programRoot = Join-Path $testRootFull 'program'
$dataRoot = Join-Path $testRootFull 'data'
$reportPath = Join-Path $testRootFull 'installer-lifecycle-report.json'
$sentinelPath = Join-Path $dataRoot 'acceptance-sentinel.txt'
$results = [System.Collections.Generic.List[object]]::new()

if (-not $Execute) {
    Add-Result $results 'preflight' 'PASS' '默认只读模式；未创建目录、未运行安装器、未写入注册表。'
    Add-Result $results 'first-install' 'NOT RUN' "执行命令：pwsh -File `"$PSCommandPath`" -InstallerPath `"$installer`" -TestRoot `"$testRootFull`" -Execute"
    Add-Result $results 'upgrade' ($(if ($UpgradeInstallerPath) { 'READY' } else { 'NOT RUN' })) '需要独立升级安装包参数。'
    Add-Result $results 'repair' ($(if ($RepairInstallerPath) { 'READY' } else { 'NOT RUN' })) '需要独立 Repair 安装包或在 VM 中手工执行 Repair。'
    Add-Result $results 'uninstall' 'READY' '脚本会优先执行静默普通卸载并核对业务数据保留；清洁卸载需人工确认。'
    Add-Result $results 'reinstall' 'READY' '脚本会在普通卸载核对后重新安装并检查 sentinel。'
    $results | ConvertTo-Json -Depth 5 | Write-Output
    Write-Output "PLAN_ONLY report=$reportPath (execute mode will write the report)"
    exit 0
}

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw '执行生命周期验收需要管理员权限；请在独立 Windows VM 中以管理员身份运行。'
}

if (Test-Path -LiteralPath $testRootFull) {
    $existing = Get-ChildItem -LiteralPath $testRootFull -Force -ErrorAction Stop
    if ($existing.Count -gt 0) {
        throw "Execute 要求全新的空 TestRoot，拒绝覆盖既有内容：$testRootFull"
    }
}

New-Item -ItemType Directory -Path $testRootFull -Force | Out-Null
try {
    Add-Result $results 'preflight' 'PASS' "隔离测试根已创建：$testRootFull"

    Invoke-Installer -Path $installer -ProgramRoot $programRoot -DataRoot $dataRoot
    if (-not (Test-Path -LiteralPath $programRoot -PathType Container)) { throw '首次安装未创建程序目录。' }
    if (-not (Test-Path -LiteralPath $dataRoot -PathType Container)) { throw '首次安装未创建 DataRoot。' }
    $registryAfterInstall = Read-RegistryDataRoot
    if ([System.IO.Path]::GetFullPath($registryAfterInstall).TrimEnd('\') -ne $dataRoot) {
        throw "首次安装 DataRoot 指针不匹配：$registryAfterInstall"
    }
    Add-Result $results 'first-install' 'PASS' '程序目录、DataRoot 和 HKLM DataRoot 回读一致。'

    New-Item -ItemType Directory -Path (Split-Path -Parent $sentinelPath) -Force | Out-Null
    Set-Content -LiteralPath $sentinelPath -Value 'NetConsole installer lifecycle acceptance sentinel' -Encoding utf8

    if ($UpgradeInstallerPath) {
        Invoke-Installer -Path (Resolve-FullPath $UpgradeInstallerPath) -ProgramRoot $programRoot -DataRoot $dataRoot
        if (-not (Test-Path -LiteralPath $sentinelPath -PathType Leaf)) { throw '覆盖升级后业务数据 sentinel 丢失。' }
        Add-Result $results 'upgrade' 'PASS' '覆盖升级后业务数据 sentinel 保留。'
    }
    else {
        Add-Result $results 'upgrade' 'NOT RUN' '未提供独立升级安装包。'
    }

    if ($RepairInstallerPath) {
        Invoke-Installer -Path (Resolve-FullPath $RepairInstallerPath) -ProgramRoot $programRoot -DataRoot $dataRoot
        if (-not (Test-Path -LiteralPath $sentinelPath -PathType Leaf)) { throw 'Repair 后业务数据 sentinel 丢失。' }
        Add-Result $results 'repair' 'PASS' 'Repair 后业务数据 sentinel 保留。'
    }
    else {
        Add-Result $results 'repair' 'NOT RUN' '未提供独立 Repair 安装包；需在 VM 中补做。'
    }

    $uninstaller = Get-ChildItem -LiteralPath $programRoot -Filter 'Uninstall*.exe' -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $uninstaller) { throw '未找到 NSIS 卸载器。' }
    $uninstall = Start-Process -FilePath $uninstaller.FullName -ArgumentList @('/S') -Wait -PassThru
    if ($uninstall.ExitCode -ne 0) { throw "普通卸载退出码不为 0：$($uninstall.ExitCode)" }
    if (-not (Test-Path -LiteralPath $sentinelPath -PathType Leaf)) { throw '普通卸载删除了业务数据 sentinel。' }
    if ((Read-RegistryDataRoot) -ne $dataRoot) { throw '普通卸载未保留 DataRoot 指针。' }
    Add-Result $results 'uninstall' 'PASS' '静默普通卸载完成，业务数据和 DataRoot 指针保留。'

    Invoke-Installer -Path $installer -ProgramRoot $programRoot -DataRoot $dataRoot
    if (-not (Test-Path -LiteralPath $sentinelPath -PathType Leaf)) { throw '重装后业务数据 sentinel 丢失。' }
    Add-Result $results 'reinstall' 'PASS' '重装后业务数据 sentinel 保留。'
    Add-Result $results 'clean-uninstall' 'NOT RUN' '清洁卸载包含交互确认；脚本不自动删除业务数据或绕过人工确认。'
}
catch {
    Add-Result $results 'execution' 'FAIL' $_.Exception.Message
    throw
}
finally {
    $results | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $reportPath -Encoding utf8
    Write-Output "REPORT=$reportPath"
    if ($Cleanup) {
        Write-Warning "已请求 Cleanup；请人工确认 $testRootFull 是本次新建的隔离测试根后再删除。脚本不自动执行递归删除。"
    }
}
