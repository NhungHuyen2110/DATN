param([Parameter(Mandatory=$true)][ValidateSet('customer','admin','staff')][string]$Role)
$ErrorActionPreference = 'Stop'
$targetFolder = Join-Path $PSScriptRoot '..\.local-tmp\atelier-business-serving\private'
$targetFolder = [IO.Path]::GetFullPath($targetFolder)
$workspaceFolder = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $targetFolder.StartsWith($workspaceFolder + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected local destination' }
Write-Host "Log in as $Role in the local website. Paste that existing lumiere_session value into this hidden local prompt only. Do not send it in chat."
$secureValue = Read-Host 'Existing session (hidden)' -AsSecureString
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureValue)
try {
    $sessionValue = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    if ([string]::IsNullOrWhiteSpace($sessionValue) -or $sessionValue.Length -gt 1024 -or $sessionValue -match '[\s;\r\n]') { throw 'Invalid session format' }
    $webSession = [Microsoft.PowerShell.Commands.WebRequestSession]::new()
    $webSession.Cookies.Add([Net.Cookie]::new('lumiere_session', $sessionValue, '/', '127.0.0.1'))
    try { $actor = Invoke-RestMethod -Uri 'http://127.0.0.1:18080/api/auth/me' -WebSession $webSession -TimeoutSec 15 }
    catch { throw 'Session authentication failed; no cookie or response details were logged' }
    if ($actor.role -ne $Role) { throw 'Authenticated role does not match the requested role' }
    if ($Role -eq 'customer' -and $actor.id -ne 13) { throw 'Customer UAT requires existing Customer13' }
    New-Item -ItemType Directory -Path $targetFolder -Force | Out-Null
    $targetFile = Join-Path $targetFolder 'role-sessions.dpapi.json'
    $values = @{}
    if (Test-Path -LiteralPath $targetFile) {
        $old = Get-Content -LiteralPath $targetFile -Raw | ConvertFrom-Json
        foreach ($property in $old.PSObject.Properties) { $values[$property.Name] = $property.Value }
    }
    $storageKey = if ($Role -eq 'customer') { 'customer13' } else { $Role }
    $values[$storageKey] = ConvertFrom-SecureString $secureValue
    $values['updated_at_utc'] = [DateTimeOffset]::UtcNow.ToString('o')
    [IO.File]::WriteAllText($targetFile, ($values | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Write-Host "Verified existing $Role session for user ID $($actor.id); stored with Windows DPAPI. No new session or business data created by this script."
}
finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    $secureValue.Dispose()
    $sessionValue = $null
    $webSession = $null
}
