<#
.SYNOPSIS
    Removes the \TestCentre\ scheduled tasks created by install-startup-tasks.ps1.

.DESCRIPTION
    Only tasks in the \TestCentre\ folder are touched. Running services are NOT stopped by
    this script (use stop-services.ps1 first). Schedules, logs and data are never touched.
    Preview with -WhatIf. Tasks installed with -Mode Startup need an elevated PowerShell.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param()

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

$tasks = @(Get-ScheduledTask -TaskPath $script:TaskPath -ErrorAction SilentlyContinue)
if ($tasks.Count -eq 0) {
    Write-Line INFO "No Test Centre startup tasks are installed."
    return
}
foreach ($task in $tasks) {
    if ($PSCmdlet.ShouldProcess("$($task.TaskPath)$($task.TaskName)", "Unregister scheduled task")) {
        Unregister-ScheduledTask -TaskPath $task.TaskPath -TaskName $task.TaskName -Confirm:$false
        Write-Line OK "Removed $($task.TaskPath)$($task.TaskName)"
    }
}
Write-Host "Services that are running keep running until stopped (Stop-TestCentre.cmd) or sign-out."
