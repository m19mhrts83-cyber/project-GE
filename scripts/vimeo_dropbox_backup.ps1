<#
.SYNOPSIS
  Vimeo の動画を、手元の PC の指定フォルダ（運営の Dropbox の中を想定）へ保存する。インストール不要。

.DESCRIPTION
  Windows に最初から入っている PowerShell だけで動く（Windows PowerShell 5.1 / PowerShell 7）。
  動画の持ち主が作った「読み取り専用のアクセストークン」（public / private / video_files）を使う。

  やること:
    estimate … 動画の一覧を取り、本数と合計容量を数えるだけ（ダウンロードしない）
    try1     … 1本だけ保存して試す
    all      … 残りを全部保存する。止まっても、もう一度同じ操作で続きから
    summary  … 済み・未了・失敗の本数と容量を見る（Vimeo には接続しない）

  トークンは実行のたびに画面に出ない入力で聞く（環境変数 VIMEO_ACCESS_TOKEN があればそれを使う）。
  トークンはファイルにもログにも書かない。通信先は Vimeo（api.vimeo.com と Vimeo のダウンロード用リンク）だけ。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\vimeo_dropbox_backup.ps1 -Mode estimate -Dest "C:\Users\you\Dropbox\Vimeo退避"
#>
param(
    [ValidateSet('estimate', 'try1', 'all', 'summary')]
    [string]$Mode = 'estimate',
    [string]$Dest = '',
    [int]$Limit = 0,
    [double]$MaxGB = 0
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

$ApiBase = 'https://api.vimeo.com'
# テスト専用: 手元の偽 API（127.0.0.1）にだけ向け替えられる。ほかの宛先には向かない
if ($env:VIMEO_API_BASE_FOR_TEST -and $env:VIMEO_API_BASE_FOR_TEST -match '^http://127\.0\.0\.1:\d+$') {
    $ApiBase = $env:VIMEO_API_BASE_FOR_TEST
}
$Fast = [bool]$env:VIMEO_BACKUP_TEST_NO_WAIT
$Fields = 'uri,name,duration,created_time,modified_time,privacy.view,parent_folder.name,download'
$MarginBytes = [int64]5 * 1024 * 1024 * 1024

try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
Add-Type -AssemblyName System.Net.Http
# 出力を別のプログラムやファイルへ渡す時だけ UTF-8 にする（画面に出す時は Windows がそのまま日本語を出す）
try { if ([Console]::IsOutputRedirected) { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } } catch { }

function Write-Utf8File([string]$Path, [string]$Text) {
    $tmp = "$Path.tmp"
    [IO.File]::WriteAllText($tmp, $Text, (New-Object Text.UTF8Encoding($false)))
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force }
    Move-Item -LiteralPath $tmp -Destination $Path
}

function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    return ([IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json)
}

function Format-Bytes([double]$n) {
    foreach ($u in @('B', 'KB', 'MB', 'GB', 'TB')) {
        if ($n -lt 1024 -or $u -eq 'TB') {
            if ($u -eq 'B') { return ('{0}B' -f [int64]$n) }
            return ('{0:N1}{1}' -f $n, $u)
        }
        $n = $n / 1024
    }
}

function Get-Prop($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    $p = $obj.PSObject.Properties[$name]
    if ($null -eq $p) { return $null }
    return $p.Value
}

# ------------------------------------------------------------ 名前・選び方（Python 版と同じ規則）

function Get-VideoId($video) {
    return ([string](Get-Prop $video 'uri')).TrimEnd('/').Split('/')[-1]
}

function Get-SafeName([string]$name, [int]$max = 80) {
    $s = [regex]::Replace([string]$name, '[\\/:*?"<>|\x00-\x1f]+', '_')
    $s = [regex]::Replace($s.Trim().Trim('.'), '\s+', ' ')
    if ($s.Length -gt $max) { $s = $s.Substring(0, $max).TrimEnd() }
    if (-not $s) { $s = 'untitled' }
    if ($s -match '^(CON|PRN|AUX|NUL|COM\d|LPT\d)$') { $s = "_$s" }
    return $s
}

