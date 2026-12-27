using namespace System.Windows
using namespace System.Windows.Media
using namespace System.Windows.Media.Imaging
using namespace System.IO

# Run manually to regenerate the two checked-in Windows shell icons.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore, WindowsBase
$ink = [BrushConverter]::new().ConvertFromString('#14796c')
$mint = [BrushConverter]::new().ConvertFromString('#a8dfd0')
$feather = [Geometry]::Parse('M4 20C7 16 5 9 11 7L21 3L18 11L13 13L17 13Q15 17 8 17L19 5Z')

function New-IconFrame([string] $name, [int] $size) {
    $visual = [DrawingVisual]::new()
    $drawing = $visual.RenderOpen()
    if ($name -eq 'markleaf') {
        $drawing.PushTransform([ScaleTransform]::new($size / 24, $size / 24))
        $drawing.DrawRoundedRectangle($ink, $null, [Rect]::new(0, 0, 24, 24), 6, 6)
        $drawing.DrawGeometry([Brushes]::White, $null, $feather)
    } else {
        $drawing.PushTransform([ScaleTransform]::new($size / 32, $size / 32))
        $paper = [Geometry]::Parse('M8 1H19L27 9V28Q27 31 24 31H8Q5 31 5 28V4Q5 1 8 1Z')
        $fold = [Geometry]::Parse('M19 1L27 9H21Q19 9 19 7Z')
        $drawing.DrawGeometry([Brushes]::White, [Pen]::new($ink, 2), $paper)
        $border = [Pen]::new($ink, 1.5)
        $border.LineJoin = [PenLineJoin]::Round
        $drawing.DrawGeometry($mint, $border, $fold)
        $drawing.PushTransform([MatrixTransform]::new(0.57, 0, 0, 0.57, 5, 2.5))
        $drawing.DrawGeometry($ink, $null, $feather)
        $drawing.Pop()
        # Outlined lettering keeps the label independent of installed fonts.
        $drawing.DrawRoundedRectangle($ink, $null, [Rect]::new(2, 16, 28, 14), 2, 2)
        $label = [Geometry]::Parse('M6 28V18H8.5L11 22L13.5 18H16V28H13.5V22L11 26L8.5 22V28Z
            M18 18H21Q26.5 18 26.5 23Q26.5 28 21 28H18Z M20.5 20V26H21Q24 26 24 23Q24 20 21 20Z')
        $drawing.DrawGeometry([Brushes]::White, $null, $label)
    }
    $drawing.Pop()
    $drawing.Close()
    $bitmap = [RenderTargetBitmap]::new($size, $size, 96, 96, [PixelFormats]::Pbgra32)
    $bitmap.Render($visual)
    $encoder = [PngBitmapEncoder]::new()
    $encoder.Frames.Add([BitmapFrame]::Create($bitmap))
    $stream = [MemoryStream]::new()
    $encoder.Save($stream)
    return ,$stream.ToArray()
}

foreach ($name in 'markleaf', 'markdown') {
    $sizes = 16, 20, 24, 32, 40, 48, 64, 96, 128, 256
    $frames = @{}
    $output = [BinaryWriter]::new([MemoryStream]::new())
    # ICONDIR and one 16-byte ICONDIRENTRY per PNG frame.
    $output.Write([uint16]0)
    $output.Write([uint16]1)
    $output.Write([uint16]$sizes.Count)
    $offset = 6 + 16 * $sizes.Count
    foreach ($size in $sizes) {
        $frames[$size] = New-IconFrame $name $size
        $output.Write([byte]($size % 256))
        $output.Write([byte]($size % 256))
        $output.Write([uint16]0)
        $output.Write([uint16]1)
        $output.Write([uint16]32)
        $output.Write([uint32]$frames[$size].Length)
        $output.Write([uint32]$offset)
        $offset += $frames[$size].Length
    }
    foreach ($size in $sizes) { $output.Write($frames[$size]) }
    [File]::WriteAllBytes("$PSScriptRoot\$name.ico", $output.BaseStream.ToArray())
    $output.Dispose()
}
