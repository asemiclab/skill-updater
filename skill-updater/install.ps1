[CmdletBinding()]
param(
    [switch]$Install,
    [switch]$InstallDependencies,
    [switch]$CheckOnly,
    [string]$Destination,
    [string[]]$Arguments = @('check')
)
$ErrorActionPreference = 'Stop'
$runtimeHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
$privateRuntime = Join-Path $runtimeHome 'skill-updates\.runtime\2.3.1'
if (Test-Path -LiteralPath "$privateRuntime\git\cmd\git.exe") {
    $env:Path = "$privateRuntime\git\cmd;$env:Path"
}

function Find-SkillPython {
    $pointer = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\selected-framework'
    $paths = @("$privateRuntime\python\python.exe")
    if (Test-Path -LiteralPath $pointer) {
        $framework = (Get-Content -Raw -LiteralPath $pointer).Trim()
        if ($framework) { $paths += Join-Path $framework 'dependencies\python\python.exe' }
    }
    $paths += @(Get-Command python.exe,python3.exe -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch '\\Microsoft\\WindowsApps\\' } |
        ForEach-Object { $_.Source })
    $paths += @(Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe" -File -ErrorAction SilentlyContinue |
        Sort-Object -Descending -Property FullName | ForEach-Object { $_.FullName })
    foreach ($candidate in $paths) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            try {
                & $candidate -I -B -c "import sys; sys.exit(int(sys.version_info < (3,12)))" 2>$null
                if ($LASTEXITCODE -eq 0) { return $candidate }
            } catch { continue }
        }
    }
}

function Install-SkillDependency([string]$PackageId) {
    $winget = Get-Command winget.exe -ErrorAction Stop
    $options = @('install','--exact','--source','winget','--id',$PackageId,'--no-upgrade','--silent',
                 '--accept-source-agreements','--accept-package-agreements')
    if ($PackageId -like 'Python.*') { $options += @('--scope','user') }
    & $winget.Source @options
    if ($LASTEXITCODE -ne 0) { throw "WinGet failed for $PackageId ($LASTEXITCODE)" }
}

$pythonPath = Find-SkillPython
if (!$pythonPath -and $InstallDependencies) {
    Install-SkillDependency 'Python.Python.3.14'
    $pythonPath = Find-SkillPython
}
if (!(Get-Command git.exe -ErrorAction SilentlyContinue) -and $InstallDependencies) {
    Install-SkillDependency 'Git.Git'
    $env:Path = "$env:Path;$env:ProgramFiles\Git\cmd;$env:LOCALAPPDATA\Programs\Git\cmd"
}
if (!$pythonPath) { throw 'Python 3.12+ required. Run install.ps1 -InstallDependencies -Install to install missing tools via WinGet.' }
if (!(Get-Command git.exe -ErrorAction SilentlyContinue)) {
    throw 'Git required. Run install.ps1 -InstallDependencies -Install to install missing tools via WinGet.'
}
$env:PYTHONUTF8 = '1'
$runningManager = Join-Path $PSScriptRoot 'scripts\manage.py'
if ($CheckOnly) {
    & $pythonPath -B --version
    & git.exe --version
    & $pythonPath -B $runningManager --version
    if ($LASTEXITCODE -ne 0) { throw 'Failed to load updater' }
    return
}
if ($Install) {
    if (!$Destination) {
        $codexDirectory = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
        $Destination = Join-Path $codexDirectory 'skills\skill-updater'
    }
    $target = [IO.Path]::GetFullPath($Destination)
    if ((Split-Path -Leaf $target) -ne 'skill-updater') { throw 'Expected a skill-updater destination directory' }
    if (Test-Path -LiteralPath $target) { throw 'Already installed. Use self-update with the release ZIP and SHA-256.' }
    $parent = Split-Path -Parent $target
    if (!(Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
    $stage = Join-Path $parent ('.stage-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    foreach ($folder in @('agents','scripts','tests')) {
        New-Item -ItemType Directory -Path (Join-Path $stage $folder) | Out-Null
    }
    $files = @('SKILL.md','install.ps1','agents\openai.yaml','scripts\manage.py','scripts\insights.py',
               'scripts\sources.json','tests\test_updates.py','tests\test_release.py')
    foreach ($relative in $files) {
        $sourceFile = Join-Path $PSScriptRoot $relative
        $targetFile = Join-Path $stage $relative
        Copy-Item -LiteralPath $sourceFile -Destination $targetFile
        if ((Get-FileHash -LiteralPath $sourceFile).Hash -ne (Get-FileHash -LiteralPath $targetFile).Hash) {
            throw "Copy failed for $relative"
        }
    }
    & $pythonPath -B (Join-Path $stage 'scripts\manage.py') --version
    if ($LASTEXITCODE -ne 0) { throw 'Failed to load staged updater' }
    [IO.Directory]::Move($stage, $target)
    Write-Output "Installed $target"
    return
}
& $pythonPath -B $runningManager @Arguments
exit $LASTEXITCODE