function Select-Download($video) {
    $items = @(@(Get-Prop $video 'download') | Where-Object { $_ -and (Get-Prop $_ 'link') })
    if ($items.Count -eq 0) { return $null }
    foreach ($d in $items) {
        if ((Get-Prop $d 'rendition') -eq 'source' -or (Get-Prop $d 'quality') -eq 'source') { return $d }
    }
    return ($items | Sort-Object -Property @{ Expression = { [int64](Get-Prop $_ 'size') } }, @{ Expression = { [int](Get-Prop $_ 'width') } } -Descending | Select-Object -First 1)
}

function Get-Extension($d) {
    $t = [string](Get-Prop $d 'type')
    $map = @{ 'mp4' = 'mp4'; 'quicktime' = 'mov'; 'x-matroska' = 'mkv'; 'webm' = 'webm'; 'x-msvideo' = 'avi' }
    if ($t.Contains('/')) {
        $sub = $t.Split('/')[-1].ToLower()
        if ($map.ContainsKey($sub)) { return $map[$sub] }
    }
    try {
        $ext = [IO.Path]::GetExtension(([Uri][string](Get-Prop $d 'link')).AbsolutePath).TrimStart('.').ToLower()
        if ($ext -and $ext.Length -le 5) { return $ext }
    } catch { }
    return 'mp4'
}

function Get-RelPath($video, $d) {
    $folder = Get-SafeName ([string](Get-Prop (Get-Prop $video 'parent_folder') 'name')) 60
    $file = '{0}_{1}.{2}' -f (Get-VideoId $video), (Get-SafeName ([string](Get-Prop $video 'name'))), (Get-Extension $d)
    if ($folder -and $folder -ne 'untitled') { return "$folder/$file" }
    return $file
}

function Get-Rendition($d) {
    $r = Get-Prop $d 'rendition'
    if (-not $r) { $r = Get-Prop $d 'quality' }
    return $r
}

# ------------------------------------------------------------ トークン・通信

function Get-Token {
    if ($env:VIMEO_ACCESS_TOKEN) { return $env:VIMEO_ACCESS_TOKEN }
    $sec = Read-Host -Prompt 'Vimeo のアクセストークンを貼り付けて Enter（画面には出ません）' -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $t = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    if (-not $t) { throw 'トークンが空です' }
    return $t.Trim()
}

function Wait-Seconds([double]$sec) {
    if ($Fast) { return }
    Start-Sleep -Seconds ([int][Math]::Ceiling($sec))
}

$script:ApiClient = $null
$script:DlClient = $null
$script:Token = $null

function Invoke-VimeoApi([string]$PathOrUrl, [string]$Query = '') {
    if ($PathOrUrl.StartsWith('http')) { $url = $PathOrUrl } else { $url = $ApiBase + $PathOrUrl }
    if ($Query) { if ($url.Contains('?')) { $url += "&$Query" } else { $url += "?$Query" } }
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        $req = New-Object Net.Http.HttpRequestMessage([Net.Http.HttpMethod]::Get, $url)
        $req.Headers.TryAddWithoutValidation('Authorization', "bearer $($script:Token)") | Out-Null
        $req.Headers.TryAddWithoutValidation('Accept', 'application/vnd.vimeo.*+json;version=3.4') | Out-Null
        $res = $script:ApiClient.SendAsync($req).GetAwaiter().GetResult()
        $code = [int]$res.StatusCode
        $bytes = $res.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
        if ($code -eq 429 -or $code -ge 500) {
            $wait = 60 * ($attempt + 1)
            if ($res.Headers.RetryAfter -and $res.Headers.RetryAfter.Delta) { $wait = $res.Headers.RetryAfter.Delta.TotalSeconds }
            Write-Host ("  Vimeo が混んでいます（{0}）。{1}秒待って再試行します" -f $code, [int]$wait)
            Wait-Seconds ([Math]::Min($wait, 300))
            continue
        }
        if ($code -eq 401) { throw 'トークンが正しくないか、削除されています（401）。木村さんに作り直していただくか、貼り付け直してください' }
        if ($code -eq 403) { throw 'このトークンでは動画ファイルを取り出せません（403）。範囲（Private・Video Files）かプランが足りない可能性があります。松野へご相談ください' }
        if ($code -ge 400) { throw ("Vimeo の応答 {0}: {1}" -f $code, $url.Split('?')[0]) }
        $rem = $null; $reset = $null
        $vals = $null
        if ($res.Headers.TryGetValues('X-RateLimit-Remaining', [ref]$vals)) { $rem = [int](@($vals)[0]) }
        if ($res.Headers.TryGetValues('X-RateLimit-Reset', [ref]$vals)) { $reset = [string](@($vals)[0]) }
        if ($null -ne $rem -and $rem -le 3 -and $reset) {
            try {
                $w = ([DateTimeOffset]::Parse($reset) - [DateTimeOffset]::UtcNow).TotalSeconds + 1
                Write-Host ("  Vimeo の回数制限が近いので {0}秒待ちます" -f [int][Math]::Max($w, 1))
                Wait-Seconds ([Math]::Min([Math]::Max($w, 1), 900))
            } catch { }
        }
        $text = [Text.Encoding]::UTF8.GetString($bytes)
        if (-not $text) { return $null }
        return ($text | ConvertFrom-Json)
    }
    throw ("Vimeo の再試行の上限: {0}" -f $url.Split('?')[0])
}

