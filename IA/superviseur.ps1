<#
.SYNOPSIS
    Superviseur nocturne des IA locales (Claude Code, Codex, OpenCode) pour Resell-Autobuy.
.DESCRIPTION
    Mode releve : avant chaque lancement, verifie qu'aucune session de l'IA ne tourne deja
    (sinon reverifie toutes les 2 min) et reprend l'IA arretee sur sa branche en cours.
    Lance une boucle autonome par IA dans son propre git worktree, journalise dans IA\logs\,
    verifie TOUT FINI dans IA/JOURNAL.md (origin/master), gere les limites d'usage (pause 20 min)
    et ouvre une fenetre Windows Terminal "Superviseur IA" en direct.
#>
[CmdletBinding()]
param(
    [ValidateSet("", "claude", "codex", "opencode")]
    [string]$Worker = "",
    [switch]$Monitor,
    [switch]$Stop,
    [switch]$NoWindow,
    [switch]$SelfTest,
    [string]$RepoPath = "C:\Users\Yassine\Documents\Resell-Autobuy"
)

$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 1. Enrichir le PATH (Git, Node, Claude, npm, WindowsApps)
$extraPaths = @(
    "C:\Program Files\Git\cmd",
    "C:\Program Files\Git\bin",
    "C:\Program Files\nodejs",
    "$env:USERPROFILE\.local\bin",
    "$env:APPDATA\npm",
    "$env:LOCALAPPDATA\Microsoft\WindowsApps"
)
foreach ($p in $extraPaths) {
    if ((Test-Path $p) -and ($env:PATH -notlike "*$p*")) {
        $env:PATH = "$p;$env:PATH"
    }
}

$LogsDir = Join-Path $RepoPath "IA\logs"
if (-not (Test-Path $LogsDir)) {
    New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null
}
$LockFile = Join-Path $LogsDir "superviseur.lock"
$PidFile  = Join-Path $LogsDir "superviseur.pid"
$PidsJson = Join-Path $LogsDir "superviseur.pids.json"

function Get-TodayTag {
    return (Get-Date).ToString("yyyy-MM-dd")
}

function Get-LogPath([string]$Name) {
    return Join-Path $LogsDir ("{0}-{1}.log" -f $Name, (Get-TodayTag))
}

function Sanitize-Line([string]$Line) {
    if ([string]::IsNullOrEmpty($Line)) { return $Line }
    $s = $Line
    $s = [regex]::Replace($s, '(gh[pousr]_[A-Za-z0-9_]{20,})', '[SECRET_MASQUE]')
    $s = [regex]::Replace($s, '(sk-[A-Za-z0-9_-]{20,})', '[SECRET_MASQUE]')
    $s = [regex]::Replace($s, '(Bearer\s+[A-Za-z0-9._-]{20,})', 'Bearer [SECRET_MASQUE]')
    return $s
}

function Write-Log([string]$Name, [string]$Message) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $clean = Sanitize-Line $Message
    $line = "[$ts] [$Name] $clean"
    $path = Get-LogPath $Name
    try {
        [System.IO.File]::AppendAllText($path, $line + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding $false))
    } catch {
        Start-Sleep -Milliseconds 150
        try {
            [System.IO.File]::AppendAllText($path, $line + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding $false))
        } catch {}
    }
}

