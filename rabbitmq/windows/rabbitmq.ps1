# Site24x7 Windows plugin wrapper (PowerShell).
# Used for plugins whose output can exceed ~4 KB: with redirect_output="1" in the .cfg,
# the agent reads the output from a file instead of a 4 KB pipe.
# The agent passes cfg values as -key value. Each pair is sent to metric.exe as ONE
# --key=value argument, so empty values and values containing '=' are kept.
# metric.exe is started with Windows argument quoting (not PowerShell's &), so values
# with spaces, double quotes or backslashes reach the plugin unchanged.

function ConvertTo-WinArg([string]$a) {
    if ($a -ne '' -and $a -notmatch '[\s"]') { return $a }
    $sb = '"'; $bs = 0
    foreach ($c in $a.ToCharArray()) {
        if ($c -eq '\') { $bs++ }
        elseif ($c -eq '"') { $sb += ('\' * (2 * $bs + 1)) + '"'; $bs = 0 }
        else { $sb += ('\' * $bs) + $c; $bs = 0 }
    }
    return $sb + ('\' * (2 * $bs)) + '"'
}

$exeArgs = @()
for ($i = 0; $i -lt $args.Count; $i++) {
    $s = [string]$args[$i]
    if ($s -match '^-[A-Za-z_]\w*:?$') {
        $key = $s.TrimStart('-').TrimEnd(':')
        if ($i + 1 -lt $args.Count) { $i++; $exeArgs += "--${key}=$([string]$args[$i])" }
        else { $exeArgs += "--${key}=" }
    }
    else { $exeArgs += $s }
}

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = Join-Path $PSScriptRoot 'metric.exe'
$psi.Arguments = ($exeArgs | ForEach-Object { ConvertTo-WinArg $_ }) -join ' '
$psi.UseShellExecute = $false
$psi.RedirectStandardOutput = $true
$proc = [System.Diagnostics.Process]::Start($psi)
$text = $proc.StandardOutput.ReadToEnd()
$proc.WaitForExit()
[Console]::Out.Write($text)
exit $proc.ExitCode
