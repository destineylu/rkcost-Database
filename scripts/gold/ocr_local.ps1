param([Parameter(Mandatory=$true)][string]$InputDirectory,
      [Parameter(Mandatory=$true)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null
$taskMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await-Operation($operation, $resultType) {
    $task = $taskMethod.MakeGenericMethod($resultType).Invoke($null, @($operation))
    $task.Wait()
    $task.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage(
    [Windows.Globalization.Language]::new('zh-Hans-CN'))
if ($null -eq $engine) { throw 'Chinese local OCR language unavailable' }
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
foreach ($imageFile in (Get-ChildItem -LiteralPath $InputDirectory -Filter '*.png' | Sort-Object Name)) {
    $file = Await-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($imageFile.FullName)) ([Windows.Storage.StorageFile])
    $stream = Await-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Await-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $lines = @($result.Lines | ForEach-Object {
        @{text=$_.Text; words=@($_.Words | ForEach-Object {
            @{text=$_.Text; x=$_.BoundingRect.X; y=$_.BoundingRect.Y;
              width=$_.BoundingRect.Width; height=$_.BoundingRect.Height}
        })}
    })
    $record = @{image=$imageFile.Name; engine='Windows.Media.Ocr'; language='zh-Hans-CN';
                width=$bitmap.PixelWidth; height=$bitmap.PixelHeight;
                text=$result.Text; lines=$lines; review_status='ocr_candidate_not_approved'}
    $destination = Join-Path $OutputDirectory ($imageFile.BaseName + '.json')
    [IO.File]::WriteAllText($destination, ($record | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
    $bitmap.Dispose(); $stream.Dispose()
    Write-Output ('OCR ' + $imageFile.Name)
}
