$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
[void][Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq "AsTask" -and $_.GetParameters().Length -eq 1
}
$operation = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' } | Select-Object -First 1
$action = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Receive-WinOperation($job, [type]$type) {
    $task = $operation.MakeGenericMethod($type).Invoke($null, @($job))
    return $task.GetAwaiter().GetResult()
}
function Read-BitmapText($stream) {
    $stream.Seek(0)
    $decoder = Receive-WinOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Receive-WinOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $result = Receive-WinOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        foreach ($line in $result.Lines) { [Console]::WriteLine($line.Text) }
    } finally { $bitmap.Dispose() }
}
$lang = [Windows.Globalization.Language]::new("zh-Hans-CN")
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (!$engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (!$engine) { throw "No OCR language installed" }
$bytes = [Convert]::FromBase64String([Console]::In.ReadToEnd())
$memory = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
$writer = [Windows.Storage.Streams.DataWriter]::new($memory)
$writer.WriteBytes($bytes)
[void](Receive-WinOperation ($writer.StoreAsync()) ([uint32]))
[void]$writer.DetachStream()
$memory.Seek(0)
if ([Text.Encoding]::ASCII.GetString($bytes,0,5) -eq '%PDF-') {
    $pdf = Receive-WinOperation ([Windows.Data.Pdf.PdfDocument]::LoadFromStreamAsync($memory)) ([Windows.Data.Pdf.PdfDocument])
    for ($i = 0; $i -lt [Math]::Min(5, $pdf.PageCount); $i++) {
        $page = $pdf.GetPage($i)
        $render = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
        $options = [Windows.Data.Pdf.PdfPageRenderOptions]::new()
        $scale = 2200 / [Math]::Max($page.Size.Width, $page.Size.Height)
        $options.DestinationWidth = [uint32]($page.Size.Width * $scale)
        $options.DestinationHeight = [uint32]($page.Size.Height * $scale)
        $task = $action.Invoke($null, @($page.RenderToStreamAsync($render,$options)))
        [void]$task.GetAwaiter().GetResult()
        [Console]::WriteLine("[Page " + ($i + 1) + "/" + $pdf.PageCount + "]")
        Read-BitmapText $render
        $page.Dispose()
        $render.Dispose()
    }
} else { Read-BitmapText $memory }
$memory.Dispose()
