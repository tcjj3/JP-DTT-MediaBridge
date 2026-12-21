param([string]$RuleName = "JP-DTT GPU Worker Raw HTTP - VMware Private")
Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Write-Host "Removed rule: $RuleName"
