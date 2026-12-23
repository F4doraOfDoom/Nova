<#
.SYNOPSIS
Reads existing Windows Security 5156/5157 or Sysmon 3/22 records for Nova and Freefall program names.
.DESCRIPTION
For site acceptance. No network requests, policy changes, log clearing or file output.
Match the full path and process ID to the test installation, especially for Python.
Results contain private site information. An empty log cannot establish isolation.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [datetime]$StartTime,
    [datetime]$EndTime = (Get-Date),
    [switch]$Sysmon
)

if ($EndTime -le $StartTime) { throw 'Choose an end time after the start of the test.' }
$filter = @{
    LogName = 'Security'
    Id = @(5156, 5157)
    StartTime = $StartTime
    EndTime = $EndTime
}
$kind = @{5156 = 'Allowed'; 5157 = 'Blocked'; 3 = 'Connection'; 22 = 'DNS'}
if ($Sysmon) {
    $filter.LogName = 'Microsoft-Windows-Sysmon/Operational'
    $filter.Id = @(3, 22)
}
$names = '(?:^|[\\/])(?:Nova|NovaModel|Freefall|FreefallControls|freefall-windows|FreefallTestPad|pythonw?)\.exe$'
$matched = 0
# Use named fields from the event XML, independent of the Windows display language.
try {
    Get-WinEvent -FilterHashtable $filter -ErrorAction Stop | ForEach-Object {
        $entry = $_
        $xml = [xml]$entry.ToXml()
        $data = @{}
        foreach ($item in $xml.Event.EventData.Data) {
            $data[$item.GetAttribute('Name')] = $item.InnerText
        }
        $program = if ($Sysmon) { $data.Image } else { $data.Application }
        if ($program -match $names) {
            $matched++
            [pscustomobject]@{
                Time = $entry.TimeCreated
                EventId = $entry.Id
                RecordId = $entry.RecordId
                Result = $kind[[int]$entry.Id]
                Program = $program
                ProcessId = $data.ProcessId
                Direction = $data.Direction
                Initiated = $data.Initiated
                Protocol = $data.Protocol
                Source = if ($Sysmon) { $data.SourceIp } else { $data.SourceAddress }
                SourcePort = $data.SourcePort
                Destination = if ($Sysmon) { $data.DestinationIp } else { $data.DestAddress }
                DestinationPort = if ($Sysmon) { $data.DestinationPort } else { $data.DestPort }
                Query = $data.QueryName
                QueryStatus = $data.QueryStatus
            }
        }
    }
} catch {
    # An empty query is different from an unreadable log. Preserve access failures.
    if (($_.FullyQualifiedErrorId -split ',')[0] -ne 'NoMatchingEventsFound') { throw }
}
if ($matched -eq 0) {
    Write-Warning 'No matching program records. Check audit coverage, permissions and the time window. Inconclusive.'
}
