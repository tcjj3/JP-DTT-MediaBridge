param(
    [Parameter(Mandatory=$true)]
    [string]$HostAddress,
    [Parameter(Mandatory=$true)]
    [string]$VmAddress,
    [int]$Port = 5233,
    [string]$RuleName = "JP-DTT GPU Worker Raw HTTP - VMware Private"
)
$ErrorActionPreference = "Stop"
$ip = Get-NetIPAddress -IPAddress $HostAddress -AddressFamily IPv4 -ErrorAction Stop
$profile = Get-NetConnectionProfile -InterfaceIndex $ip.InterfaceIndex -ErrorAction Stop
if ($profile.NetworkCategory -ne "Private") {
    throw "Refusing to open the rule: interface '$($profile.InterfaceAlias)' is not Private."
}
Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule `
    -DisplayName $RuleName `
    -Direction Inbound `
    -Action Allow `
    -Enabled True `
    -Profile Private `
    -Protocol TCP `
    -LocalAddress $HostAddress `
    -LocalPort $Port `
    -RemoteAddress $VmAddress `
    -EdgeTraversalPolicy Block `
    -Description "JP-DTT Raw HTTP access from the specified VMware guest only."
Write-Host "Created: $VmAddress -> $HostAddress`:$Port (Private profile only)"
