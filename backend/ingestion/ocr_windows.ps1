param([string]$RequestPath)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null
$method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await-Operation($operation, $type) {
    $task = $method.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.Wait(); $task.Result
}
$languages = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans-CN'))
$dll = Join-Path $env:SystemRoot 'System32/Windows.Media.Ocr.dll'
$hasher = [Security.Cryptography.SHA256]::Create()
try { $engineHash = [BitConverter]::ToString($hasher.ComputeHash([IO.File]::ReadAllBytes($dll))).Replace('-','').ToLower() }
finally { $hasher.Dispose() }
$capability = @{engine='Windows.Media.Ocr'; language='zh-Hans-CN'; available=($null -ne $engine);
    languages=$languages; max_image_dimension=[Windows.Media.Ocr.OcrEngine]::MaxImageDimension;
    windows_version=[Environment]::OSVersion.Version.ToString(); powershell_version=$PSVersionTable.PSVersion.ToString();
    engine_file_version=(Get-Item -LiteralPath $dll).VersionInfo.FileVersion;
    engine_sha256=$engineHash;
    confidence=$null; confidence_status='not_provided_by_engine'}
if (!$RequestPath) { $capability | ConvertTo-Json -Depth 6 -Compress; exit }
if ($null -eq $engine) { throw 'Chinese local OCR language unavailable' }
$request = Get-Content -LiteralPath $RequestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$results = @()
foreach ($job in $request.jobs) {
    $timer = [Diagnostics.Stopwatch]::StartNew(); $bitmap=$null; $stream=$null
    try {
        $file = Await-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($job.path)) ([Windows.Storage.StorageFile])
        $stream = Await-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        if ([Math]::Max($bitmap.PixelWidth,$bitmap.PixelHeight) -gt $capability.max_image_dimension) { throw 'image_dimension_limit' }
        $result = Await-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @($result.Lines | ForEach-Object {
            @{text=$_.Text; words=@($_.Words | ForEach-Object {
                @{text=$_.Text; x=$_.BoundingRect.X; y=$_.BoundingRect.Y; width=$_.BoundingRect.Width; height=$_.BoundingRect.Height}
            })}
        })
        $results += @{id=$job.id; state='recognized'; text=$result.Text; lines=$lines;
            width=$bitmap.PixelWidth; height=$bitmap.PixelHeight; elapsed_ms=$timer.Elapsed.TotalMilliseconds;
            confidence=$null; business_approved=$false}
    } catch {
        # Do not expose source paths or localized exception messages through service errors.
        $results += @{id=$job.id; state='failed'; error='local_ocr_failed'; elapsed_ms=$timer.Elapsed.TotalMilliseconds;
            text=$null; lines=@(); confidence=$null; business_approved=$false}
    } finally {
        if ($null -ne $bitmap) { $bitmap.Dispose() }; if ($null -ne $stream) { $stream.Dispose() }
    }
}
@{capability=$capability; results=$results; process_peak_working_set_bytes=[Diagnostics.Process]::GetCurrentProcess().PeakWorkingSet64} | ConvertTo-Json -Depth 12 -Compress
