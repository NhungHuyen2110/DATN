param(
    [switch]$OperatorApproved,
    [Parameter(Mandatory=$true)][int[]]$SyntheticCustomerId,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string[]]$SessionBinding
)
$ErrorActionPreference = 'Stop'
if (-not $OperatorApproved) { throw 'Deployment/provisioning approval is required before the secure prompt.' }
if ($SyntheticCustomerId.Count -lt 1 -or $SyntheticCustomerId.Count -gt 4 -or $SessionBinding.Count -ne $SyntheticCustomerId.Count) { throw 'Supply 1 to 4 matching synthetic customer/session pairs.' }
foreach ($customer in $SyntheticCustomerId) { if ($customer -le 0) { throw 'Use actual authenticated synthetic customer IDs.' } }
$taskRoot = Split-Path -Parent $PSScriptRoot
if ([IO.Path]::GetFullPath($taskRoot) -ne 'D:\LUMIERE-FINAL-TEST') { throw 'Unexpected workspace.' }
$secureKey = $null; $keyBuffer = [IntPtr]::Zero; $plainKey = $null; $child = $null; $start = $null
try {
    $secureKey = Read-Host 'Groq API Key (local hidden input; never paste into chat)' -AsSecureString
    $keyBuffer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    $plainKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyBuffer)
    if ([string]::IsNullOrWhiteSpace($plainKey)) { throw 'No key supplied.' }
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = (Get-Command python -CommandType Application | Select-Object -First 1).Source
    $helperPath = Join-Path $PSScriptRoot 'atelier_acceptance_deployment.py'
    $start.Arguments = '-B "' + $helperPath + '" provision --operator-approved'
    $start.WorkingDirectory = $taskRoot
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.EnvironmentVariables['GROQ_API_KEY'] = $plainKey
    $start.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
    $child = New-Object System.Diagnostics.Process
    $child.StartInfo = $start
    [void]$child.Start()
    $start.EnvironmentVariables.Remove('GROQ_API_KEY')
    $plainKey = $null
    $pairs = @(for ($pairIndex = 0; $pairIndex -lt $SyntheticCustomerId.Count; $pairIndex++) {
        @{customer_id=$SyntheticCustomerId[$pairIndex]; session_binding=$SessionBinding[$pairIndex]}
    })
    $child.StandardInput.WriteLine((@{customer_sessions=$pairs} | ConvertTo-Json -Compress -Depth 4))
    $child.StandardInput.Close()
    # Consume but never echo child output/errors, which could contain unexpected diagnostics.
    $readOutput = $child.StandardOutput.ReadToEndAsync()
    $readError = $child.StandardError.ReadToEndAsync()
    $child.WaitForExit()
    [void]$readOutput.GetAwaiter().GetResult()
    [void]$readError.GetAwaiter().GetResult()
    if ($child.ExitCode -ne 0) { throw 'Provisioning stopped. Inspect only redacted receipt/state; do not dump environment.' }
    Write-Output 'AI replacement provisioned, stopped and unarmed. Review parity receipt before lifecycle approval.'
}
finally {
    if ($start) { $start.EnvironmentVariables.Remove('GROQ_API_KEY') }
    $plainKey = $null
    if ($keyBuffer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyBuffer) }
    if ($secureKey) { $secureKey.Dispose() }
    if ($child) { $child.Dispose() }
}
