<#
  Register the agent-deck logon task from agent-deck-task.xml, filling in
  this machine's account and profile path. An existing task is left alone;
  -Force re-registers it.
#>
param([switch]$Force)

$name = 'agent-deck'
if ((Get-ScheduledTask $name -ErrorAction SilentlyContinue) -and -not $Force) { exit 0 }

$template = Join-Path $PSScriptRoot 'agent-deck-task.xml'
if (-not (Test-Path $template)) { Write-Error "no task template at $template"; exit 1 }

$text = Get-Content -Raw -Encoding UTF8 $template
$text = $text.Replace('__USER__', $env:USERNAME).Replace('__HOME__', $env:USERPROFILE)
$text = $text.Replace('encoding="UTF-8"', 'encoding="UTF-16"')

# the scheduler's XML importer takes UTF-16 and chokes on anything else
$staged = Join-Path $env:TEMP 'agent-deck-task.xml'
Set-Content -Path $staged -Value $text -Encoding Unicode

# The trigger names this user, which is what lets an account register its own
# logon task without elevation; a trigger that named every user would need it.
& schtasks.exe /Create /TN $name /XML $staged /F
$ok = $LASTEXITCODE -eq 0
Remove-Item $staged -ErrorAction SilentlyContinue
if (-not $ok) { exit 1 }
