$ErrorActionPreference = 'Stop'
$workspace = Split-Path -Parent $PSScriptRoot
$privatePath = Join-Path $workspace '.local-tmp\atelier-local-runtime\private'
[IO.Directory]::CreateDirectory($privatePath) | Out-Null
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = New-Object Security.AccessControl.DirectorySecurity
$acl.SetOwner($identity)
$acl.SetAccessRuleProtection($true, $false)
$rule = New-Object Security.AccessControl.FileSystemAccessRule($identity, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$acl.AddAccessRule($rule)
Set-Acl -LiteralPath $privatePath -AclObject $acl
$target = Join-Path $privatePath 'operator-input.dpapi.json'
if (Test-Path -LiteralPath $target) { throw 'Secure input already exists. Keep it; ask Codex to inspect readiness before replacing it.' }
Write-Host 'Nhap truc tiep tren may nay. Khong gui token/cookie vao chat. Script khong phe duyet campaign va khong goi provider.'
$approver = Read-Host 'Ho ten nguoi se phe duyet campaign'
$owner = Read-Host 'Customer ID (bo trong de xac dinh tu authenticated session)'
$org = Read-Host 'Groq organization scope thuc te (ID/ten tren tai khoan)'
$project = Read-Host 'Groq project scope thuc te (ID/ten; ghi default neu tai khoan dung default project)'
$account = Read-Host 'Cloudflare Account ID (32 hex)' -AsSecureString
$token = Read-Host 'Cloudflare Workers AI API Token' -AsSecureString
$cookie = Read-Host 'Gia tri cookie lumiere_session cua Customer da dang nhap' -AsSecureString
if ([string]::IsNullOrWhiteSpace($approver) -or [string]::IsNullOrWhiteSpace($org) -or [string]::IsNullOrWhiteSpace($project)) { throw 'Can danh tinh va organization/project scope thuc te.' }
if ($owner -and $owner -notmatch '^[1-9][0-9]*$') { throw 'Customer ID khong hop le.' }
if ($account.Length -ne 32 -or $token.Length -eq 0 -or $cookie.Length -eq 0) { throw 'Credential/session input khong hop le.' }
$document = [ordered]@{
    version = 1
    purpose = 'local-acceptance-input-only-not-campaign-approval'
    approver = $approver.Trim()
    requested_owner_id = $(if ($owner) { [int]$owner } else { $null })
    groq_organization_scope = $org.Trim()
    groq_project_scope = $project.Trim()
    cloudflare_account_dpapi = ConvertFrom-SecureString $account
    cloudflare_token_dpapi = ConvertFrom-SecureString $token
    customer_session_dpapi = ConvertFrom-SecureString $cookie
}
$data = [Text.UTF8Encoding]::new($false).GetBytes(($document | ConvertTo-Json -Depth 4))
$file = [IO.File]::Open($target, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
try { $file.Write($data, 0, $data.Length); $file.Flush($true) } finally { $file.Dispose() }
$account.Dispose(); $token.Dispose(); $cookie.Dispose()
Write-Host 'Da luu input ma hoa DPAPI, ACL chi tai khoan Windows hien tai. Chua arm campaign/chua goi provider.'
