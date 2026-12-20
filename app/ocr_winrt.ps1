param(
    [Parameter(Mandatory=$true)][string]$ImagePath,
    [Parameter(Mandatory=$false)][string]$Lang = "ja",
    [Parameter(Mandatory=$false)][string]$Json = "0"
)

# Windows 内置 OCR（WinRT）子进程封装：由 Python 调用，输出识别文本到 stdout。
# 仅依赖系统自带能力，无需打包离线模型。

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

# 把 WinRT IAsyncOperation 转成可等待的 Task
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]

function Await-Operation($Operation, $ResultType) {
    try {
        $task = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
        $task.Wait()
        return $task.Result
    } catch {
        $inner = $_.Exception.InnerException
        if ($null -ne $inner) { Write-Error $inner.Message } else { Write-Error $_.Exception.Message }
        throw
    }
}

[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.FileAccessMode, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null

$langObj = [Windows.Globalization.Language]::new($Lang)
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
if ($null -eq $engine) {
    Write-Output "__OCR_UNAVAILABLE__"
    exit 2
}

$file = Await-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Await-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$result = Await-Operation ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$stream.Dispose()

if ($Json -eq "1") {
    # 逐行输出文字 + 坐标（供「自动找文字」定位对话框用）
    $items = @()
    foreach ($line in $result.Lines) {
        $minX = [double]::MaxValue; $minY = [double]::MaxValue
        $maxX = 0.0; $maxY = 0.0
        foreach ($wd in $line.Words) {
            $rc = $wd.BoundingRect
            if ($rc.X -lt $minX) { $minX = $rc.X }
            if ($rc.Y -lt $minY) { $minY = $rc.Y }
            if (($rc.X + $rc.Width) -gt $maxX) { $maxX = $rc.X + $rc.Width }
            if (($rc.Y + $rc.Height) -gt $maxY) { $maxY = $rc.Y + $rc.Height }
        }
        if ($maxX -le 0 -or $maxY -le 0) { continue }
        $items += [pscustomobject]@{
            t = $line.Text
            x = [math]::Round($minX, 1)
            y = [math]::Round($minY, 1)
            w = [math]::Round(($maxX - $minX), 1)
            h = [math]::Round(($maxY - $minY), 1)
        }
    }
    $json = ConvertTo-Json -InputObject @($items) -Compress -Depth 3
    [Console]::Out.Write($json)
    exit 0
}

if ($null -ne $result.Text) {
    [Console]::Out.Write($result.Text)
}

