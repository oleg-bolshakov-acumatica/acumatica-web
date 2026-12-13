[CmdletBinding()]
param([switch] $BackendWindow)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-NewBackendFile {
    param([string] $Path, [string] $Content)

    try {
        $stream = [System.IO.File]::Open(
            $Path, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None
        )
    }
    catch [System.IO.IOException] {
        if ([System.IO.File]::Exists($Path)) {
            return
        }
        throw
    }

    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Content)
        $stream.Write($bytes, 0, $bytes.Length)
    }
    finally {
        $stream.Dispose()
    }
}

function Get-BackendLayout {
    # Two layouts share this script. In a workspace it is delivered as web-proxy\Start.ps1 and the
    # facade and contract live in the sibling web-mcp folder. In the development checkout everything
    # sits next to the script. Only relative locations are used, so no absolute path is configured.
    param([string] $Root)

    $contract = Join-Path (Split-Path -Parent $Root) 'web-mcp\acumatica_contract'
    if ([System.IO.Directory]::Exists($contract)) {
        return @{
            LocalDir = Join-Path $Root '.local'
            Example = Join-Path $Root 'config\web-proxy.config.example.json'
            PythonPath = @((Join-Path (Split-Path -Parent $Root) 'web-mcp'), $Root)
        }
    }
    return @{
        LocalDir = Join-Path $Root '.local'
        Example = Join-Path $Root 'examples\backend.config.json'
        PythonPath = @($Root)
    }
}

function Initialize-BackendConfig {
    param([hashtable] $Layout)

    $localDir = $Layout.LocalDir
    [void] [System.IO.Directory]::CreateDirectory($localDir)
    $configPath = Join-Path $localDir 'config.json'
    $hasConfig = [System.IO.File]::Exists($configPath)
    $settingsPath = $configPath
    if (-not $hasConfig) {
        $settingsPath = $Layout.Example
    }
    $contents = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8
    $settings = ConvertFrom-Json -InputObject $contents
    $tokenSetting = $settings.PSObject.Properties['token_file']

    # Initialize the conventional local token. The backend validates custom token paths.
    if ($null -ne $tokenSetting -and $tokenSetting.Value -eq 'backend.token') {
        $tokenPath = Join-Path $localDir 'backend.token'
        if (-not [System.IO.File]::Exists($tokenPath)) {
            $random = [byte[]]::new(32)
            $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
            try {
                $generator.GetBytes($random)
            }
            finally {
                $generator.Dispose()
            }
            $token = [Convert]::ToBase64String($random).TrimEnd('=').Replace('+', '-').Replace('/', '_')
            Write-NewBackendFile -Path $tokenPath -Content $token
        }
    }

    if (-not $hasConfig) {
        Write-NewBackendFile -Path $configPath -Content $contents
    }
    return $configPath
}

try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        $isAdministrator = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    }
    finally {
        $identity.Dispose()
    }

    if (-not $BackendWindow) {
        $launch = @{
            FilePath = (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe')
            ArgumentList = ('-NoLogo -NoProfile -NoExit -File "{0}" -BackendWindow' -f $PSCommandPath)
            WorkingDirectory = $PSScriptRoot
            WindowStyle = 'Normal'
        }
        if (-not $isAdministrator) {
            $launch.Verb = 'RunAs'
        }
        Start-Process @launch
        return
    }
    if (-not $isAdministrator) {
        throw 'The start script requires an elevated backend window.'
    }

    $Host.UI.RawUI.WindowTitle = 'Acumatica Site MCP Backend'
    Set-Location -LiteralPath $PSScriptRoot

    $pythonPath = $null
    $pythonArguments = @()
    foreach ($name in @('python.exe', 'py.exe')) {
        $candidate = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($null -eq $candidate) {
            continue
        }
        $pythonArguments = @()
        if ($name -eq 'py.exe') {
            $pythonArguments = @('-3')
        }
        & $candidate.Source @pythonArguments -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'
        if ($LASTEXITCODE -eq 0) {
            $pythonPath = $candidate.Source
            break
        }
    }
    if ($null -eq $pythonPath) {
        throw 'Install Python 3.11 or later and make python.exe or py.exe available to this Windows account.'
    }

    $layout = Get-BackendLayout -Root $PSScriptRoot
    $env:PYTHONPATH = $layout.PythonPath -join [System.IO.Path]::PathSeparator
    $configPath = Initialize-BackendConfig -Layout $layout
    # Keep Python attached to this console so closing the window stops the backend.
    & $pythonPath @pythonArguments -m acumatica_proxy --config $configPath
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Backend exited with code $LASTEXITCODE." -ForegroundColor Red
    }
}
catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    if (-not $BackendWindow -and [Environment]::UserInteractive) {
        [void] (Read-Host 'Press Enter to close this window')
    }
}