function Resolve-GitExe {
    $candidates = @(
        "C:\Program Files\Git\cmd\git.exe",
        "C:\Program Files\Git\bin\git.exe",
        "C:\Program Files (x86)\Git\cmd\git.exe"
    )
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Resolve-ClaudeExe {
    $p = Join-Path $env:USERPROFILE ".local\bin\claude.exe"
    if (Test-Path $p) { return $p }
    $cmd = Get-Command claude -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Resolve-CodexExe {
    $winApps = "C:\Program Files\WindowsApps\OpenAI.Codex_26.1218.14179.0_x64__2p2nqsd0c76g0\app\resources\codex.exe"
    if (Test-Path $winApps) { return $winApps }
    $glob = Get-ChildItem "C:\Program Files\WindowsApps\OpenAI.Codex*\app\resources\codex.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($glob) { return $glob.FullName }
    $cmd = Get-Command codex -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $npm = Join-Path $env:APPDATA "npm\codex.cmd"
    if (Test-Path $npm) { return $npm }
    return $null
}

function Resolve-OpenCodeExe {
    $p = Join-Path $env:LOCALAPPDATA "Programs\ai.opencode.desktop\opencode-cli.exe"
    if (Test-Path $p) { return $p }
    $p2 = Join-Path $env:USERPROFILE ".opencode\bin\opencode.exe"
    if (Test-Path $p2) { return $p2 }
    $cmd = Get-Command opencode -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Test-ToutFini([string]$GitExe) {
    try {
        & $GitExe -C $RepoPath fetch origin --quiet 2>$null
        $journal = (& $GitExe -C $RepoPath show origin/master:IA/JOURNAL.md 2>$null) -join "`n"
        if ($journal -match '(?m)^\s*TOUT FINI\s*$') {
            return $true
        }
    } catch {}
    return $false
}

function Test-RateLimitOutput([string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return $false }
    return ($Text -match '(?i)(rate[\s_-]?limit|usage[\s_-]?limit|quota|too many requests|429|hit your limit|limit reached|overloaded|try again later|balance is too low|insufficient)')
}

function Ensure-Worktree([string]$GitExe, [string]$IaName) {
    $wtPath = "{0}-wt-{1}" -f $RepoPath, $IaName
    & $GitExe -C $RepoPath fetch origin --quiet 2>$null
    if (-not (Test-Path (Join-Path $wtPath ".git"))) {
        if (Test-Path $wtPath) {
            & $GitExe -C $RepoPath worktree remove --force $wtPath 2>$null
            Remove-Item -Recurse -Force $wtPath -ErrorAction SilentlyContinue
        }
        Write-Log $IaName "Creation du worktree dedie : $wtPath"
        & $GitExe -C $RepoPath worktree add --detach $wtPath origin/master 2>&1 | ForEach-Object { Write-Log $IaName "$_" }
    } else {
        & $GitExe -C $wtPath fetch origin --quiet 2>$null
        $branch = (& $GitExe -C $wtPath rev-parse --abbrev-ref HEAD 2>$null)
        $dirty  = (& $GitExe -C $wtPath status --porcelain 2>$null)
        if (($branch -eq "HEAD" -or $branch -eq "master") -and [string]::IsNullOrWhiteSpace(($dirty -join ""))) {
            & $GitExe -C $wtPath checkout --detach origin/master --quiet 2>$null
        }
    }
    return $wtPath
}

function Invoke-StopSupervisor {
    $stopped = @()
    if (Test-Path $PidsJson) {
        try {
            $data = Get-Content -Raw -Path $PidsJson | ConvertFrom-Json
            $ids = @()
            if ($data.master) { $ids += [int]$data.master }
            if ($data.workers) {
                foreach ($prop in $data.workers.PSObject.Properties) {
                    if ($prop.Value) { $ids += [int]$prop.Value }
                }
            }
            foreach ($procId in ($ids | Select-Object -Unique)) {
                if ($procId -ne $PID) {
                    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
                    if ($p) {
                        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                        $stopped += $procId
                    }
                }
            }
        } catch {}
    }
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ProcessId -ne $PID -and $_.CommandLine -match 'superviseur\.ps1'
    }
    foreach ($pr in $procs) {
        Stop-Process -Id $pr.ProcessId -Force -ErrorAction SilentlyContinue
        if ($stopped -notcontains $pr.ProcessId) { $stopped += $pr.ProcessId }
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $LockFile, $PidFile, $PidsJson
    Write-Output ("Superviseur arrete. PIDs stoppes : " + ($(if ($stopped.Count -gt 0) { $stopped -join ", " } else { "aucun" })))
}

function Invoke-Monitor {
    $Host.UI.RawUI.WindowTitle = "Superviseur IA"
    Write-Host "=== Superviseur IA — Suivi en direct ($LogsDir) ===" -ForegroundColor Cyan
    Write-Host "Ctrl+C ferme uniquement cette fenetre ; pour arreter le superviseur : .\IA\superviseur.ps1 -Stop" -ForegroundColor DarkGray
    $offsets = @{}
    $colors = @{
        "superviseur" = "Cyan"
        "claude"      = "Yellow"
        "codex"       = "Green"
        "opencode"    = "Magenta"
    }
    while ($true) {
        $tag = Get-TodayTag
        foreach ($name in @("superviseur", "claude", "codex", "opencode")) {
            $path = Join-Path $LogsDir ("{0}-{1}.log" -f $name, $tag)
            if (Test-Path $path) {
                try {
                    $fi = Get-Item $path
                    if (-not $offsets.ContainsKey($path)) {
                        $start = [Math]::Max(0, $fi.Length - 4096)
                        $offsets[$path] = $start
                    }
                    if ($fi.Length -lt $offsets[$path]) {
                        $offsets[$path] = 0
                    }
                    if ($fi.Length -gt $offsets[$path]) {
                        $fs = [System.IO.File]::Open($path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
                        try {
                            $fs.Seek($offsets[$path], [System.IO.SeekOrigin]::Begin) | Out-Null
                            $sr = New-Object System.IO.StreamReader($fs, [System.Text.Encoding]::UTF8)
                            $chunk = $sr.ReadToEnd()
                            $offsets[$path] = $fs.Position
                            if ($chunk) {
                                $col = $colors[$name]
                                foreach ($l in ($chunk -split "`r?`n")) {
                                    if ($l -ne "") { Write-Host $l -ForegroundColor $col }
                                }
                            }
                        } finally {
                            $fs.Close()
                        }
                    }
                } catch {}
            }
        }
        Start-Sleep -Seconds 2
    }
}

function Invoke-SelfTest {
    $git = Resolve-GitExe
    $cl  = Resolve-ClaudeExe
    $cx  = Resolve-CodexExe
    $oc  = Resolve-OpenCodeExe
    Write-Output "SELFTEST_GIT=$git"
    Write-Output "SELFTEST_CLAUDE=$cl"
    Write-Output "SELFTEST_CODEX=$cx"
    Write-Output "SELFTEST_OPENCODE=$oc"
    if (-not $git) { throw "Git introuvable" }
    if (-not $cl)  { throw "Claude introuvable" }
    if (-not $cx)  { throw "Codex introuvable" }
    if (-not (Test-RateLimitOutput "Error 429: rate limit exceeded")) { throw "Test rate limit echoue" }
    if (Test-RateLimitOutput "Tests pytest OK 42/42") { throw "Faux positif rate limit" }
    $tf = Test-ToutFini $git
    Write-Output "SELFTEST_TOUT_FINI=$tf"
    Write-Output "SELFTEST_OK"
}

function Get-SessionsIa([string]$IaName) {
    # Mode releve : detecte toute session deja ouverte de cette IA (interactive ou non).
    # En cas de doute, on considere que l'IA tourne (option sans doublon).
    $found = New-Object System.Collections.Generic.List[string]
    try {
        $procs = @(Get-CimInstance Win32_Process -ErrorAction Stop)
    } catch {
        $found.Add("enumeration des processus impossible : " + $_.Exception.Message)
        return ,$found
    }
    foreach ($p in $procs) {
        if ($p.ProcessId -eq $PID) { continue }
        $name = [string]$p.Name
        $path = [string]$p.ExecutablePath
        $cmd  = [string]$p.CommandLine
        if ($IaName -eq "claude") {
            if ($name -ne "claude.exe") { continue }
            # Application de bureau Claude (Electron) : fenetre principale et processus --type=...
            # Le moteur Claude Code qu'elle heberge est un autre claude.exe (dossier claude-code) et compte comme session.
            $isDesktop = $false
            if ($path -match '(?i)WindowsApps.Claude_[^\\]+.app.claude\.exe$') { $isDesktop = $true }
            elseif (-not $path -and $cmd -match '(?i)WindowsApps.Claude_[^\\]+.app.claude\.exe') { $isDesktop = $true }
            if ($isDesktop) { continue }
            $desc = if ($path) { $path } elseif ($cmd) { "ligne de commande lue" } else { "chemin illisible, compte comme session" }
            $found.Add(("PID={0} ({1})" -f $p.ProcessId, $desc))
        } elseif ($IaName -eq "codex") {
            # L'app Codex garde ses processus codex.exe (app-server / exec-server) tant qu'elle est ouverte :
            # impossible de distinguer une session inactive, donc tout codex.exe compte comme session (sans doublon).
            if ($name -ne "codex.exe") { continue }
            $kind = if ($cmd -match 'app-server') { "app-server" } elseif ($cmd -match 'exec-server') { "exec-server" } elseif ($cmd -match '\bexec\b') { "exec" } else { "codex" }
            $found.Add(("PID={0} ({1})" -f $p.ProcessId, $kind))
        } elseif ($IaName -eq "opencode") {
            if ($name -notmatch '^opencode') { continue }
            if ($cmd -match '(?i)\brun\b') {
                $found.Add(("PID={0} (run)" -f $p.ProcessId))
            }
        }
    }
    return ,$found
}

function Get-BrancheJournal([string]$GitExe, [string]$IaName) {
    # Branche en cours de l'IA : ligne la plus recente de sa section dans IA/JOURNAL.md dont la branche existe.
    $titre = switch ($IaName) {
        "claude"   { '(?m)^## Claude Code\s*$' }
        "codex"    { '(?m)^## Codex\s*$' }
        "opencode" { '(?m)^## OpenCode' }
        default    { $null }
    }
    if (-not $titre) { return $null }
    $sources = New-Object System.Collections.Generic.List[string]
    try {
        $sources.Add(((& $GitExe -C $RepoPath show origin/master:IA/JOURNAL.md 2>$null) -join "`n"))
    } catch {}
    # Journaux plus recents ecrits sur les branches des IA (worktrees locaux)
    try {
        $wtLines = & $GitExe -C $RepoPath worktree list --porcelain 2>$null
        foreach ($l in $wtLines) {
            if ($l -like 'worktree *') {
                $jp = Join-Path ($l.Substring(9).Trim()) "IA\JOURNAL.md"
                if (Test-Path $jp) {
                    try { $sources.Add([IO.File]::ReadAllText($jp, [Text.Encoding]::UTF8)) } catch {}
                }
            }
        }
    } catch {}
    $candidats = New-Object System.Collections.Generic.List[object]
    foreach ($j in $sources) {
        if ([string]::IsNullOrEmpty($j)) { continue }
        $m = [regex]::Match($j, $titre)
        if (-not $m.Success) { continue }
        $rest = $j.Substring($m.Index + $m.Length)
        $next = [regex]::Match($rest, '(?m)^## ')
        if ($next.Success) { $rest = $rest.Substring(0, $next.Index) }
        foreach ($line in ($rest -split "\r?\n")) {
            if ($line -notmatch '^\s*-\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})') { continue }
            $stamp = $Matches[1]
            $cols = $line -split '\|'
            if ($cols.Count -lt 3) { continue }
            $br = $cols[2].Trim().Trim([char]0x60).Trim()
            if ($br -notmatch '^[A-Za-z0-9._\-/]+$' -or $br -eq 'master') { continue }
            $candidats.Add([PSCustomObject]@{ Stamp = $stamp; Branch = $br })
        }
    }
    foreach ($c in ($candidats | Sort-Object Stamp -Descending)) {
        & $GitExe -C $RepoPath rev-parse --verify --quiet ("refs/heads/" + $c.Branch) 2>$null | Out-Null
        $local = ($LASTEXITCODE -eq 0)
        & $GitExe -C $RepoPath rev-parse --verify --quiet ("refs/remotes/origin/" + $c.Branch) 2>$null | Out-Null
        $remote = ($LASTEXITCODE -eq 0)
        if ($local -or $remote) {
            return [PSCustomObject]@{ Branch = $c.Branch; Local = $local; Remote = $remote }
        }
    }
    return $null
}

function Set-BrancheWorktree([string]$GitExe, [string]$WtPath, [string]$IaName) {
    $info = Get-BrancheJournal $GitExe $IaName
    if (-not $info) {
        Write-Log $IaName "Aucune branche en cours trouvee dans IA/JOURNAL.md : le worktree reste sur son etat actuel."
        return
    }
    $br = $info.Branch
    $current = (& $GitExe -C $WtPath rev-parse --abbrev-ref HEAD 2>$null)
    if ($current -eq $br) {
        Write-Log $IaName "Worktree deja sur la branche en cours $br."
        return
    }
    $dirty = (& $GitExe -C $WtPath status --porcelain 2>$null)
    if (-not [string]::IsNullOrWhiteSpace(($dirty -join ""))) {
        Write-Log $IaName "Worktree modifie localement : pas de changement de branche vers $br (travail conserve)."
        return
    }
    if ($info.Local) {
        $out = & $GitExe -C $WtPath checkout $br 2>&1
    } else {
        $out = & $GitExe -C $WtPath checkout -b $br --track ("origin/" + $br) 2>&1
    }
    if ($LASTEXITCODE -eq 0) {
        Write-Log $IaName "Worktree place sur la branche en cours $br (lue dans IA/JOURNAL.md)."
    } else {
        $d = & $GitExe -C $WtPath checkout --detach $br 2>&1
        if ($LASTEXITCODE -ne 0) { $d = & $GitExe -C $WtPath checkout --detach ("origin/" + $br) 2>&1 }
        if ($LASTEXITCODE -eq 0) {
            Write-Log $IaName "Branche $br deja utilisee par un autre worktree : checkout detache sur $br."
        } else {
            Write-Log $IaName ("Impossible de passer sur " + $br + " : " + (($out | ForEach-Object { "$_" }) -join " "))
        }
    }
}

function Invoke-Worker([string]$IaName) {
    $git = Resolve-GitExe
    if (-not $git) {
        Write-Log $IaName "ERREUR : git.exe introuvable, arret du worker."
        exit 1
    }

    $prompt = "Relis TRES attentivement IA/INSTRUCTIONS.md, IA/$IaName.md et IA/JOURNAL.md sur origin/master (git fetch origin). Applique les nouvelles consignes, reprends ta tache la ou ton journal s'est arrete, et mets a jour IA/JOURNAL.md."
    Write-Log $IaName "Worker demarre (PID=$PID)."

    while ($true) {
        if (Test-ToutFini $git) {
            Write-Log $IaName "TOUT FINI detecte dans IA/JOURNAL.md (origin/master). Arret propre du worker."
            break
        }
        # Mode releve : ne jamais lancer de worker headless si une session de cette IA tourne deja.
        $sessions = Get-SessionsIa $IaName
        if ($sessions.Count -gt 0) {
            Write-Log $IaName ("Mode releve : session " + $IaName + " deja en cours [" + ($sessions -join "; ") + "]. Aucun lancement, nouvelle verification dans 2 min.")
            Start-Sleep -Seconds 120
            continue
        }
        Write-Log $IaName "Mode releve : aucune session $IaName en cours. Reprise autorisee."


        # Cas special OpenCode : sonde une fois par heure tant que le credit DeepSeek est epuise
        if ($IaName -eq "opencode") {
            $ocExe = Resolve-OpenCodeExe
            if (-not $ocExe) {
                Write-Log $IaName "opencode-cli.exe introuvable. Nouvelle verification dans 60 min."
                Start-Sleep -Seconds 3600
                continue
            }
            Write-Log $IaName "Test de disponibilite OpenCode (DeepSeek)..."
            $probeOut = ""
            $probeOk = $false
            try {
                $psi = New-Object System.Diagnostics.ProcessStartInfo
                $psi.FileName = $ocExe
                $psi.Arguments = 'run -m unaligned/deepseek-v4.1-flash-1214 "Reponds juste OK"'
                $psi.WorkingDirectory = $RepoPath
                $psi.RedirectStandardOutput = $true
                $psi.RedirectStandardError = $true
                $psi.UseShellExecute = $false
                $psi.CreateNoWindow = $true
                $proc = [System.Diagnostics.Process]::Start($psi)
                $finished = $proc.WaitForExit(60000)
                if (-not $finished) {
                    try { $proc.Kill() } catch {}
                    $probeOut = "timeout 60s"
                } else {
                    $probeOut = ($proc.StandardOutput.ReadToEnd() + "`n" + $proc.StandardError.ReadToEnd())
                    if ($proc.ExitCode -eq 0 -and -not (Test-RateLimitOutput $probeOut) -and $probeOut -match '(?i)OK') {
                        $probeOk = $true
                    }
                }
            } catch {
                $probeOut = $_.Exception.Message
            }
            if (-not $probeOk) {
                $snippet = (($probeOut -split "`r?`n") | Where-Object { $_ -ne "" } | Select-Object -Last 3) -join " | "
                Write-Log $IaName "OpenCode indisponible ($snippet). Nouvelle sonde dans 60 min."
                Start-Sleep -Seconds 3600
                continue
            }
            Write-Log $IaName "OpenCode repond ! Lancement de la session de travail."
        }

        $wtPath = Ensure-Worktree $git $IaName
        Set-BrancheWorktree $git $wtPath $IaName
        $tailLines = New-Object System.Collections.Generic.List[string]
        $exitCode = 1

        try {
            Push-Location $wtPath
            Write-Log $IaName "Lancement session non interactive dans $wtPath ..."
            if ($IaName -eq "claude") {
                $exe = Resolve-ClaudeExe
                if (-not $exe) { throw "claude.exe introuvable" }
                & $exe -p $prompt --model claude-opus-5-6 --effort xhigh --permission-mode bypassPermissions 2>&1 | ForEach-Object {
                    $line = "$_"
                    Write-Log $IaName $line
                    $tailLines.Add($line)
                    if ($tailLines.Count -gt 60) { $tailLines.RemoveAt(0) }
                }
                $exitCode = $LASTEXITCODE
            } elseif ($IaName -eq "codex") {
                $exe = Resolve-CodexExe
                if (-not $exe) { throw "codex.exe introuvable" }
                $prompt | & $exe exec --dangerously-bypass-approvals-and-sandbox -m gpt-6.3-astra -C $wtPath - 2>&1 | ForEach-Object {
                    $line = "$_"
                    Write-Log $IaName $line
                    $tailLines.Add($line)
                    if ($tailLines.Count -gt 60) { $tailLines.RemoveAt(0) }
                }
                $exitCode = $LASTEXITCODE
            } elseif ($IaName -eq "opencode") {
                $exe = Resolve-OpenCodeExe
                if (-not $exe) { throw "opencode-cli.exe introuvable" }
                & $exe run -m unaligned/deepseek-v4.1-flash-1214 $prompt 2>&1 | ForEach-Object {
                    $line = "$_"
                    Write-Log $IaName $line
                    $tailLines.Add($line)
                    if ($tailLines.Count -gt 60) { $tailLines.RemoveAt(0) }
                }
                $exitCode = $LASTEXITCODE
            }
        } catch {
            Write-Log $IaName ("Exception lancement : " + $_.Exception.Message)
            $tailLines.Add($_.Exception.Message)
            $exitCode = 1
        } finally {
            Pop-Location
        }

        if (Test-ToutFini $git) {
            Write-Log $IaName "TOUT FINI detecte apres la session. Arret propre."
            break
        }

        $tailText = $tailLines -join "`n"
        if (Test-RateLimitOutput $tailText) {
            Write-Log $IaName "Limite d'usage ou quota detecte (code=$exitCode). Pause de 20 minutes avant relance."
            Start-Sleep -Seconds 1200
        } else {
            Write-Log $IaName "Session terminee (code=$exitCode). Relance dans 30 secondes."
            Start-Sleep -Seconds 30
        }
    }
}

# --- Routage des modes ---
if ($Stop)     { Invoke-StopSupervisor; exit 0 }
if ($SelfTest) { Invoke-SelfTest; exit 0 }
if ($Monitor)  { Invoke-Monitor; exit 0 }
if ($Worker)   { Invoke-Worker $Worker; exit 0 }

# --- Mode Maitre : verrou d'instance unique ---
if (Test-Path $PidFile) {
    $oldPid = (Get-Content -Path $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($oldPid -match '^\d+$') {
        $existing = Get-Process -Id ([int]$oldPid) -ErrorAction SilentlyContinue
        if ($existing) {
            Write-Output "Superviseur deja en cours d'execution (PID=$oldPid). Annulation."
            exit 0
        }
    }
}

$lockStream = $null
try {
    $lockStream = [System.IO.File]::Open($LockFile, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
} catch {
    Write-Output "Verrou actif ($LockFile) : une autre instance tourne deja."
    exit 0
}

try {
    [System.IO.File]::WriteAllText($PidFile, "$PID", (New-Object System.Text.UTF8Encoding $false))
    $git = Resolve-GitExe
    if (-not $git) { throw "git.exe introuvable" }

    Write-Log "superviseur" "Demarrage du superviseur maitre (PID=$PID, repo=$RepoPath)."

    $psExe = "C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe"
    $scriptPath = $PSCommandPath
    $workers = @{}

    function Start-IaWorker([string]$IaName) {
        $args = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $scriptPath, "-Worker", $IaName, "-RepoPath", $RepoPath)
        $p = Start-Process -FilePath $psExe -ArgumentList $args -WindowStyle Hidden -PassThru
        $workers[$IaName] = $p.Id
        Write-Log "superviseur" "Worker $IaName lance (PID=$($p.Id))."
    }

    function Save-Pids {
        $obj = [PSCustomObject]@{
            master  = $PID
            started = (Get-Date).ToString("o")
            workers = $workers
        }
        $json = $obj | ConvertTo-Json -Depth 3
        [System.IO.File]::WriteAllText($PidsJson, $json, (New-Object System.Text.UTF8Encoding $false))
    }

    foreach ($ia in @("claude", "codex", "opencode")) {
        Start-IaWorker $ia
    }
    Save-Pids

    if (-not $NoWindow) {
        $wt = Get-Command wt.exe -ErrorAction SilentlyContinue
        if ($wt) {
            try {
                Start-Process -FilePath $wt.Source -ArgumentList @("--title", "Superviseur IA", $psExe, "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", $scriptPath, "-Monitor", "-RepoPath", $RepoPath) | Out-Null
                Write-Log "superviseur" "Fenetre Windows Terminal 'Superviseur IA' ouverte."
            } catch {
                Write-Log "superviseur" ("Impossible d'ouvrir Windows Terminal : " + $_.Exception.Message)
            }
        } else {
            Write-Log "superviseur" "wt.exe introuvable : mode visible ignore."
        }
    }

    while ($true) {
        Start-Sleep -Seconds 30
        $toutFini = Test-ToutFini $git
        $aliveCount = 0
        foreach ($ia in @("claude", "codex", "opencode")) {
            $wpid = $workers[$ia]
            $proc = if ($wpid) { Get-Process -Id $wpid -ErrorAction SilentlyContinue } else { $null }
            if ($proc) {
                $aliveCount++
            } elseif (-not $toutFini) {
                Write-Log "superviseur" "Worker $ia arrete (ancien PID=$wpid) alors que TOUT FINI n'est pas present. Relance."
                Start-IaWorker $ia
                Save-Pids
                $aliveCount++
            }
        }
        if ($toutFini -and $aliveCount -eq 0) {
            Write-Log "superviseur" "TOUT FINI confirme et tous les workers arretes. Arret propre du superviseur."
            break
        }
    }
} finally {
    if ($lockStream) { $lockStream.Close() }
    Remove-Item -Force -ErrorAction SilentlyContinue $LockFile, $PidFile, $PidsJson
}
