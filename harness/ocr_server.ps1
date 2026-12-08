# Horizon 的 OCR 小服務：用 Windows 內建的文字識別（Windows.Media.Ocr，不用裝套件、不連網）。
# 常駐一個進程，從 stdin 一行讀一個請求 {"path": 圖片路徑, "lang": "zh-Hant-TW"}，
# 往 stdout 一行回一個結果 {"ok": true, "w": 寬, "h": 高, "words": [{"t": 文字, "x", "y", "w", "h", "line": 整行文字, "li": 行號}]}（像素座標）。
$ErrorActionPreference = "Stop"
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    [void]$task.Wait(-1)
    $task.Result
}
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$engines = @{}
[Console]::Out.WriteLine('{"ready": true}')
[Console]::Out.Flush()
while ($null -ne ($line = [Console]::In.ReadLine())) {
    try {
        $req = $line | ConvertFrom-Json
        $lang = if ($req.lang) { $req.lang } else { "zh-Hant-TW" }
        if (-not $engines.ContainsKey($lang)) {
            $engines[$lang] = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($lang))
        }
        $engine = $engines[$lang]
        if (-not $engine) { throw "系統沒有 $lang 的文字識別語言包" }
        $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($req.path)) ([Windows.Storage.StorageFile])
        $stream = Wait-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        try {
            $dec = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp = Wait-Op ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $res = Wait-Op ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        } finally { $stream.Dispose() }
        $words = New-Object System.Collections.ArrayList
        $li = 0
        foreach ($l in $res.Lines) {
            foreach ($w in $l.Words) {
                $r = $w.BoundingRect
                [void]$words.Add(@{ t = $w.Text; x = [int]$r.X; y = [int]$r.Y; w = [int]$r.Width; h = [int]$r.Height; line = $l.Text; li = $li })
            }
            $li++
        }
        $out = @{ ok = $true; w = $bmp.PixelWidth; h = $bmp.PixelHeight; words = $words }
        [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress -Depth 4))
    } catch {
        [Console]::Out.WriteLine((@{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress))
    }
    [Console]::Out.Flush()
}