function Get-AllVideos {
    $list = New-Object System.Collections.ArrayList
    $page = '/me/videos'
    $query = "per_page=100&sort=date&direction=asc&fields=$([Uri]::EscapeDataString($Fields))"
    while ($page) {
        $data = Invoke-VimeoApi $page $query
        $query = ''
        foreach ($v in @(Get-Prop $data 'data')) { if ($v) { [void]$list.Add($v) } }
        $page = Get-Prop (Get-Prop $data 'paging') 'next'
        Write-Host ("  一覧 {0}本まで取得" -f $list.Count)
    }
    return $list
}

function Save-File([string]$Url, [string]$Part, [int64]$Offset) {
    $req = New-Object Net.Http.HttpRequestMessage([Net.Http.HttpMethod]::Get, $Url)
    if ($Offset -gt 0) {
        $req.Headers.Range = New-Object Net.Http.Headers.RangeHeaderValue -ArgumentList $Offset, $null
    }
    $res = $script:DlClient.SendAsync($req, [Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
    $code = [int]$res.StatusCode
    if ($code -ne 200 -and $code -ne 206) { throw "ダウンロードの応答 $code" }
    $append = ($Offset -gt 0 -and $code -eq 206)
    if ($append) { $mode = [IO.FileMode]::Append } else { $mode = [IO.FileMode]::Create }
    $in = $res.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
    $out = New-Object IO.FileStream($Part, $mode, [IO.FileAccess]::Write)
    try { $in.CopyTo($out, 1048576) } finally { $out.Dispose(); $in.Dispose(); $res.Dispose() }
    return (Get-Item -LiteralPath $Part).Length
}

function Get-DiskFree([string]$Path) {
    if ($env:VIMEO_TEST_DISK_FREE) { return [int64]$env:VIMEO_TEST_DISK_FREE }
    $root = [IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $Path).Path)
    return (New-Object IO.DriveInfo($root)).AvailableFreeSpace
}

# ------------------------------------------------------------ 記録

function Get-Now { return (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz') }

function Read-State([string]$MetaDir) {
    $h = @{}
    $j = Read-JsonFile (Join-Path $MetaDir 'state.json')
    if ($j -and (Get-Prop $j 'videos')) {
        foreach ($p in $j.videos.PSObject.Properties) { $h[$p.Name] = $p.Value }
    }
    return $h
}

function Write-State([string]$MetaDir, [hashtable]$State) {
    $doc = [ordered]@{ videos = $State }
    Write-Utf8File (Join-Path $MetaDir 'state.json') ($doc | ConvertTo-Json -Depth 6)
}

function New-Record([string]$status, [hashtable]$extra) {
    $r = [ordered]@{ status = $status; at = (Get-Now) }
    foreach ($k in $extra.Keys) { $r[$k] = $extra[$k] }
    return [pscustomobject]$r
}

# ------------------------------------------------------------ 各モード

function Invoke-Estimate([string]$MetaDir) {
    $videos = Get-AllVideos
    $rows = New-Object System.Collections.ArrayList
    foreach ($v in $videos) {
        $d = Select-Download $v
        $size = 0; $rel = $null
        if ($d) { $size = [int64](Get-Prop $d 'size'); $rel = Get-RelPath $v $d }
        [void]$rows.Add([ordered]@{
            id = (Get-VideoId $v); name = (Get-Prop $v 'name'); folder = (Get-Prop (Get-Prop $v 'parent_folder') 'name')
            duration_sec = (Get-Prop $v 'duration'); created_time = (Get-Prop $v 'created_time')
            privacy = (Get-Prop (Get-Prop $v 'privacy') 'view'); downloadable = [bool]$d
            rendition = $(if ($d) { Get-Rendition $d } else { $null }); size = $size; relpath = $rel
        })
    }
    $ok = @($rows | Where-Object { $_.downloadable })
    $total = [int64]0; foreach ($r in $ok) { $total += [int64]$r.size }
    $dur = [int64]0; foreach ($r in $rows) { if ($r.duration_sec) { $dur += [int64]$r.duration_sec } }
    $src = @($ok | Where-Object { $_.rendition -eq 'source' }).Count
    $summary = [ordered]@{
        videos = $rows.Count; downloadable = $ok.Count; no_download_link = ($rows.Count - $ok.Count)
        source_files = $src; total_bytes = $total; total_duration_sec = $dur
    }
    $doc = [ordered]@{ fetched_at = (Get-Now); summary = $summary; videos = $rows }
    Write-Utf8File (Join-Path $MetaDir 'inventory.json') ($doc | ConvertTo-Json -Depth 6)
    Write-Host ''
    Write-Host ("動画 {0}本（保存できる {1}本・うち元ファイル {2}本・保存できない {3}本）" -f $summary.videos, $summary.downloadable, $src, $summary.no_download_link)
    Write-Host ("合計容量 {0}・合計時間 {1:N1}時間" -f (Format-Bytes $total), ($dur / 3600))
    Write-Host ("保存先の空き {0}（この PC のディスク）" -f (Format-Bytes (Get-DiskFree $Dest)))
    if ($rows.Count -gt 0 -and $ok.Count -eq 0) {
        Write-Host '※ 1本も保存できません。プランかトークンの範囲（Video Files）が足りない可能性があります。松野へご相談ください'
    }
}

function Invoke-Download([string]$MetaDir, [int]$MaxCount, [int64]$MaxBytes, [bool]$OneTry = $false) {
    $inv = Read-JsonFile (Join-Path $MetaDir 'inventory.json')
    if (-not $inv -or @(Get-Prop $inv 'videos').Count -eq 0) { throw '先に -Mode estimate を実行して一覧を作ってください' }
    $state = Read-State $MetaDir
    $n = @{ downloaded = 0; skipped = 0; failed = 0; nolink = 0; bytes = [int64]0; tried = 0 }
    foreach ($row in @($inv.videos)) {
        $id = [string]$row.id
        $rec = $null; if ($state.ContainsKey($id)) { $rec = $state[$id] }
        if ($rec -and (Get-Prop $rec 'status') -eq 'done' -and (Test-Path -LiteralPath (Join-Path $Dest ([string](Get-Prop $rec 'relpath'))))) {
            $n.skipped++; continue
        }
        if ($MaxCount -gt 0 -and $n.downloaded -ge $MaxCount) { break }
        if ($OneTry -and $n.tried -ge 1) { break }   # 「1本だけ試す」は成否にかかわらず1本で止める
        if ($MaxBytes -gt 0 -and ($n.bytes + [int64]$row.size) -gt $MaxBytes) { Write-Host '今回の上限容量に達したので止めます'; break }
        if (((Get-DiskFree $Dest) - [int64]$row.size) -lt $MarginBytes) {
            Write-Host '保存先の空きが足りないので止めます。Dropbox で保存済みの分を「オンラインのみ」にしてから、もう一度同じ操作をしてください'
            break
        }
        $n.tried++
        try {
            $video = Invoke-VimeoApi "/videos/$id" "fields=$([Uri]::EscapeDataString($Fields))"
        } catch {
            $state[$id] = New-Record 'failed' @{ name = $row.name; error = [string]$_.Exception.Message }
            $n.failed++; Write-State $MetaDir $state; continue
        }
        $d = Select-Download $video
        if (-not $d) {
            $state[$id] = New-Record 'no_link' @{ name = $row.name }
            $n.nolink++; $n.tried--; Write-State $MetaDir $state; continue   # 保存できない動画は「試した1本」に数えない
        }
        $rel = $null; if ($rec) { $rel = Get-Prop $rec 'relpath' }
        if (-not $rel) { $rel = Get-RelPath $video $d }
        $final = Join-Path $Dest $rel
        $dir = Split-Path -Parent $final
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        $part = "$final.part"
        $expected = [int64](Get-Prop $d 'size')
        $offset = [int64]0; if (Test-Path -LiteralPath $part) { $offset = (Get-Item -LiteralPath $part).Length }
        Write-Host ("[{0}] {1} … {2}（{3}）" -f $id, $row.name, (Format-Bytes $expected), (Get-Rendition $d))
        try {
            $got = Save-File ([string](Get-Prop $d 'link')) $part $offset
            if ($expected -gt 0 -and $got -ne $expected) { throw "大きさが合いません（$got / $expected）" }
            if (Test-Path -LiteralPath $final) { Remove-Item -LiteralPath $final -Force }
            Move-Item -LiteralPath $part -Destination $final
        } catch {
            $msg = [string]$_.Exception.Message; if ($msg.Length -gt 200) { $msg = $msg.Substring(0, 200) }
            $state[$id] = New-Record 'failed' @{ name = $row.name; relpath = $rel; error = $msg }
            $n.failed++; Write-State $MetaDir $state
            Write-Host "  失敗: $msg（もう一度同じ操作をすると続きから再開します）"
            continue
        }
        $state[$id] = New-Record 'done' @{ name = $row.name; relpath = $rel; size = $got; rendition = (Get-Rendition $d) }
        $n.downloaded++; $n.bytes += $got
        Write-State $MetaDir $state
    }
    Write-Host ''
    Write-Host ("今回: 保存 {0}本（{1}）・保存済みで飛ばした {2}本・失敗 {3}本・保存できない {4}本" -f $n.downloaded, (Format-Bytes $n.bytes), $n.skipped, $n.failed, $n.nolink)
}

function Show-Summary([string]$MetaDir) {
    $inv = Read-JsonFile (Join-Path $MetaDir 'inventory.json')
    $state = Read-State $MetaDir
    $c = @{ done = 0; pending = 0; failed = 0; no_link = 0 }
    $doneBytes = [int64]0; $total = [int64]0
    if ($inv) {
        foreach ($row in @($inv.videos)) {
            if ($row.downloadable) { $total += [int64]$row.size }
            $s = 'pending'
            if ($state.ContainsKey([string]$row.id)) { $s = [string](Get-Prop $state[[string]$row.id] 'status') }
            $c[$s] = [int]$c[$s] + 1
            if ($s -eq 'done') { $doneBytes += [int64](Get-Prop $state[[string]$row.id] 'size') }
        }
        $all = @($inv.videos).Count
    } else { $all = 0 }
    Write-Host ("全{0}本: 済み {1}・未了 {2}・失敗 {3}・保存できない {4}／容量 {5} / {6}" -f $all, $c.done, $c.pending, $c.failed, $c.no_link, (Format-Bytes $doneBytes), (Format-Bytes $total))
}

# ------------------------------------------------------------ 本体

if (-not $Dest) { $Dest = Read-Host -Prompt '保存先のフォルダ（運営の Dropbox の中）を入力して Enter' }
$Dest = $Dest.Trim().Trim('"')
if (-not $Dest) { throw '保存先が空です' }
if (-not (Test-Path -LiteralPath $Dest)) { New-Item -ItemType Directory -Path $Dest -Force | Out-Null }
$Dest = (Resolve-Path -LiteralPath $Dest).Path
$MetaDir = Join-Path $Dest '_meta'
if (-not (Test-Path -LiteralPath $MetaDir)) { New-Item -ItemType Directory -Path $MetaDir -Force | Out-Null }

if ($Mode -eq 'summary') { Show-Summary $MetaDir; exit 0 }

$script:Token = Get-Token
$script:ApiClient = New-Object Net.Http.HttpClient
$script:ApiClient.Timeout = [TimeSpan]::FromSeconds(60)
$script:DlClient = New-Object Net.Http.HttpClient   # ダウンロード用。トークンは付けない
$script:DlClient.Timeout = [TimeSpan]::FromHours(6)
try {
    switch ($Mode) {
        'estimate' { Invoke-Estimate $MetaDir }
        'try1' { Invoke-Download $MetaDir 1 0 $true }
        'all' {
            $mb = [int64]0; if ($MaxGB -gt 0) { $mb = [int64]($MaxGB * 1024 * 1024 * 1024) }
            Invoke-Download $MetaDir $Limit $mb
        }
    }
    Show-Summary $MetaDir
} finally {
    $script:Token = $null
    $script:ApiClient.Dispose(); $script:DlClient.Dispose()
}
