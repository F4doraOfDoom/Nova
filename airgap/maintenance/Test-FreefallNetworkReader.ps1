# Exercises the event reader using synthetic records only. Reads no system logs.
$ErrorActionPreference = 'Stop'
$reader = Join-Path $PSScriptRoot 'Read-FreefallNetwork.ps1'
$from = (Get-Date).AddMinutes(-2)
$until = Get-Date

function New-ExampleEvent([int]$Id, [string]$Program) {
    $field = if ($Id -lt 100) { 'Image' } else { 'Application' }
    $body = @"
<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><EventData>
<Data Name="$field">\Device\HarddiskVolume2\Test Space\$Program</Data>
<Data Name="ProcessID">93</Data>
"@
    if ($Id -eq 22) {
        $body += '<Data Name="QueryName">saved-server.invalid</Data><Data Name="QueryStatus">9003</Data>'
    } elseif ($Id -eq 3) {
        $body += '<Data Name="DestinationIp">127.0.0.1</Data><Data Name="DestinationPort">51000</Data>'
    } else {
        $address = if ($Id -eq 5156) { '127.0.0.1' } else { '192.0.2.1' }
        $body += "<Data Name='DestAddress'>$address</Data><Data Name='DestPort'>42424</Data>"
    }
    $event = [pscustomobject]@{ Id=$Id; TimeCreated=$from; RecordId=999; Body=($body + '</EventData></Event>') }
    $event | Add-Member -MemberType ScriptMethod -Name ToXml -Value { $this.Body }
    $event
}

# This mock exists only inside the test script's scope.
function Get-WinEvent {
    [CmdletBinding()]
    param([hashtable]$FilterHashtable)
    if ($emptyLog) {
        Write-Error -Message 'Empty synthetic event log' -ErrorId NoMatchingEventsFound
    }
    if ($deniedLog) {
        Write-Error -Message 'Restricted synthetic event log' -ErrorId AccessDenied
    }
    if ($FilterHashtable.StartTime -ne $from -or $FilterHashtable.EndTime -ne $until) {
        throw 'Incorrect time range'
    }
    if ($FilterHashtable.LogName -eq 'Security' -and ($FilterHashtable.Id -join ',') -eq '5156,5157') {
        New-ExampleEvent 5156 'Nova.exe'
        New-ExampleEvent 5156 'runtime\PYTHON.EXE'
        New-ExampleEvent 5157 'runtime\pythonw.exe'
        New-ExampleEvent 5157 'runtime\FreefallControls.exe'
        New-ExampleEvent 5157 'notpython.exe'
        New-ExampleEvent 5157 'Freefall.exe.old'
        New-ExampleEvent 5157 'NotNova.exe'
        New-ExampleEvent 5157 'Nova.exe.bak'
    } elseif ($FilterHashtable.LogName -eq 'Microsoft-Windows-Sysmon/Operational' -and ($FilterHashtable.Id -join ',') -eq '3,22') {
        New-ExampleEvent 3 'runtime\freefall-windows.exe'
        New-ExampleEvent 22 'runtime\FreefallTestPad.exe'
    } else { throw 'Incorrect Windows log or event types' }
}

$wfp = @(& $reader -StartTime $from -EndTime $until)
if ($wfp.Count -ne 4 -or $wfp[0].Result -ne 'Allowed' -or $wfp[1].Destination -ne '127.0.0.1' -or
    $wfp[2].Result -ne 'Blocked' -or $wfp[2].Destination -ne '192.0.2.1' -or $wfp[3].ProcessId -ne '93') {
    throw 'Incorrect Security event results'
}
$sysmon = @(& $reader -StartTime $from -EndTime $until -Sysmon)
if ($sysmon.Count -ne 2 -or $sysmon[0].DestinationPort -ne '51000' -or $sysmon[1].Query -ne 'saved-server.invalid' -or
    $sysmon[1].Result -ne 'DNS' -or $sysmon[1].QueryStatus -ne '9003') { throw 'Incorrect Sysmon results' }
$emptyLog = $true
$empty = @(& $reader -StartTime $from -EndTime $until 3>&1)
if ($empty.Count -ne 1 -or $empty[0].ToString() -notmatch 'Inconclusive') {
    throw 'An empty query must be inconclusive'
}
$emptyLog = $false
$deniedLog = $true
try {
    & $reader -StartTime $from -EndTime $until
    throw 'Access denied was misclassified as an empty log'
} catch {
    if (($_.FullyQualifiedErrorId -split ',')[0] -ne 'AccessDenied') { throw }
}
Write-Output 'PASS   Synthetic Security and Sysmon events. No live Windows logs were used.'
