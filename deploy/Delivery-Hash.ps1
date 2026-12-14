$deliveryTextExtensions = @('.js', '.json', '.md', '.ps1', '.py')
$deliveryUtf8 = New-Object System.Text.UTF8Encoding($false, $true)

function Get-DeliveryHash {
    param([string] $Path, [ValidateSet('lf', 'crlf', 'raw')] [string] $LineEndings = 'lf')

    $bytes = [IO.File]::ReadAllBytes($Path)
    if ($LineEndings -ne 'raw' -and [IO.Path]::GetExtension($Path) -in $deliveryTextExtensions) {
        try {
            $content = $deliveryUtf8.GetString($bytes).Replace("`r`n", "`n")
            if ($LineEndings -eq 'crlf') { $content = $content.Replace("`n", "`r`n") }
            $bytes = $deliveryUtf8.GetBytes($content)
        }
        catch [System.Text.DecoderFallbackException] {
            # Compare unrecognized encodings byte for byte.
        }
    }

    # .NET hashing gives the same result during -WhatIf.
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($bytes)) -replace '-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Test-DeliveryHash([string] $Path, [string] $Expected, [string] $Canonical) {
    if (-not $Expected) { return $false }
    if (-not $Canonical) { $Canonical = Get-DeliveryHash $Path }
    # Older ledgers stored the exact file bytes, including Windows line endings.
    return ($Canonical -eq $Expected -or (Get-DeliveryHash $Path crlf) -eq $Expected -or
            (Get-DeliveryHash $Path raw) -eq $Expected)
}
